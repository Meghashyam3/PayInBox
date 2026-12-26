package io.payinbox;

import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class Telemetry {
  private final ConcurrentMap<String, DoubleAdder> values = new ConcurrentHashMap<>();
  private static final double[] bounds = {.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5};

  String labels(String... pairs) {
    var s = new java.util.StringJoiner(",", "{", "}");
    for (int i = 0; i < pairs.length; i += 2) s.add(pairs[i] + "=\"" + pairs[i + 1] + "\"");
    return pairs.length == 0 ? "" : s.toString();
  }

  void add(String name, double n) {
    values.computeIfAbsent(name, k -> new DoubleAdder()).add(n);
  }

  void inc(String name, String... pairs) {
    add(name + "_total" + labels(pairs), 1);
  }

  void duration(String name, long start, String... pairs) {
    double d = (System.nanoTime() - start) * 1e-9;
    String prefix = name + "_duration_seconds";
    add(prefix + "_sum" + labels(pairs), d);
    add(prefix + "_count" + labels(pairs), 1);
    var more = java.util.Arrays.copyOf(pairs, pairs.length + 2);
    more[pairs.length] = "le";
    for (double b : bounds) {
      more[pairs.length + 1] = "" + b;
      add(prefix + "_bucket" + labels(more), d <= b ? 1 : 0);
    }
    more[pairs.length + 1] = "+Inf";
    add(prefix + "_bucket" + labels(more), 1);
  }

  void success(String name) {
    var value = new DoubleAdder();
    value.add(System.currentTimeMillis() / 1000.0);
    values.put("worker_last_success_timestamp_seconds" + labels("loop", name), value);
  }

  String snapshot() {
    var result = new StringBuilder();
    new java.util.TreeMap<>(values)
        .forEach((k, v) -> result.append("payinbox_" + k + " " + v.sum() + "\n"));
    return result.toString();
  }

  String render(JdbcTemplate db, int stale) {
    var s = new StringBuilder("payinbox_build_info{version=\"0.7.0\"} 1\n");
    s.append(snapshot());
    for (String table : new String[] {"inbox_events", "deliveries"}) {
      boolean inbox = table.equals("inbox_events");
      for (String status :
          (inbox ? "pending processed failed ignored" : "pending succeeded dead").split(" "))
        s.append(
            "payinbox_"
                + table
                + labels("status", status)
                + " "
                + db.queryForObject(
                    "select count(*) from " + table + " where status=?", Long.class, status)
                + "\n");
      s.append(
          "payinbox_"
              + (inbox ? "inbox" : "deliveries")
              + "_oldest_pending_age_seconds "
              + db.queryForObject(
                  "select coalesce(extract(epoch from now()-min("
                      + (inbox ? "received_at" : "next_attempt_at")
                      + ")),0) from "
                      + table
                      + " where status='pending' and "
                      + (inbox ? "received_at" : "next_attempt_at")
                      + "<=now()",
                  Double.class)
              + "\n");
    }
    for (String k : new String[] {"payment", "refund"})
      s.append(
          "payinbox_stuck_entities"
              + labels("entity", k)
              + " "
              + db.queryForObject(
                  "select count(*) from "
                      + k
                      + "s where state in "
                      + (k.equals("payment") ? "('failed','authorized')" : "('pending')")
                      + " and updated_at<now()-interval '1 second'*?",
                  Long.class,
                  stale)
              + "\n");
    return s.toString();
  }
}
