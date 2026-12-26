package io.payinbox;

import static io.payinbox.Api.*;
import static io.payinbox.Wire.*;

import jakarta.servlet.http.HttpServletRequest;
import java.nio.charset.StandardCharsets;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;

@RestController
@RequestMapping("/admin")
record Admin(JdbcTemplate db, Settings settings, TransactionTemplate tx) {
  static final Map<String, Set<String>> filters =
      Map.of(
          "events",
          Set.of("status", "event_type", "gateway_event_id", "received_from", "received_to"),
          "payments",
          Set.of("state", "gateway_order_id", "gateway_payment_id"),
          "refunds",
          Set.of("state", "gateway_payment_id", "gateway_refund_id"),
          "deliveries",
          Set.of("status"),
          "findings",
          Set.of("finding_type", "run_id"));
  static final String reset =
      "status='pending',attempts=0,next_attempt_at=now(),processed_at=null,error=null,replay_count=replay_count+1";

  static String table(String name) {
    if (!filters.containsKey(name)) throw new IllegalArgumentException();
    return name.equals("events") ? "inbox_events" : name;
  }

  static Object deniedBody() {
    return Api.error(401, "unauthorized", "Authentication required").getBody();
  }

  static Object denied() {
    return error(401, "unauthorized", "Authentication required");
  }

  boolean auth(HttpServletRequest r) {
    return authorized(r, settings.get("ADMIN_API_KEY"));
  }

  @ExceptionHandler({
    IllegalArgumentException.class,
    DateTimeException.class,
    org.springframework.http.converter.HttpMessageNotReadableException.class
  })
  Object invalid() {
    return error(422, "validation_error", "Invalid request");
  }

  static String where(String name, Map<String, String> q, List<Object> args) {
    String sql = " where true";
    for (String key : filters.get(name)) {
      String value = q.get(key);
      if (value == null) continue;
      if (key.startsWith("received_")) {
        sql += " and received_at" + (key.endsWith("from") ? ">=" : "<=") + "?";
        args.add(OffsetDateTime.parse(value));
      } else {
        if (key.equals("status")
                && !value.matches(
                    name.equals("events")
                        ? "pending|failed|processed|ignored"
                        : "pending|succeeded|dead")
            || key.equals("finding_type") && !value.matches("repaired|conflict|error|not_found"))
          throw new IllegalArgumentException();
        sql += " and " + key + "=?";
        args.add(key.equals("run_id") ? UUID.fromString(value) : value);
      }
    }
    return sql;
  }

  static void sanitize(String name, Map<String, Object> row, boolean detail) {
    if (name.equals("deliveries") && detail) row.put("envelope", read(row.get("payload")));
    if (name.equals("findings")) row.put("evidence", read(row.get("evidence")));
    if (name.equals("refunds")) row.remove("last_reconciled_at");
    for (String k : List.of("raw_body", "payload", "lease_token", "locked_until", "attempt_seq"))
      row.remove(k);
  }

  static String cursor(Timestamp time, UUID id) {
    String stamp =
        java.time.format.DateTimeFormatter.ofPattern(
                time.getNanos() == 0
                    ? "uuuu-MM-dd'T'HH:mm:ssxxx"
                    : "uuuu-MM-dd'T'HH:mm:ss.SSSSSSxxx")
            .format(time.toInstant().atOffset(ZoneOffset.UTC));
    return Base64.getUrlEncoder()
        .withoutPadding()
        .encodeToString(
            json.createObjectNode()
                .put("t", stamp)
                .put("id", id.toString())
                .toString()
                .getBytes(StandardCharsets.UTF_8));
  }

  @GetMapping("/{name:events|payments|refunds|deliveries|findings}")
  Object list(
      HttpServletRequest req, @PathVariable String name, @RequestParam Map<String, String> q) {
    if (!auth(req)) return denied();
    int limit = Integer.parseInt(q.getOrDefault("limit", "50"));
    if (limit < 1 || limit > 200) return invalid();
    String time = name.equals("events") ? "received_at" : "created_at";
    var args = new ArrayList<Object>();
    String projection =
        switch (name) {
          case "events" ->
              "id,gateway,gateway_event_id,event_type,status,reason,error,attempts,replay_count,received_at,processed_at,redacted_at";
          case "deliveries" ->
              "id,transition_id,envelope_id,status,attempts,next_attempt_at,dead_reason,last_error,created_at,delivered_at";
          default -> "*";
        };
    String sql = "select " + projection + " from " + table(name) + where(name, q, args);
    if (q.containsKey("cursor")) {
      String token = q.get("cursor");
      if (token.length() > 256) return invalid();
      var data = read(new String(Base64.getUrlDecoder().decode(token), StandardCharsets.UTF_8));
      var stamp = Timestamp.from(OffsetDateTime.parse(required(data, "t")).toInstant());
      var id = UUID.fromString(required(data, "id"));
      if (!cursor(stamp, id).equals(token)
          || db.queryForList(
                  "select id from " + table(name) + " where id=? and " + time + "=?", id, stamp)
              .isEmpty()) return invalid();
      sql += " and (" + time + ",id)<(?,?)";
      args.add(stamp);
      args.add(id);
    }
    args.add(limit + 1);
    var rows = db.queryForList(sql + " order by " + time + " desc,id desc limit ?", args.toArray());
    var page = new LinkedHashMap<String, Object>();
    String next = null;
    if (rows.size() > limit) {
      rows.removeLast();
      var last = rows.getLast();
      next = cursor((Timestamp) last.get(time), (UUID) last.get("id"));
    }
    rows.forEach(r -> sanitize(name, r, false));
    page.put("items", rows);
    page.put("next_cursor", next);
    return page;
  }

