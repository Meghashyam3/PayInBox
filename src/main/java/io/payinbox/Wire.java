package io.payinbox;

import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.SecretKeySpec;
import tools.jackson.databind.*;
import tools.jackson.databind.node.*;

final class Wire {
  static final ObjectMapper json =
      tools.jackson.databind.json.JsonMapper.builder()
          .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
          .build();

  static JsonNode read(Object value) {
    try {
      return json.readTree(value.toString());
    } catch (Exception e) {
      throw new IllegalArgumentException("invalid_json");
    }
  }

  static String sign(String secret, byte[] body) {
    try {
      Mac mac = Mac.getInstance("HmacSHA256");
      mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
      return HexFormat.of().formatHex(mac.doFinal(body));
    } catch (GeneralSecurityException e) {
      throw new IllegalStateException();
    }
  }

  static boolean equal(String a, String b) {
    return b != null
        && MessageDigest.isEqual(
            a.getBytes(StandardCharsets.UTF_8), b.getBytes(StandardCharsets.UTF_8));
  }

  static String field(JsonNode o, String key) {
    if (!o.path(key).isString()) return null;
    String s = o.path(key).stringValue();
    return s == null || s.isBlank() ? null : s;
  }

  static String required(JsonNode o, String key) {
    String s = field(o, key);
    if (s == null) throw new IllegalArgumentException("parse_error");
    return s;
  }

  static Long number(JsonNode o, String key) {
    if (!o.has(key)) return null;
    var v = o.get(key);
    if (!v.isIntegralNumber() || !v.canConvertToLong() || v.longValue() < 0)
      throw new IllegalArgumentException("parse_error");
    return v.longValue();
  }

  static Machine machine(String kind, String target, JsonNode obj) {
    return new Machine(
        kind,
        target,
        number(obj, "amount"),
        field(obj, "currency"),
        Objects.requireNonNullElse(number(obj, "amount_refunded"), 0L));
  }
}
