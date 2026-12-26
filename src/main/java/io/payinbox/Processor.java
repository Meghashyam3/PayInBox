package io.payinbox;

import static io.payinbox.Wire.*;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

@Service
record Processor(JdbcTemplate db, TransactionTemplate tx, Settings settings, Telemetry metrics) {
  static final Set<String> supported =
      Set.of(
          "payment.authorized",
          "payment.captured",
          "payment.failed",
          "refund.created",
          "refund.processed",
          "refund.failed",
          "order.paid");

  boolean process() {
    return Boolean.TRUE.equals(
        tx.execute(
            status -> {
              var rows =
                  db.queryForList(
                      "select * from inbox_events where status='pending' and next_attempt_at<=now()"
                          + " order by received_at,id limit 1 for update skip locked");
              if (rows.isEmpty()) return false;
              var row = rows.getFirst();
              Object id = row.get("id");
              var point = status.createSavepoint();
              long start = System.nanoTime();
              try {
                String name = (String) row.get("event_type");
                if (!supported.contains(name)) {
                  db.update(
                      "update inbox_events set"
                          + " status='ignored',processed_at=now(),reason='unsupported_event_type'"
                          + " where id=?",
                      id);
                  return true;
                }
                var body = read(row.get("payload"));
                Instant time = ((Timestamp) row.get("received_at")).toInstant();
                if (body.path("created_at").isIntegralNumber()
                    && body.path("created_at").canConvertToLong()) {
                  long seconds = body.get("created_at").longValue();
                  if (seconds >= -62135596800L && seconds <= 253402300799L)
                    time = Instant.ofEpochSecond(seconds);
                }
                var event = new Origin(id, (String) row.get("gateway_event_id"), null, time);
                String[] parts = name.split("\\.");
                var payload = body.path("payload");
                var p = payload.at("/payment/entity");
                var captured = p.path("captured");
                if (parts[0].equals("payment") || p.isObject() && !p.isEmpty()) {
                  boolean direct = parts[0].equals("payment");
                  if (direct && field(p, "status") != null && !parts[1].equals(field(p, "status")))
                    metrics.inc("status_mismatch");
                  if (!(p instanceof ObjectNode payment))
                    throw new IllegalArgumentException("parse_error");
                  if (field(payment, "order_id") == null)
                    payment.put("order_id", field(payload.at("/order/entity"), "id"));
                  webhook(
                      machine("payment", direct ? parts[1] : p.path("status").asText("unknown"), p),
                      payment,
                      captured,
                      event);
                }
                if (!parts[0].equals("payment")) {
                  var obj = payload.path(parts[0]).path("entity");
                  webhook(
                      machine(parts[0], parts[1].equals("created") ? "pending" : parts[1], obj),
                      obj,
                      captured,
                      event);
                }
                db.update(
                    "update inbox_events set"
                        + " status='processed',processed_at=now(),reason=null,error=null where"
                        + " id=?",
                    id);
              } catch (RuntimeException e) {
                status.rollbackToSavepoint(point);
                int n = (int) row.get("attempts") + 1;
                boolean invalid =
                    e instanceof IllegalArgumentException || e instanceof ClassCastException;
                boolean failed = invalid || n >= settings.n("PROCESSING_MAX_ATTEMPTS", 5);
                String reason =
                    invalid ? "parse_error" : failed ? "max_attempts" : "processing_error";
                db.update(
                    "update inbox_events set"
                        + " status=?,attempts=?,reason=?,error=?,next_attempt_at=now()+interval '1"
                        + " second'*? where id=?",
                    failed ? "failed" : "pending",
                    n,
                    reason,
                    reason.replace('_', ' '),
                    Math.min(300, 1 << Math.min(n, 8)),
                    id);
                if (failed) metrics.inc("processing_failures");
              } finally {
                metrics.duration("processing", start);
              }
              return true;
            }));
  }

  record Origin(Object inbox, String gateway, Object finding, Instant time) {}

  void webhook(Machine m, JsonNode obj, JsonNode captured, Origin origin) {
    String k = m.kind(), key = "gateway_" + k + "_id", gid = required(obj, "id");
    if (k.equals("refund"))
      db.update(
          "insert into refunds(gateway,gateway_refund_id,gateway_payment_id) values('razorpay',?,?)"
              + " on conflict do nothing",
          gid,
          required(obj, "payment_id"));
    else
      db.update(
          "insert into " + k + "s(gateway," + key + ") values('razorpay',?) on conflict do nothing",
          gid);
    var row =
        db.queryForMap(
            "select * from " + k + "s where gateway='razorpay' and " + key + "=? for update", gid);
    persist(row, m, obj, captured, origin, decision(row, m));
  }

