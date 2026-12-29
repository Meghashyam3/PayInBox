// SPDX-License-Identifier: Apache-2.0
package io.payinbox.example;

import com.sun.net.httpserver.*;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.time.Clock;
import java.util.*;
import java.util.concurrent.Executors;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import tools.jackson.databind.*;
import tools.jackson.databind.json.JsonMapper;

/** FR-070. A local merchant with one process-lifetime order ledger. */
public final class Merchant implements AutoCloseable {
  private static final JsonMapper JSON =
      JsonMapper.builder()
          .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
          .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
          .build();
  private static final int MAX_BYTES = 1_048_576;
  private final SecretKeySpec key;
  private final Clock clock;
  private final String ordersToken;
  private final HttpServer server;
  private final Set<UUID> seen = new HashSet<>();
  private final Map<String, Order> orders = new TreeMap<>();

  record Order(String id, String status, int updates) {}

  static final List<String> STATES = List.of("failed", "authorized", "paid", "refunded");

  Merchant(InetSocketAddress address, String secret, Clock clock) throws IOException {
    this(address, secret, clock, null);
  }

  Merchant(InetSocketAddress address, String secret, Clock clock, String ordersToken)
      throws IOException {
    if (ordersToken != null && ordersToken.strip().length() < 32)
      throw new IllegalArgumentException("Invalid merchant orders token");
    this.ordersToken = ordersToken;
    if (secret == null || secret.strip().length() < 32 || secret.startsWith("CHANGE_ME"))
      throw new IllegalArgumentException(
          "Set PAYINBOX_FORWARD_SECRET to a random value of at least 32 characters");
    this.clock = clock;
    key = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256");
    server = HttpServer.create(address, 32);
    server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
    server.createContext("/", this::handle);
    server.start();
  }

  int port() {
    return server.getAddress().getPort();
  }

  public void close() {
    server.stop(0);
  }

  public static void main(String[] args) throws IOException {
    if (!"development".equals(System.getenv("PAYINBOX_ENVIRONMENT")))
      throw new IllegalStateException("Demo requires development mode");
    var merchant =
        new Merchant(
            new InetSocketAddress(9000),
            System.getenv("PAYINBOX_FORWARD_SECRET"),
            Clock.systemUTC(),
            System.getenv("MERCHANT_ORDERS_TOKEN"));
    Runtime.getRuntime().addShutdownHook(new Thread(merchant::close));
  }

  private void handle(HttpExchange x) throws IOException {
    try (x) {
      String path = x.getRequestURI().getPath();
      if (path.equals("/health") && x.getRequestMethod().equals("GET")) {
        reply(x, 200, Map.of("status", "ok"));
        return;
      }
      if (path.equals("/orders") && x.getRequestMethod().equals("GET")) {
        var auth = x.getRequestHeaders().get("Authorization");
        if (ordersToken != null
            && (auth == null
                || auth.size() != 1
                || !MessageDigest.isEqual(
                    ("Bearer " + ordersToken).getBytes(StandardCharsets.UTF_8),
                    auth.getFirst().getBytes(StandardCharsets.UTF_8)))) {
          reply(x, 401, Map.of("error", "unauthorized"));
          return;
        }
        reply(x, 200, snapshot());
        return;
      }
      if (!path.equals("/events")) {
        reply(x, 404, Map.of("error", "not_found"));
        return;
      }
      if (!x.getRequestMethod().equals("POST")) {
        reply(x, 405, Map.of("error", "method"));
        return;
      }
      byte[] body = x.getRequestBody().readNBytes(MAX_BYTES + 1);
      if (body.length > MAX_BYTES) {
        reply(x, 413, Map.of("error", "too_large"));
        return;
      }
      Headers h = x.getRequestHeaders();
      if (!verified(body, header(h, "Timestamp"), header(h, "Signature"))) {
        reply(x, 401, Map.of("error", "invalid_signature_or_time"));
        return;
      }
      String result;
      try {
        String id = header(h, "Event-Id");
        UUID uuid = UUID.fromString(id);
        var envelope = JSON.readTree(body);
        if (!uuid.toString().equals(id) || !id.equals(envelope.path("id").stringValue()))
          throw new IllegalArgumentException();
        result = apply(uuid, envelope);
      } catch (IllegalArgumentException | tools.jackson.core.JacksonException e) {
        reply(x, 400, Map.of("error", "invalid_envelope"));
        return;
      }
      reply(x, 200, Map.of("status", result));
    }
  }

  private static String header(Headers h, String name) {
    var values = h.get("X-PayInbox-" + name);
    return values != null && values.size() == 1 ? values.getFirst() : "";
  }

  private boolean verified(byte[] body, String timestamp, String signature) {
    if (!timestamp.matches("[0-9]{1,12}") || !signature.matches("[0-9a-fA-F]{64}")) return false;
    long now = clock.instant().getEpochSecond(), stamp = Long.parseLong(timestamp);
    if (stamp < now - 300 || stamp > now + 300) return false;
    try {
      Mac mac = Mac.getInstance("HmacSHA256");
      mac.init(key);
      mac.update((timestamp + ".").getBytes(StandardCharsets.US_ASCII));
      return MessageDigest.isEqual(mac.doFinal(body), HexFormat.of().parseHex(signature));
    } catch (GeneralSecurityException e) {
      throw new IllegalStateException(e);
    }
  }

  private synchronized Map<String, Object> snapshot() {
    return Map.of("orders", List.copyOf(orders.values()), "unique_events", seen.size());
  }

  // Deduplication and the order update share one critical section.
  private synchronized String apply(UUID id, JsonNode envelope) {
    if (seen.contains(id)) return "duplicate";
    String type = envelope.path("type").asString("");
    String state =
        switch (type) {
          case "order.paid", "payment.captured" -> "paid";
          case "payment.authorized" -> "authorized";
          case "payment.failed" -> "failed";
          case "payment.refunded" -> "refunded";
          case "refund.created", "refund.processed", "refund.failed" -> null;
          default -> throw new IllegalArgumentException();
        };
    String kind = type.substring(0, type.indexOf('.'));
    var entity = envelope.path(kind);
    String entityId = entity.path("id").stringValue();
    if (entityId == null || entityId.isBlank()) throw new IllegalArgumentException();
    String orderId =
        kind.equals("order")
            ? entityId
            : entity.path("order_id").isString() ? entity.path("order_id").stringValue() : null;
    if (state != null && orderId != null && !orderId.isBlank()) {
      var previous = orders.get(orderId);
      if (previous == null || STATES.indexOf(state) > STATES.indexOf(previous.status()))
        orders.put(
            orderId, new Order(orderId, state, previous == null ? 1 : previous.updates() + 1));
    }
    seen.add(id);
    return "accepted";
  }

  private static void reply(HttpExchange x, int status, Object value) throws IOException {
    byte[] json = JSON.writeValueAsBytes(value);
    x.getResponseHeaders().set("Content-Type", "application/json");
    x.sendResponseHeaders(status, json.length);
    x.getResponseBody().write(json);
  }
}