  @GetMapping("/{name:events|payments|refunds|deliveries}/{key}")
  Object detail(HttpServletRequest req, @PathVariable String name, @PathVariable String key) {
    if (!auth(req)) return denied();
    UUID id = UUID.fromString(key);
    var rows = db.queryForList("select * from " + table(name) + " where id=?", id);
    if (rows.isEmpty()) return error(404, "not_found", "Not found");
    var row = rows.getFirst();
    sanitize(name, row, true);
    if (name.equals("deliveries"))
      row.put(
          "attempts_log",
          db.queryForList(
              "select"
                  + " attempt_number,attempted_at,status_code,duration_ms,response_snippet,error,outcome"
                  + " from delivery_attempts where delivery_id=? order by attempt_number",
              id));
    else
      row.put(
          "transitions",
          db.queryForList(
              "select * from state_transitions where "
                  + (name.equals("events") ? "inbox_event_id" : "entity_id")
                  + "=? order by decided_at,id",
              id));
    return row;
  }

  @PostMapping("/{name:events|deliveries}/{key}/replay")
  Object replay(HttpServletRequest req, @PathVariable String name, @PathVariable String key) {
    if (!auth(req)) return denied();
    UUID id = UUID.fromString(key);
    boolean event = name.equals("events");
    return tx.execute(
        t -> {
          var rows =
              db.queryForList(
                  "update "
                      + table(name)
                      + " set "
                      + (event
                          ? reset
                          : "status='pending',attempts=0,next_attempt_at=now(),dead_reason=null,locked_until=null,lease_token=null,delivered_at=null")
                      + " where id=? and status in "
                      + (event ? "('processed','failed')" : "('dead')")
                      + " returning *",
                  id);
          if (rows.isEmpty())
            return db.queryForList("select id from " + table(name) + " where id=?", id).isEmpty()
                ? error(404, "not_found", "Not found")
                : error(409, "conflict", "Replay unavailable");
          var row = rows.getFirst();
          sanitize(name, row, false);
          return row;
        });
  }

  @PostMapping("/replay")
  Object range(HttpServletRequest req, @RequestBody JsonNode body) {
    if (!auth(req)) return denied();
    if (!body.isObject()) return invalid();
    Map<String, String> q = new HashMap<>();
    for (var entry : body.properties()) {
      String k = entry.getKey();
      var v = entry.getValue();
      if (!switch (k) {
        case "dry_run" -> v.isBoolean();
        case "max_events" -> v.isIntegralNumber() && v.canConvertToInt();
        case "status" -> v.isString() && v.asText().matches("processed|failed");
        case "event_type", "received_from", "received_to" -> v.isString();
        default -> false;
      }) return invalid();
      q.put(k, v.asText());
    }
    int max = body.path("max_events").asInt(1000);
    boolean dry = body.path("dry_run").asBoolean(true);
    if (max < 1 || max > 10000) return invalid();
    var args = new ArrayList<Object>();
    String sql =
        " from inbox_events" + where("events", q, args) + " and status in ('processed','failed')";
    String ids = "select id" + sql + " order by received_at,id limit ";
    return tx.execute(
        t -> {
          long total = db.queryForObject("select count(*)" + sql, Long.class, args.toArray());
          var sample = db.queryForList(ids + "50", UUID.class, args.toArray());
          int queued =
              dry
                  ? 0
                  : db.update(
                      "update inbox_events set "
                          + reset
                          + " where id in ("
                          + ids
                          + max
                          + " for update skip locked)",
                      args.toArray());
          return Map.of("matched", total, "queued", queued, "sample_ids", sample, "dry_run", dry);
        });
  }
}