  static Machine.Decision decision(Map<String, Object> row, Machine m) {
    return m.decide(
        (String) row.getOrDefault("state", row.get("status")),
        (Long) row.get("amount_minor"),
        (String) row.get("currency"));
  }

  void persist(
      Map<String, Object> row,
      Machine m,
      JsonNode obj,
      JsonNode captured,
      Origin origin,
      Machine.Decision d) {
    String k = m.kind();
    boolean order = k.equals("order"), payment = k.equals("payment");
    String before = (String) row.get(order ? "status" : "state"),
        source = origin.finding == null ? "webhook" : "reconciliation",
        outcome = d.applied() ? "applied" : "ignored";
    Object id = row.get("id");
    UUID transition =
        db.queryForObject(
            "insert into"
                + " state_transitions(entity_type,entity_id,inbox_event_id,finding_id,source,from_state,to_state,outcome,reason_code)"
                + " values(?,?,?,?,?,?,?,?,?) returning id",
            UUID.class,
            k,
            id,
            origin.inbox,
            origin.finding,
            source,
            before,
            d.state(),
            outcome,
            d.reason());
    org.springframework.transaction.support.TransactionSynchronizationManager
        .registerSynchronization(
            new org.springframework.transaction.support.TransactionSynchronization() {
              boolean reverted;

              public void savepointRollback(Object point) {
                reverted = true;
              }

              public void afterCommit() {
                if (reverted) return;
                metrics.inc("decisions", "entity", k, "outcome", outcome, "reason", d.reason());
                org.slf4j.LoggerFactory.getLogger(Processor.class)
                    .atInfo()
                    .addKeyValue("entity_id", id)
                    .addKeyValue("inbox_event_id", origin.inbox())
                    .addKeyValue("transition_id", transition)
                    .addKeyValue("outcome", outcome)
                    .addKeyValue("reason", d.reason())
                    .log("state_decision");
              }
            });
    if (!d.applied() && origin.finding != null) return;
    var time = Timestamp.from(origin.time);
    int delta = d.applied() ? 1 : 0;
    if (order)
      db.update(
          "update orders set"
              + " status=?,paid_at=coalesce(paid_at,?),last_event_at=greatest(last_event_at,?),updated_at=now(),version=version+?"
              + " where id=?",
          d.state(),
          time,
          time,
          delta,
          id);
    else {
      db.update(
          "update "
              + k
              + "s set"
              + " state=?,amount_minor=coalesce(amount_minor,?),currency=coalesce(currency,?),last_event_at=greatest(last_event_at,?),updated_at=now(),version=version+?"
              + " where id=?",
          d.state(),
          m.amount(),
          m.currency(),
          time,
          delta,
          id);
      if (payment)
        db.update(
            "update payments set"
                + " method=coalesce(method,?),gateway_order_id=coalesce(gateway_order_id,?),amount_refunded_minor=greatest(amount_refunded_minor,case"
                + " when amount_minor>=? then ? else 0 end) where id=?",
            field(obj, "method"),
            field(obj, "order_id"),
            m.refunded(),
            m.refunded(),
            id);
      else
        db.update(
            "update refunds r set payment_id=p.id from payments p where r.id=? and"
                + " p.gateway=r.gateway and p.gateway_payment_id=r.gateway_payment_id and"
                + " r.payment_id is null",
            id);
    }
    if (!d.applied()) return;
    var stored = db.queryForMap("select * from " + k + "s where id=?", id);
    UUID envelope = UUID.randomUUID();
    var body =
        json.createObjectNode()
            .put("id", envelope.toString())
            .put("type", k + "." + (d.state().equals("pending") ? "created" : d.state()))
            .put("gateway", "razorpay")
            .put("source", source)
            .put("gateway_event_id", origin.gateway)
            .put("occurred_at", origin.time.toString());
    var item =
        body.putObject(k)
            .put("id", required(obj, "id"))
            .put(order ? "status_before" : "state_before", before)
            .put(order ? "status_after" : "state_after", d.state());
    if (!order) {
      item.put("amount", (Long) stored.get("amount_minor"))
          .put("currency", (String) stored.get("currency"));
      if (payment)
        item.put("method", (String) stored.get("method"))
            .put("order_id", (String) stored.get("gateway_order_id"));
      else
        item.put("payment_id", (String) stored.get("gateway_payment_id"))
            .put(
                "auto_refund",
                captured.isBoolean() ? Boolean.valueOf(!captured.booleanValue()) : null);
    }
    db.update(
        "insert into deliveries(transition_id,envelope_id,payload) values(?,?,?::jsonb)",
        transition,
        envelope,
        body.toString());
  }
}
