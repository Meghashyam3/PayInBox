package io.payinbox;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.util.*;
import org.slf4j.*;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;

@Component
class Correlation extends OncePerRequestFilter {
  private final Settings settings;

  Correlation(Settings settings) {
    this.settings = settings;
  }

  private static final Logger log = LoggerFactory.getLogger(Correlation.class);

  protected void doFilterInternal(
      HttpServletRequest req, HttpServletResponse res, FilterChain chain)
      throws java.io.IOException, ServletException {
    var ids = Collections.list(req.getHeaders("X-Request-Id"));
    String id =
        ids.size() == 1 && ids.getFirst().matches("[a-zA-Z0-9-]{1,64}")
            ? ids.getFirst()
            : UUID.randomUUID().toString();
    res.setHeader("X-Request-Id", id);
    long start = System.nanoTime();
    try (var ignored = MDC.putCloseable("request_id", id)) {
      try {
        if (req.getRequestURI().startsWith("/admin/")
            && !Api.authorized(req, settings.get("ADMIN_API_KEY"))) {
          log.warn("admin_unauthorised");
          res.setStatus(401);
          res.setHeader("WWW-Authenticate", "Bearer");
          res.setContentType("application/json");
          res.getWriter().write(Wire.json.writeValueAsString(Admin.deniedBody()));
          return;
        }
        chain.doFilter(req, res);
      } finally {
        log.atInfo()
            .addKeyValue("status", res.getStatus())
            .addKeyValue("duration_ms", (System.nanoTime() - start) / 1000000)
            .addKeyValue("component", "api")
            .log(req.getRequestURI().startsWith("/admin/") ? "admin_request" : "request_complete");
      }
    }
  }
}
