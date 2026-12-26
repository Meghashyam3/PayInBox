package io.payinbox;

import static io.payinbox.Wire.*;

import jakarta.servlet.http.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;
import tools.jackson.databind.JsonNode;

@RestController
record Api(JdbcTemplate db, Settings settings, Telemetry metrics) {
  static ResponseEntity<?> error(int code, String reason, String message) {
    var b = ResponseEntity.status(code);
    if (code == 401) b.header("WWW-Authenticate", "Bearer");
    return b.body(Map.of("error", Map.of("code", reason, "message", message)));
  }

  static boolean authorized(HttpServletRequest req, String key) {
    var headers = Collections.list(req.getHeaders("Authorization"));
    if (headers.size() != 1 || key.isBlank()) return false;
    var parts = headers.getFirst().strip().split("\\s+");
    return parts.length == 2 && parts[0].equalsIgnoreCase("Bearer") && equal(key, parts[1]);
  }

  @GetMapping("/health")
  Object health() {
    return Map.of("status", "ok");
  }

  static CompletableFuture<Boolean> probe;

  synchronized CompletableFuture<Boolean> probe() {
    if (probe == null || probe.isDone())
      probe =
          CompletableFuture.supplyAsync(
              () ->
                  db.queryForObject(
                          "select to_regclass('flyway_schema_history') is not null", Boolean.class)
                      && "1"
                          .equals(
                              db.queryForObject(
                                  "select version from flyway_schema_history where success order by"
                                      + " installed_rank desc limit 1",
                                  String.class)));
    return probe;
  }

  @GetMapping("/ready")
  Object ready() {
    try {
      boolean ok = probe().get(2, TimeUnit.SECONDS);
      return ResponseEntity.status(ok ? 200 : 503)
          .body(
              Map.of(
                  "status",
                  ok ? "ready" : "not_ready",
                  "database",
                  "ok",
                  "migrations",
                  ok ? "at_head" : "behind"));
    } catch (Exception e) {
      return ResponseEntity.status(503)
          .body(Map.of("status", "not_ready", "database", "unavailable", "migrations", "unknown"));
    }
  }

  @GetMapping("/metrics")
  Object scrape(HttpServletRequest req) {
    String token = settings.get("METRICS_TOKEN");
    if (!token.isEmpty() && !authorized(req, token))
      return ResponseEntity.status(401).header("WWW-Authenticate", "Bearer").build();
    try {
      return ResponseEntity.ok()
          .header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
          .body(
              metrics.render(db, settings.n("RECONCILE_STALE_AFTER_SECONDS", 900, 0, 604800))
                  + WorkerMetrics.read(settings));
    } catch (Exception e) {
      return ResponseEntity.status(503).build();
    }
  }

  @PostMapping("/webhooks/razorpay")
  Object ingest(HttpServletRequest req) throws Exception {
    long start = System.nanoTime();
    String outcome = "error";
    try {
      int max = settings.n("MAX_BODY_BYTES", 1048576, 1024, 10485760);
      if (req.getContentLengthLong() > max) {
        outcome = "too_large";
        return error(413, "payload_too_large", "Payload too large");
      }
      byte[] bytes = req.getInputStream().readNBytes(max + 1);
      if (bytes.length > max) {
        outcome = "too_large";
        return error(413, "payload_too_large", "Payload too large");
      }
      boolean valid = false;
      for (String key : settings.get("RAZORPAY_WEBHOOK_SECRETS").split(","))
        valid |=
            equal(
                sign(key.strip(), bytes),
                Objects.toString(req.getHeader("X-Razorpay-Signature"), "")
                    .strip()
                    .toLowerCase(Locale.ROOT));
      if (!valid) {
        outcome = "invalid_signature";
        return error(401, "invalid_signature", "Signature verification failed");
      }
      String eid = req.getHeader("X-Razorpay-Event-Id");
      if (eid == null
          || eid.isBlank()
          || eid.length() > 255
          || eid.chars().anyMatch(Character::isISOControl)) {
        outcome = "missing_event_id";
        return error(400, "missing_event_id", "Missing or invalid event ID");
      }
      String raw = new String(bytes, StandardCharsets.UTF_8).replace((char) 0, '�');
      String type = "unknown", payload = null, reason = null;
      try {
        JsonNode obj =
            read(StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(bytes)));
        if (!obj.isObject()) reason = "invalid_payload_shape";
        else if (obj.toString().contains("\\u0000")) reason = "unstorable_payload";
        else {
          payload = obj.toString();
          String name = field(obj, "event");
          if (name != null && name.length() <= 200) type = name;
          if (!Processor.supported.contains(type)) reason = "unsupported_event_type";
        }
      } catch (Exception e) {
        reason = "invalid_json";
      }
      String status = reason == null ? "pending" : payload == null ? "failed" : "ignored";
      int n =
          db.update(
              "insert into"
                  + " inbox_events(gateway,gateway_event_id,event_type,raw_body,payload,status,reason)"
                  + " values('razorpay',?,?,?,?::jsonb,?,?) on conflict(gateway,gateway_event_id)"
                  + " do nothing",
              eid,
              type,
              raw,
              payload,
              status,
              reason);
      outcome =
          n == 0
              ? "duplicate"
              : reason == null ? "accepted" : payload == null ? "stored_invalid" : "ignored";
      return Map.of("status", outcome);
    } catch (org.springframework.dao.DataAccessException
        | org.springframework.transaction.TransactionException e) {
      outcome = "storage_error";
      metrics.inc("db_errors", "operation", "ingest");
      return error(503, "unavailable", "Storage unavailable");
    } finally {
      org.slf4j.LoggerFactory.getLogger(Api.class)
          .atInfo()
          .addKeyValue("component", "api")
          .addKeyValue(
              "event",
              "webhook_" + (outcome.equals("invalid_signature") ? "rejected_signature" : outcome))
          .log("webhook_request");
      metrics.inc("webhook_requests", "outcome", outcome);
      metrics.duration("webhook_request", start, "outcome", outcome);
    }
  }
}
