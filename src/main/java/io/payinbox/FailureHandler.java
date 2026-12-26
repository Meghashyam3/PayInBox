package io.payinbox;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.resource.NoResourceFoundException;

@RestControllerAdvice
class FailureHandler {
  @ExceptionHandler(NoResourceFoundException.class)
  ResponseEntity<?> missing() {
    return Api.error(404, "not_found", "Resource not found");
  }

  @ExceptionHandler(Exception.class)
  ResponseEntity<?> failed(Exception e) {
    org.slf4j.LoggerFactory.getLogger(FailureHandler.class)
        .error("request_failed type={}", e.getClass().getSimpleName());
    return Api.error(500, "internal_error", "Internal server error");
  }
}
