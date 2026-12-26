package io.payinbox;

import java.net.*;
import java.nio.charset.StandardCharsets;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;
import java.util.concurrent.ThreadLocalRandom;
import org.apache.hc.client5.http.classic.methods.HttpPost;
import org.apache.hc.client5.http.config.*;
import org.apache.hc.client5.http.impl.InMemoryDnsResolver;
import org.apache.hc.client5.http.impl.classic.HttpClients;
import org.apache.hc.client5.http.impl.io.PoolingHttpClientConnectionManagerBuilder;
import org.apache.hc.core5.http.ContentType;
import org.apache.hc.core5.http.io.entity.ByteArrayEntity;
import org.apache.hc.core5.util.Timeout;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

@Service
record Forwarder(Settings settings, JdbcTemplate db, TransactionTemplate tx, Telemetry metrics) {
  static boolean publicAddress(InetAddress addr) {
    if (addr.isAnyLocalAddress()
        || addr.isLoopbackAddress()
        || addr.isLinkLocalAddress()
        || addr.isSiteLocalAddress()
        || addr.isMulticastAddress()) return false;
    byte[] b = addr.getAddress();
    int a = b[0] & 255, c = b[1] & 255, d = b[2] & 255;
    if (b.length == 16)
      return (a & 224) == 32
          && !(a == 32 && (c == 2 || c == 1 && (d < 2 || d == 13 && (b[3] & 255) == 184)))
          && !(a == 63 && c == 255);
    return a > 0
        && a < 224
        && !(a == 100 && c >= 64 && c <= 127)
        && !(a == 192 && (c == 0 || c == 88 && d == 99))
        && !(a == 198 && (c == 18 || c == 19 || c == 51 && d == 100))
        && !(a == 203 && c == 0 && d == 113);
  }

  static URI target(Settings settings) {
    try {
      var u = URI.create(settings.get("FORWARD_URL"));
      if (u.getHost() == null
          || u.getHost().contains("%")
          || u.getUserInfo() != null
          || u.getFragment() != null
          || u.getPort() == 0
          || u.getPort() > 65535
          || !("https".equals(u.getScheme())
              || "http".equals(u.getScheme())
                  && settings.dev()
                  && settings.flag("ALLOW_INSECURE_TARGETS", false)))
        throw new IllegalArgumentException();
      if (!(settings.dev() && settings.flag("ALLOW_PRIVATE_TARGETS", false))
          && (u.getHost().matches("[0-9.]+") || u.getHost().contains(":"))
          && !publicAddress(InetAddress.getByName(u.getHost())))
        throw new IllegalArgumentException();
      return u;
    } catch (Exception e) {
      throw new IllegalArgumentException("PAYINBOX_FORWARD_URL");
    }
  }

  record Result(Integer code, String error, String snippet) {
    String outcome() {
      if ("target_not_allowed".equals(error)) return "permanent_failure";
      if (code == null || code == 408 || code == 429 || code >= 500) return "retryable_failure";
      return code >= 200 && code < 300 ? "success" : "permanent_failure";
    }

    String reason() {
      return error != null
          ? error
          : code >= 300 && code < 400 ? "redirect_not_followed" : "non_retryable_4xx";
    }
  }

  Result send(Map<String, Object> row) {
    try {
      URI u = target(settings);
      String host = u.getHost();
      var answers = InetAddress.getAllByName(host);
      if (!(settings.dev() && settings.flag("ALLOW_PRIVATE_TARGETS", false))
          && !Arrays.stream(answers).allMatch(Forwarder::publicAddress))
        return new Result(null, "target_not_allowed", null);
      var dns = new InMemoryDnsResolver();
      dns.add(host, answers);
      var config =
          ConnectionConfig.custom()
              .setConnectTimeout(
                  Timeout.ofMilliseconds(settings.ms("FORWARD_CONNECT_TIMEOUT_SECONDS", 3)))
              .setSocketTimeout(
                  Timeout.ofMilliseconds(settings.ms("FORWARD_READ_TIMEOUT_SECONDS", 10)))
              .build();
      var pool =
          PoolingHttpClientConnectionManagerBuilder.create()
              .setDnsResolver(dns)
              .setDefaultConnectionConfig(config)
              .build();
      try (var client =
          HttpClients.custom()
              .setConnectionManager(pool)
              .disableAutomaticRetries()
              .disableRedirectHandling()
              .disableCookieManagement()
              .disableContentCompression()
              .build()) {
        var post = new HttpPost(u);
        String stamp = "" + Instant.now().getEpochSecond(), body = row.get("payload").toString();
        post.setHeader("User-Agent", "payinbox/0.7.0");
        post.setHeader("X-PayInbox-Event-Id", row.get("envelope_id").toString());
        post.setHeader("X-PayInbox-Timestamp", stamp);
        post.setHeader(
            "X-PayInbox-Signature",
            Wire.sign(
                settings.get("FORWARD_SECRET"),
                (stamp + "." + body).getBytes(StandardCharsets.UTF_8)));
        post.setEntity(
            new ByteArrayEntity(
                body.getBytes(StandardCharsets.UTF_8), ContentType.APPLICATION_JSON));
        try (var response = client.executeOpen(null, post, null)) {
          var entity = response.getEntity();
          String snippet =
              entity == null
                  ? ""
                  : new String(entity.getContent().readNBytes(1024), StandardCharsets.UTF_8)
                      .replace((char) 0, '�');
          return new Result(response.getCode(), null, snippet);
        }
      }
    } catch (IllegalArgumentException e) {
      return new Result(null, "target_not_allowed", null);
    } catch (SocketTimeoutException e) {
      return new Result(null, "timeout", null);
    } catch (Exception e) {
      return new Result(null, "network", null);
    }
  }

