package io.payinbox;

import java.io.IOException;
import java.nio.file.*;
import java.util.*;

/** Share one standalone worker's counters with the API without exposing a second HTTP port. */
final class WorkerMetrics {
  static Path location(Settings settings) {
    String folder = settings.get("WORKER_METRICS_DIR");
    return folder.isBlank() ? null : Path.of(folder).resolve("worker.prom");
  }

  static void publish(Settings settings, Telemetry metrics) {
    Path path = location(settings);
    if (path == null) return;
    try {
      Files.createDirectories(path.getParent());
      Path temp = Files.createTempFile(path.getParent(), "metrics-", ".tmp");
      try {
        Files.writeString(temp, metrics.snapshot());
        Files.move(temp, path, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
      } finally {
        Files.deleteIfExists(temp);
      }
    } catch (IOException ex) {
      org.slf4j.LoggerFactory.getLogger(WorkerMetrics.class).warn("worker_metrics_write_failed");
    }
  }

  static String read(Settings settings) {
    Path path = location(settings);
    if (path == null || !Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS)) return "";
    try {
      if (Files.size(path) > 1048576) return "";
      return Files.readString(path);
    } catch (IOException ex) {
      return "";
    }
  }
}
