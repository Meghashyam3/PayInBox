package io.payinbox;

import java.util.*;

record Machine(String kind, String target, Long amount, String currency, long refunded) {
  static final List<String> ranks =
      List.of("created", "failed", "authorized", "captured", "refunded");
  static final Set<String> refunds = Set.of("pending", "failed", "processed");

  record Decision(String state, String reason) {
    boolean applied() {
      return reason.equals("advanced") || reason.equals("first_seen");
    }
  }

  Decision decide(String current, Long stored, String unit) {
    boolean payment = kind.equals("payment");
    boolean known =
        switch (kind) {
          case "payment" -> ranks.indexOf(target) > 0;
          case "refund" -> refunds.contains(target);
          case "order" -> target.equals("paid");
          default -> false;
        };
    if (!known)
      return new Decision(
          current, payment && target.equals("created") ? "not_progress" : "unknown_status");
    Long limit = stored == null ? amount : stored;
    if (!kind.equals("order")
        && ((stored != null && amount != null && !stored.equals(amount))
            || (unit != null && currency != null && !unit.equals(currency))
            || (payment && limit != null && refunded > limit)))
      return new Decision(current, "amount_mismatch");
    if (current == null) return new Decision(target, "first_seen");
    if (current.equals(target)) return new Decision(current, "duplicate_state");
    if (payment ? ranks.indexOf(target) < ranks.indexOf(current) : !current.equals("pending"))
      return new Decision(
          current,
          payment || target.equals("pending") ? "stale_regression" : "conflicting_terminal");
    return new Decision(target, "advanced");
  }

  enum Relation {
    EQUAL,
    REMOTE_AHEAD,
    REMOTE_BEHIND,
    INCONSISTENT,
    UNKNOWN_STATUS
  }

  Relation compare(String local) {
    if (kind.equals("order")) throw new IllegalArgumentException();
    boolean payment = kind.equals("payment");
    if (!(payment ? ranks.contains(target) : refunds.contains(target)))
      return Relation.UNKNOWN_STATUS;
    if (local.equals(target)) return Relation.EQUAL;
    if (payment)
      return ranks.indexOf(target) > ranks.indexOf(local)
          ? Relation.REMOTE_AHEAD
          : Relation.REMOTE_BEHIND;
    if (local.equals("pending")) return Relation.REMOTE_AHEAD;
    return target.equals("pending") ? Relation.REMOTE_BEHIND : Relation.INCONSISTENT;
  }

  static boolean eligible(String k, String s) {
    return k.equals("payment") && ("authorized".equals(s) || "failed".equals(s))
        || k.equals("refund") && "pending".equals(s);
  }
}
