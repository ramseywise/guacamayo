"""The interval and the paired test, against values worked by hand."""

import pytest

from review import stats


@pytest.mark.parametrize(
    ("successes", "trials", "low", "high"),
    [
        # 8/10: centre (0.8 + z²/20) / (1 + z²/10) = 0.7167, half-width 0.2266.
        (8, 10, 0.4902, 0.9433),
        # 0/10: the lower bound is 0 and the upper is z² / (10 + z²).
        (0, 10, 0.0, 0.2775),
        (10, 10, 0.7225, 1.0),
        (50, 100, 0.4038, 0.5962),
    ],
)
def test_wilson_matches_hand_worked_intervals(successes, trials, low, high):
    got = stats.wilson(successes, trials)
    assert got == pytest.approx((low, high), abs=5e-5)


def test_wilson_has_no_interval_without_trials_and_rejects_impossible_counts():
    assert stats.wilson(0, 0) is None
    with pytest.raises(ValueError):
        stats.wilson(3, 2)
    with pytest.raises(ValueError):
        stats.wilson(-1, 2)


@pytest.mark.parametrize(
    ("only_a", "only_b", "p"),
    [
        (4, 1, 0.375),  # 2 * (C(5,0) + C(5,1)) / 2^5 = 12/32
        (1, 4, 0.375),  # the test has no direction
        (0, 5, 0.0625),  # 2 * 1/32
        (2, 1, 1.0),  # 2 * (1 + 3)/8 = 1
        (3, 3, 1.0),  # past 1 before the cap
        (0, 0, 1.0),  # no discordant pair: nothing to tell the arms apart
        (0, 10, 2 / 1024),
    ],
)
def test_mcnemar_matches_the_exact_binomial(only_a, only_b, p):
    assert stats.mcnemar_exact(only_a, only_b) == pytest.approx(p)


def test_mcnemar_rejects_negative_counts():
    with pytest.raises(ValueError):
        stats.mcnemar_exact(-1, 2)
