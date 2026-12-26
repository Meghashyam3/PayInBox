package io.payinbox;

import jakarta.annotation.PreDestroy;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.boot.*;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.stereotype.Component;

@SpringBootApplication
public class Application {
  public static void main(String[] args) throws Exception {
    TimeZone.setDefault(TimeZone.getTimeZone("UTC"));
    String mode = args.length == 0 ? "serve" : args[0];
    if (List.of(args).contains("--help")) {
      System.out.println(
          "PayInbox  serve [--with-worker] | worker | reconcile --once | migrate | version."
              + " Development suite: java scripts/Verify.java chaos list");
      return;
    }
    if (mode.equals("version")) {
      System.out.println("0.7.0");
      return;
    }
    boolean serve = mode.equals("serve"),
        worker = mode.equals("worker") || serve && List.of(args).contains("--with-worker");
    if (!List.of("serve", "worker", "migrate", "reconcile").contains(mode)
        || mode.equals("reconcile") && !List.of(args).contains("--once")) {
      System.err.println("Use serve [--with-worker], migrate, worker, reconcile --once or version");
      System.exit(2);
    }
    try {
      var s = new Settings(new StandardEnvironment());
      s.validate(mode);
      if (worker) s.validate("worker");
      int pool = s.n("DB_POOL_SIZE", 5, 1, 50);
      System.setProperty("spring.datasource.hikari.minimum-idle", "" + pool);
      System.setProperty(
          "spring.datasource.hikari.maximum-pool-size",
          "" + (pool + s.n("DB_MAX_OVERFLOW", 10, 0, 100)));
    } catch (IllegalArgumentException ex) {
      System.err.println("Invalid configuration " + ex.getMessage());
      System.exit(2);
    }
    var app = new SpringApplication(Application.class);
    if (!serve) app.setWebApplicationType(WebApplicationType.NONE);
    app.setDefaultProperties(Map.of("spring.main.log-startup-info", "false"));
    if (mode.equals("reconcile")) System.setProperty("logging.level.io.payinbox", "ERROR");
    var context =
        app.run(
            mode.equals("migrate") ? new String[] {"--spring.flyway.enabled=true"} : new String[0]);
    if (worker) {
      var workers = context.getBean(Workers.class);
      workers.start();
      if (!serve) workers.shareMetrics();
    }
    if (!serve && !worker) {
      int code = 0;
      try {
        if (mode.equals("reconcile")) {
          var result = context.getBean(Reconciler.class).run("manual");
          System.out.println(Wire.json.writeValueAsString(result));
          code =
              switch (result.outcome()) {
                case "completed" -> 0;
                case "skipped_lock_held" -> 3;
                default -> 1;
              };
        }
      } finally {
        context.close();
      }
      System.exit(code);
    }
  }
}

@Component
class Workers {
  final ScheduledExecutorService pool = Executors.newScheduledThreadPool(3);
  final Processor p;
  final Forwarder f;
  final Reconciler r;

  Workers(Processor p, Forwarder f, Reconciler r) {
    this.p = p;
    this.f = f;
    this.r = r;
  }

  void start() {
    long poll = p.settings().ms("WORKER_POLL_INTERVAL_SECONDS", 1);
    loop(
        "processor",
        () -> {
          for (int i = 0;
              i < p.settings().n("WORKER_BATCH_SIZE", 10) && !pool.isShutdown() && p.process();
              i++) {}
        },
        poll);
    loop("forwarder", () -> f.forward(pool::isShutdown), poll);
    if (p.settings().reconcile())
      loop(
          "reconciler",
          () -> r.run("schedule", pool::isShutdown),
          p.settings().n("RECONCILE_INTERVAL_SECONDS", 300) * 1000L);
  }

  void shareMetrics() {
    if (WorkerMetrics.location(p.settings()) != null)
      pool.scheduleWithFixedDelay(
          () -> WorkerMetrics.publish(p.settings(), p.metrics()), 0, 1, TimeUnit.SECONDS);
  }

  interface Task {
    void run() throws Exception;
  }

  void loop(String name, Task task, long period) {
    pool.scheduleWithFixedDelay(
        () -> {
          try {
            task.run();
            p.metrics().success(name);
          } catch (Exception e) {
            org.slf4j.LoggerFactory.getLogger(Workers.class)
                .error("worker_error loop={} type={}", name, e.getClass().getSimpleName());
          } finally {
            p.metrics().inc("worker_loop_iterations", "loop", name);
          }
        },
        0,
        period,
        TimeUnit.MILLISECONDS);
  }

  @PreDestroy
  void stop() throws InterruptedException {
    org.slf4j.LoggerFactory.getLogger(Workers.class).info("worker_shutdown");
    pool.shutdown();
    if (!pool.awaitTermination(p.settings().n("SHUTDOWN_GRACE_SECONDS", 30), TimeUnit.SECONDS))
      pool.shutdownNow();
  }
}
