# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from enum import StrEnum


class Outcome(StrEnum):
    SUCCESS = "success"
    RETRYABLE = "retryable_failure"
    PERMANENT = "permanent_failure"


@dataclass(frozen=True)
class Classification:
    outcome: Outcome
    dead_reason: str | None = None


@dataclass(frozen=True)
class NextStep:
    status: str
    dead_reason: str | None = None
    retry: bool = False


def classify_result(status_code: int | None, error_kind: str | None) -> Classification:
    if error_kind == "target_not_allowed":
        return Classification(Outcome.PERMANENT, error_kind)
    if error_kind or status_code is None or status_code in (408, 429) or 500 <= status_code < 600:
        return Classification(Outcome.RETRYABLE)
    if 200 <= status_code < 300:
        return Classification(Outcome.SUCCESS)
    return Classification(
        Outcome.PERMANENT,
        "redirect_not_followed" if 300 <= status_code < 400 else "non_retryable_4xx",
    )


def decide_after_attempt(
    attempts_after: int, max_attempts: int, classification: Classification
) -> NextStep:
    if classification.outcome == Outcome.SUCCESS:
        return NextStep("succeeded")
    if classification.outcome == Outcome.PERMANENT:
        return NextStep("dead", classification.dead_reason)
    if attempts_after >= max_attempts:
        return NextStep("dead", "max_attempts")
    return NextStep("pending", retry=True)
