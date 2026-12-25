"""An interval for a rate and a test for two arms on the same cases. Standard library only.

Both are for the eval report (#198). The counts there are small, so the formulas are the
ones that hold at small counts: the Wilson score interval, which stays inside 0 to 1, and
the exact form of McNemar's test, which makes no large-sample approximation.
"""

from __future__ import annotations

import math

# Two-sided 95%.
Z_95 = 1.959964


def wilson(successes: int, trials: int, z: float = Z_95) -> tuple[float, float] | None:
    """The Wilson score interval for *successes* out of *trials*, or None with no trials.

    The interval treats the trials as independent. Repeats of one case are not, so an
    interval over pooled repeats is narrower than the truth.
    """
    if trials <= 0:
        return None
    if not 0 <= successes <= trials:
        raise ValueError(f"{successes} successes out of {trials} trials")
    p = successes / trials
    shrink = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / shrink
    half = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / shrink
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(only_a: int, only_b: int) -> float:
    """Two-sided exact McNemar p-value for paired yes/no outcomes.

    *only_a* is the number of pairs where A succeeded and B did not, *only_b* the reverse.
    Pairs where both agree carry no information and are not passed in. Under "no
    difference" each disagreeing pair is a fair coin, so the p-value is the chance of a
    split at least this uneven. With no disagreeing pair there is nothing to test: 1.0.
    """
    if only_a < 0 or only_b < 0:
        raise ValueError("counts cannot be negative")
    n = only_a + only_b
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(only_a, only_b) + 1))
    return min(1.0, 2 * tail / 2**n)
