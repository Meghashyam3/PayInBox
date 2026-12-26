package io.payinbox;

import static io.payinbox.Wire.*;

import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;

@Component
record Gateway(Settings settings, Telemetry metrics) {
  static final HttpClient client =
      HttpClient.newBuilder().followRedirects(HttpClient.Redirect.NEVER).build();

  record Reply(String error, JsonNode data, JsonNode evidence, Integer retryAfter) {}

  static Reply failure(String error) {
    return new Reply(error, null, json.createObjectNode(), null);
  }

  interface Capture {
    void accept(int code, JsonNode data, String retryAfter) throws java.io.IOException;
  }

  Reply fetch(String k, String id) {
    return fetch(k, id, null);
  }

  Reply fetch(String k, String id, Capture capture) {
    if (!id.matches("[A-Za-z0-9_]{1,64}")) throw new IllegalArgumentException("invalid id");
    long start = System.nanoTime();
    String category = "error";
    try {
      String credentials =
          settings.get("RAZORPAY_KEY_ID") + ":" + settings.get("RAZORPAY_KEY_SECRET");
      var req =
          HttpRequest.newBuilder(URI.create(settings.base() + "/v1/" + k + "s/" + id))
              .timeout(Duration.ofMillis(settings.ms("RAZORPAY_HTTP_TIMEOUT_SECONDS", 10)))
              .header(
                  "Authorization",
                  "Basic "
                      + Base64.getEncoder()
                          .encodeToString(credentials.getBytes(StandardCharsets.UTF_8)))
              .GET()
              .build();
      var res = client.send(req, HttpResponse.BodyHandlers.ofByteArray());
      int code = res.statusCode();
      category =
          code == 429
              ? "429"
              : switch (code / 100) {
                case 2, 4, 5 -> code / 100 + "xx";
                default -> "error";
              };
      if (capture != null)
        capture.accept(
            code,
            read(new String(res.body(), StandardCharsets.UTF_8)),
            res.headers().firstValue("Retry-After").orElse(null));
      if (code == 429) {
        Integer retry = null;
        try {
          String value = res.headers().firstValue("Retry-After").orElse("");
          if (value.matches("[0-9]+")) retry = Integer.valueOf(value);
        } catch (NumberFormatException ignored) {
        }
        return new Reply("rate_limited", null, null, retry);
      }
      if (code == 401 || code == 403) return failure("gateway_auth");
      if (code == 404) return failure("not_found");
      if (code >= 500) return failure("unavailable");
      if (code != 200 && code != 400) return failure("protocol");
      var data = read(new String(res.body(), StandardCharsets.UTF_8));
      if (code == 400)
        return failure(
            data.at("/error/code").asText().equals("BAD_REQUEST_ERROR")
                    && data.at("/error/description")
                        .asText()
                        .toLowerCase(Locale.ROOT)
                        .contains("does not exist")
                ? "not_found"
                : "protocol");
      return parse(k, id, data);
    } catch (InterruptedException e) {
      Thread.currentThread().interrupt();
      return failure("unavailable");
    } catch (java.io.IOException e) {
      return failure("unavailable");
    } catch (RuntimeException e) {
      return failure("protocol");
    } finally {
      metrics.inc("gateway_api_requests", "endpoint", k, "status_class", category);
      org.slf4j.LoggerFactory.getLogger(Gateway.class)
          .info(
              "gateway_request endpoint={} status_class={} duration_ms={}",
              k,
              category,
              (System.nanoTime() - start) / 1000000);
    }
  }

  static Reply parse(String k, String id, JsonNode obj) {
    boolean payment = k.equals("payment");
    if (!required(obj, "id").equals(id)
        || number(obj, "amount") == null
        || required(obj, "currency").length() != 3
        || obj.has("entity") && !k.equals(field(obj, "entity"))) return failure("protocol");
    required(obj, "status");
    if (obj.hasNonNull("method") && !obj.get("method").isString()
        || obj.hasNonNull("created_at") && !obj.get("created_at").isIntegralNumber()
        || payment && obj.hasNonNull("refund_status") && !obj.get("refund_status").isString())
      return failure("protocol");
    if (!payment) required(obj, "payment_id");
    if (obj.hasNonNull("order_id") && !obj.get("order_id").isString()
        || obj.hasNonNull("captured") && !obj.get("captured").isBoolean())
      return failure("protocol");
    if (obj.hasNonNull("amount_refunded")) number(obj, "amount_refunded");
    var evidence = json.createObjectNode();
    for (String key :
        (payment
                ? "id status amount currency order_id captured refund_status amount_refunded"
                    + " created_at"
                : "id payment_id status amount currency created_at")
            .split(" "))
      if (obj.has(key) && obj.get(key).isValueNode()) evidence.set(key, obj.get(key));
    var data = evidence.deepCopy();
    if (data.path("amount_refunded").isNull()) data.remove("amount_refunded");
    if (payment && field(obj, "method") != null) data.put("method", field(obj, "method"));
    return new Reply(null, data, evidence, null);
  }
}
