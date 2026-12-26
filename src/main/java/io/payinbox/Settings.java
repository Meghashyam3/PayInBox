package io.payinbox;

import java.net.URI;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

@Component
record Settings(Environment env) {
  String get(String key, String fallback) {
    return env.getProperty("PAYINBOX_" + key, fallback);
  }

  String get(String key) {
    return get(key, "");
  }

  boolean flag(String key, boolean value) {
    String s = get(key, "" + value);
    require(key, s.matches("(?i)true|false"));
    return Boolean.parseBoolean(s);
  }

  int n(String key, int value, int low, int high) {
    try {
      int i = Integer.parseInt(get(key, "" + value));
      if (i >= low && i <= high) return i;
    } catch (NumberFormatException ignored) {
    }
    throw new IllegalArgumentException("PAYINBOX_" + key);
  }

  int n(String key, int value) {
    return n(key, value, 1, 86400);
  }

  static void require(String key, boolean ok) {
    if (!ok) throw new IllegalArgumentException("PAYINBOX_" + key);
  }

  double dec(String key, double fallback) {
    try {
      double d = Double.parseDouble(get(key, "" + fallback));
      if (d > 0 && Double.isFinite(d)) return d;
    } catch (Exception ignored) {
    }
    throw new IllegalArgumentException("PAYINBOX_" + key);
  }

  long ms(String key, double value) {
    return Math.round(1000 * dec(key, value));
  }

  boolean dev() {
    return get("ENVIRONMENT", "production").equals("development");
  }

  boolean reconcile() {
    return flag("RECONCILE_ENABLED", true);
  }

  String base() {
    return get("RAZORPAY_API_BASE_URL", "https://api.razorpay.com").replaceAll("/+$", "");
  }

  void range(String key, double fallback, double min, double max) {
    double value = dec(key, fallback);
    require(key, value >= min && value <= max);
  }

  boolean real(String value) {
    return !value
        .strip()
        .toLowerCase(java.util.Locale.ROOT)
        .matches(
            "change-me|changeme|secret|password|test|example|your-secret-here|00000000|12345678|change_me.*|x+|");
  }

  void validate(String mode) {
    String url = get("DATABASE_URL");
    try {
      require(
          "DATABASE_URL",
          url.startsWith("jdbc:postgresql://")
              && URI.create(url.substring(5)).getHost() != null
              && URI.create(url.substring(5)).getUserInfo() == null
              && !url.contains("?"));
    } catch (Exception e) {
      throw new IllegalArgumentException("PAYINBOX_DATABASE_URL");
    }
    require("DATABASE_URL", real(env.getProperty("POSTGRES_PASSWORD", "")));
    require("HOST", get("HOST", "0.0.0.0").matches("[A-Za-z0-9:.~-]+"));
    n("PORT", 8000, 1, 65535);
    n("MAX_BODY_BYTES", 1048576, 1024, 10485760);
    n("DB_POOL_SIZE", 5, 1, 50);
    n("DB_MAX_OVERFLOW", 10, 0, 100);
    n("DB_CONNECT_TIMEOUT_SECONDS", 5, 1, 60);
    n("PROCESSING_MAX_ATTEMPTS", 5, 1, 20);
    n("SHUTDOWN_GRACE_SECONDS", 30, 1, 300);
    n("FORWARD_MAX_ATTEMPTS", 15, 1, 100);
    n("WORKER_BATCH_SIZE", 10, 1, 100);
    range("WORKER_POLL_INTERVAL_SECONDS", 1, .1, 60);
    range("FORWARD_CONNECT_TIMEOUT_SECONDS", 3, .5, 30);
    range("FORWARD_READ_TIMEOUT_SECONDS", 10, 1, 120);
    range("FORWARD_BASE_DELAY_SECONDS", 10, 1, 3600);
    range("FORWARD_BACKOFF_FACTOR", 2, 1.1, 10);
    require(
        "FORWARD_MAX_DELAY_SECONDS",
        dec("FORWARD_MAX_DELAY_SECONDS", 3600) >= dec("FORWARD_BASE_DELAY_SECONDS", 10));
    require("LOG_FORMAT", get("LOG_FORMAT", "json").matches(dev() ? "json|console" : "json"));
    require("LOG_LEVEL", get("LOG_LEVEL", "INFO").matches("DEBUG|INFO|WARNING|ERROR"));
    if (!get("METRICS_TOKEN").isEmpty()) {
      required("METRICS_TOKEN");
      require("METRICS_TOKEN", get("METRICS_TOKEN").chars().noneMatch(Character::isWhitespace));
    }
    reconcile();
    if (!get("FORWARD_URL").isEmpty()) Forwarder.target(this);
    require("ENVIRONMENT", get("ENVIRONMENT", "production").matches("development|production"));
    require("RAZORPAY_KEY_ID", !dev() || !get("RAZORPAY_KEY_ID").strip().startsWith("rzp_live_"));
    require(
        "RAZORPAY_API_BASE_URL",
        base().startsWith("https://") || dev() && base().startsWith("http://"));
    try {
      URI u = URI.create(base());
      require(
          "RAZORPAY_API_BASE_URL",
          u.getHost() != null
              && u.getUserInfo() == null
              && u.getQuery() == null
              && u.getFragment() == null);
    } catch (Exception e) {
      throw new IllegalArgumentException("PAYINBOX_RAZORPAY_API_BASE_URL");
    }
    n("RECONCILE_INTERVAL_SECONDS", 300, 30, 86400);
    n("RECONCILE_STALE_AFTER_SECONDS", 900, 0, 604800);
    n("RECONCILE_MAX_AGE_SECONDS", 604800, 3600, 2592000);
    n("RECONCILE_BATCH_SIZE", 50, 1, 500);
    n("RECONCILE_MAX_API_CALLS_PER_RUN", 100, 1, 10000);
    n("RAZORPAY_HTTP_TIMEOUT_SECONDS", 10, 1, 60);
    if (mode.equals("reconcile") || mode.equals("worker") && reconcile()) {
      required("RAZORPAY_KEY_ID");
      required("RAZORPAY_KEY_SECRET");
    }
    if (mode.equals("serve")) {
      required("RAZORPAY_WEBHOOK_SECRETS");
      var keys = new java.util.HashSet<String>();
      for (String key : get("RAZORPAY_WEBHOOK_SECRETS").split(",", -1))
        require(
            "RAZORPAY_WEBHOOK_SECRETS",
            key.strip().length() >= 16 && keys.add(key.strip()) && real(key));
      required("ADMIN_API_KEY");
      require(
          "ADMIN_API_KEY",
          get("ADMIN_API_KEY").length() >= 32
              && get("ADMIN_API_KEY").chars().noneMatch(Character::isWhitespace));
    }
    if (mode.equals("worker")) {
      required("FORWARD_URL");
      required("FORWARD_SECRET");
      Forwarder.target(this);
      require("FORWARD_SECRET", get("FORWARD_SECRET").strip().length() >= 32);
      require(
          "LEASE_SECONDS",
          n("LEASE_SECONDS", 60)
              >= dec("FORWARD_CONNECT_TIMEOUT_SECONDS", 3)
                  + dec("FORWARD_READ_TIMEOUT_SECONDS", 10)
                  + 15);
    }
    for (String key : new String[] {"ALLOW_INSECURE_TARGETS", "ALLOW_PRIVATE_TARGETS"})
      require(key, dev() || !flag(key, false));
  }

  void required(String key) {
    require(key, real(get(key)));
  }
}
