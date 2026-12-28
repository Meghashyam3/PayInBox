// SPDX-License-Identifier: Apache-2.0
import java.net.URI;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.SecureRandom;
import java.time.*;
import java.util.*;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/** FR-071. Run from the repository root. No credentials are read from disk. */
class Quickstart {
  static final Path example = Path.of("examples", "merchant-demo");
  static final Map<String, String> keys = new HashMap<>();
  static final HttpClient http =
      HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

  static void execute(List<String> command) throws Exception {
    var process = new ProcessBuilder(command).inheritIO();
    process.environment().putAll(keys);
    process.environment().put("COMPOSE_DISABLE_ENV_FILE", "1");
    if (process.start().waitFor() != 0)
      throw new IllegalStateException(command.getFirst() + " failed");
  }

  static void compose(String... args) throws Exception {
    var cmd =
        new ArrayList<>(
            List.of(
                "docker",
                "compose",
                "-p",
                "payinbox-merchant-demo",
                "-f",
                example.resolve("compose.yaml").toString()));
    cmd.addAll(List.of(args));
    execute(cmd);
  }

  static void build(Path pom) throws Exception {
    boolean win = System.getProperty("os.name").startsWith("Windows");
    String mvn = win ? "mvn.cmd" : "mvn";
    var local = Path.of(".tools/apache-maven-3.9.11/bin", mvn);
    var cmd = new ArrayList<String>();
    if (win) cmd.addAll(List.of("cmd.exe", "/d", "/c"));
    cmd.add(Files.exists(local) ? local.toString() : mvn);
    if (Files.exists(local)) cmd.add("-Dmaven.repo.local=.tools/repo");
    cmd.addAll(List.of("-B", "-ntp", "-f", pom.toString(), "-Dmaven.test.skip=true", "package"));
    execute(cmd);
  }

  static String request(HttpRequest.Builder builder) throws Exception {
    var response =
        http.send(
            builder.timeout(Duration.ofSeconds(5)).build(), HttpResponse.BodyHandlers.ofString());
    if (response.statusCode() != 200)
      throw new IllegalStateException("HTTP " + response.statusCode());
    return response.body();
  }

  static void simulate() throws Exception {
    var order = "order_" + UUID.randomUUID().toString().replace("-", "");
    byte[] body =
        ("""
        {"event":"order.paid","created_at":%d,"payload":{
        "payment":{"entity":{"id":"pay_%s","order_id":"%s","status":"captured","amount":50000,"currency":"INR","captured":true}},
        "order":{"entity":{"id":"%s","status":"paid","amount":50000,"currency":"INR"}}}}
        """)
            .formatted(Instant.now().getEpochSecond(), order, order, order)
            .getBytes(StandardCharsets.UTF_8);
    Mac mac = Mac.getInstance("HmacSHA256");
    mac.init(
        new SecretKeySpec(
            keys.get("DEMO_WEBHOOK_KEY").getBytes(StandardCharsets.US_ASCII), "HmacSHA256"));
    var event =
        HttpRequest.newBuilder(URI.create("http://127.0.0.1:18080/webhooks/razorpay"))
            .header("Content-Type", "application/json")
            .header("X-Razorpay-Event-Id", "evt_" + order)
            .header("X-Razorpay-Signature", HexFormat.of().formatHex(mac.doFinal(body)))
            .POST(HttpRequest.BodyPublishers.ofByteArray(body));
    for (String status : List.of("accepted", "duplicate")) {
      String result = request(event);
      System.out.println("Inbox " + result);
      if (!result.contains("\"" + status + "\""))
        throw new IllegalStateException("Expected " + status);
    }
    var orders = URI.create("http://127.0.0.1:19080/orders");
    for (int i = 0; i < 120; i++) {
      String result = request(HttpRequest.newBuilder(orders));
      if (result.contains("\"id\":\"" + order + "\"")
          && result.contains("\"status\":\"paid\"")
          && result.contains("\"updates\":1")
          && result.contains("\"unique_events\":2")) {
        System.out.println("Merchant " + result);
        System.out.println("Inspect " + orders);
        return;
      }
      Thread.sleep(250);
    }
    throw new IllegalStateException("Merchant did not receive both deliveries");
  }

  public static void main(String[] args) throws Exception {
    if (!Files.isRegularFile(example.resolve("compose.yaml")))
      throw new IllegalArgumentException("Run from the PayInBox root");
    var random = new SecureRandom();
    for (String name :
        List.of(
            "DEMO_METRICS_TOKEN",
            "DEMO_DB_PASSWORD",
            "DEMO_ADMIN_KEY",
            "DEMO_FORWARD_KEY",
            "DEMO_WEBHOOK_KEY")) {
      byte[] bytes = new byte[32];
      random.nextBytes(bytes);
      keys.put(name, HexFormat.of().formatHex(bytes));
    }
    if (Arrays.equals(args, new String[] {"down"})) {
      compose("down");
      return;
    }
    if (Arrays.equals(args, new String[] {"--test-webhook"})) {
      String test = System.getenv("PAYINBOX_SMOKE_SECRET");
      if (test == null || test.length() < 32 || !test.matches("[A-Za-z0-9_-]+"))
        throw new IllegalArgumentException("Set a dedicated random test webhook secret");
      keys.put("DEMO_WEBHOOK_KEY", test);
    } else if (args.length > 0) throw new IllegalArgumentException("Use --test-webhook or down");
    long start = System.nanoTime();
    build(Path.of("pom.xml"));
    build(example.resolve("pom.xml"));
    compose("up", "--build", "--force-recreate", "-d", "--wait", "--wait-timeout", "180");
    simulate();
    System.out.printf("Demo verified in %.1f seconds%n", (System.nanoTime() - start) / 1e9);
  }
}
