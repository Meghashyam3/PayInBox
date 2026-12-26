package io.payinbox;

import static io.payinbox.Wire.*;

import java.sql.*;
import java.time.Instant;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
record Reconciler(
    JdbcTemplate db, Settings settings, Processor processor, Gateway gateway, Telemetry metrics) {
  static final long LOCK = 0x504159494E424F58L;

  record Summary(String outcome, UUID run_id, Map<String, Integer> counts, String abort_reason) {}

  static boolean lock(Connection c, boolean acquire) throws SQLException {
    try (var s =
        c.prepareStatement(
            "select pg_" + (acquire ? "try_advisory_lock" : "advisory_unlock") + "(?)")) {
      s.setLong(1, LOCK);
      try (var rows = s.executeQuery()) {
        rows.next();
        return rows.getBoolean(1);
      }
    }
  }

  Summary run(String trigger) throws SQLException {
    return run(trigger, () -> false);
  }

  Summary run(String trigger, java.util.function.BooleanSupplier stopping) throws SQLException {
    long start = System.nanoTime();
    var counts = new LinkedHashMap<String, Integer>();
    for (String key : "examined repaired conflicts errors api_calls".split(" ")) counts.put(key, 0);
    try (var connection = db.getDataSource().getConnection()) {
      if (!lock(connection, true)) return finish("skipped_lock_held", null, counts, null, start);
      try {
        var source = new SingleConnectionDataSource(connection, true);
        var local = new JdbcTemplate(source);
        var tx = new TransactionTemplate(new DataSourceTransactionManager(source));
        var proc = new Processor(local, tx, settings, metrics);
        UUID run =
            local.queryForObject(
                "insert into reconciliation_runs(trigger,status) values(?,'running') returning id",
                UUID.class,
                trigger);
        String reason = null, status = "aborted";
        try {
          int remaining = settings.n("RECONCILE_BATCH_SIZE", 50);
          var now = Instant.now();
          var batch = new ArrayList<Map<String, Object>>();
          for (String k : List.of("payment", "refund")) {
            var rows =
                local.queryForList(
                    "select *, '"
                        + k
                        + "' as kind from "
                        + k
                        + "s where state in "
                        + (k.equals("payment") ? "('authorized','failed')" : "('pending')")
                        + " and updated_at<? and created_at>? and (last_reconciled_at is null or"
                        + " last_reconciled_at<?) order by last_reconciled_at nulls"
                        + " first,created_at,id limit ?",
                    Timestamp.from(
                        now.minusSeconds(
                            settings.n("RECONCILE_STALE_AFTER_SECONDS", 900, 0, 604800))),
                    Timestamp.from(
                        now.minusSeconds(
                            settings.n("RECONCILE_MAX_AGE_SECONDS", 604800, 3600, 2592000))),
                    Timestamp.from(now.minusSeconds(settings.n("RECONCILE_INTERVAL_SECONDS", 300))),
                    remaining);
            batch.addAll(rows);
            remaining -= rows.size();
          }
          for (var row : batch) {
            if (stopping.getAsBoolean() || Thread.currentThread().isInterrupted()) break;
            if (counts.get("api_calls") >= settings.n("RECONCILE_MAX_API_CALLS_PER_RUN", 100)) {
              reason = "budget_exhausted";
              break;
            }
            String k = (String) row.get("kind");
            metrics.inc("reconciliation_entities_checked", "entity", k);
            counts.merge("examined", 1, Integer::sum);
            Gateway.Reply reply;
            try {
              reply = gateway.fetch(k, (String) row.get("gateway_" + k + "_id"));
            } catch (IllegalArgumentException e) {
              counts.merge("errors", 1, Integer::sum);
              continue;
            }
            counts.merge("api_calls", 1, Integer::sum);
            if (reply.error() != null && !reply.error().equals("not_found")) {
              if (Set.of("gateway_auth", "rate_limited").contains(reply.error())) {
                reason = reply.error();
                break;
              }
              counts.merge("errors", 1, Integer::sum);
              continue;
            }
            String type = tx.execute(t -> record(proc, k, row.get("id"), reply, run));
            if (type != null) {
              metrics.inc("reconciliation_findings", "type", type);
              counts.merge(
                  switch (type) {
                    case "repaired" -> "repaired";
                    case "conflict" -> "conflicts";
                    default -> "errors";
                  },
                  1,
                  Integer::sum);
            }
          }
          if (reason == null || reason.equals("budget_exhausted")) status = "completed";
        } finally {
          local.update(
              "update reconciliation_runs set"
                  + " finished_at=now(),status=?,abort_reason=?,examined=?,repaired=?,conflicts=?,errors=?,api_calls=?"
                  + " where id=?",
              status,
              reason,
              counts.get("examined"),
              counts.get("repaired"),
              counts.get("conflicts"),
              counts.get("errors"),
              counts.get("api_calls"),
              run);
        }
        return finish(status, run, counts, reason, start);
      } finally {
        try {
          lock(connection, false);
        } catch (SQLException e) {
          connection.abort(Runnable::run);
          throw e;
        }
      }
    }
  }

  Summary finish(String outcome, UUID id, Map<String, Integer> counts, String reason, long start) {
    org.slf4j.LoggerFactory.getLogger(Reconciler.class)
        .atInfo()
        .addKeyValue("run_id", id)
        .addKeyValue("status", outcome)
        .addKeyValue("abort_reason", reason)
        .log("reconcile_finished");
    metrics.inc("reconciliation_runs", "status", outcome);
    metrics.duration("reconciliation_run", start, "status", outcome);
    return new Summary(outcome, id, counts, reason);
  }

  static String record(Processor p, String k, Object id, Gateway.Reply reply, UUID run) {
    var db = p.db();
    var rows = db.queryForList("select * from " + k + "s where id=? for update", id);
    if (rows.isEmpty()) return null;
    var row = rows.getFirst();
    String local = (String) row.get("state");
    db.update("update " + k + "s set last_reconciled_at=now() where id=?", id);
    if (!Machine.eligible(k, local)) return null;
    String type = "not_found", remote = null;
    Machine m = null;
    Machine.Decision decision = null;
    var obj = reply.data();
    if (obj != null) {
      remote = required(obj, "status");
      m = machine(k, remote, obj);
      switch (m.compare(local)) {
        case EQUAL -> {
          return null;
        }
        case UNKNOWN_STATUS -> type = "error";
        case REMOTE_BEHIND, INCONSISTENT -> type = "conflict";
        case REMOTE_AHEAD -> {
          decision = Processor.decision(row, m);
          type = decision.applied() ? "repaired" : "conflict";
        }
      }
    }
    UUID finding =
        db.queryForObject(
            "insert into"
                + " findings(run_id,entity_type,entity_id,finding_type,local_state,gateway_state,action,evidence)"
                + " values(?,?,?,?,?,?,?,?::jsonb) returning id",
            UUID.class,
            run,
            k,
            id,
            type,
            local,
            remote,
            type.equals("repaired") ? "applied_transition" : "none",
            reply.evidence().toString());
    if (decision != null)
      p.persist(
          row,
          m,
          obj,
          obj.path("captured"),
          new Processor.Origin(null, null, finding, Instant.now()),
          decision);
    return type;
  }
}