  List<Map<String, Object>> claim() {
    return db.queryForList(
        "update deliveries set lease_token=gen_random_uuid(),locked_until=now()+interval '1"
            + " second'*? where id in (select id from deliveries where status='pending' and"
            + " next_attempt_at<=now() and (locked_until is null or locked_until<now()) order by"
            + " next_attempt_at,id limit ? for update skip locked) returning *",
        settings.n("LEASE_SECONDS", 60),
        settings.n("WORKER_BATCH_SIZE", 10));
  }

  boolean forward() {
    return forward(() -> false);
  }

  boolean forward(java.util.function.BooleanSupplier stopping) {
    var rows = claim();
    for (var row : rows) {
      if (stopping.getAsBoolean()) {
        db.update(
            "update deliveries set lease_token=null,locked_until=null where id=? and lease_token=?",
            row.get("id"),
            row.get("lease_token"));
        continue;
      }
      Instant start = Instant.now();
      long nano = System.nanoTime();
      Result result = send(row);
      metrics.duration("delivery_attempt", nano, "outcome", result.outcome());
      recordAttempt(row, start, result);
    }
    return !rows.isEmpty();
  }

  void recordAttempt(Map<String, Object> row, Instant start, Result r) {
    String outcome = r.outcome();
    int count = (int) row.get("attempts") + 1;
    String dead =
        switch (outcome) {
          case "success" -> null;
          case "permanent_failure" -> r.reason();
          default -> count >= settings.n("FORWARD_MAX_ATTEMPTS", 15) ? "max_attempts" : null;
        };
    boolean ok = outcome.equals("success");
    String status = ok ? "succeeded" : dead == null ? "pending" : "dead";
    String error = ok ? null : r.error != null ? r.error : "HTTP " + r.code;
    double cap =
        Math.min(
            settings.dec("FORWARD_MAX_DELAY_SECONDS", 3600),
            settings.dec("FORWARD_BASE_DELAY_SECONDS", 10)
                * Math.pow(settings.dec("FORWARD_BACKOFF_FACTOR", 2), count - 1));
    double delay = Math.max(1, ThreadLocalRandom.current().nextDouble(cap));
    tx.executeWithoutResult(
        t -> {
          var seq =
              db.queryForList(
                  "update deliveries set"
                      + " status=?,attempts=attempts+1,attempt_seq=attempt_seq+1,last_error=?,locked_until=null,lease_token=null,dead_reason=?,delivered_at=case"
                      + " when ? then now() end,next_attempt_at=case when ? then now()+interval '1"
                      + " second'*? else next_attempt_at end where id=? and lease_token=? returning"
                      + " attempt_seq",
                  Integer.class,
                  status,
                  error,
                  dead,
                  ok,
                  status.equals("pending"),
                  delay,
                  row.get("id"),
                  row.get("lease_token"));
          if (seq.isEmpty()) {
            metrics.inc("lease_lost");
            return;
          }
          db.update(
              "insert into"
                  + " delivery_attempts(delivery_id,attempt_number,attempted_at,status_code,duration_ms,response_snippet,error,outcome)"
                  + " values(?,?,?,?,?,?,?,?)",
              row.get("id"),
              seq.getFirst(),
              Timestamp.from(start),
              r.code,
              Math.max(0, System.currentTimeMillis() - start.toEpochMilli()),
              r.snippet,
              error,
              outcome);
          org.slf4j.LoggerFactory.getLogger(Forwarder.class)
              .atInfo()
              .addKeyValue("delivery_id", row.get("id"))
              .addKeyValue("attempt", seq.getFirst())
              .addKeyValue("outcome", outcome)
              .log("delivery_attempt");
          metrics.inc("delivery_attempts", "outcome", outcome);
          if (dead != null) metrics.inc("delivery_dead", "reason", dead);
        });
  }
}
