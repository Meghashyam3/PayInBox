# SPDX-License-Identifier: Apache-2.0
from typing import Protocol


class RandomSource(Protocol):
    def uniform(self, a: float, b: float) -> float: ...


def next_delay(attempt: int, base: float, factor: float, cap: float, rng: RandomSource) -> float:
    if attempt < 1:
        raise ValueError("attempt must be positive")
    try:
        ceiling = min(cap, base * float(factor) ** (attempt - 1))
    except OverflowError:
        ceiling = cap
    return max(1.0, rng.uniform(0.0, ceiling))
