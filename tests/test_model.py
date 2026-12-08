"""Tests for the shared usage data types."""

from __future__ import annotations

import math
from datetime import datetime

import pytest

from rex_ai_usage.model import Meter, Unavailable, month_before, percentage


@pytest.mark.parametrize(
    "value", [True, False, math.nan, math.inf, -math.inf, -1, -0.5, "1", None]
)
def test_percentage_rejects(value: object) -> None:
    with pytest.raises(ValueError, match="percentage"):
        percentage(value)


@pytest.mark.parametrize(
    ("value", "expected"), [(0, 0.0), (5, 5.0), (12.5, 12.5), (250, 250.0)]
)
def test_percentage_accepts(value: float, expected: float) -> None:
    result = percentage(value)
    assert result == expected
    assert isinstance(result, float)


def test_meter_limited_rule() -> None:
    assert Meter("x", 100).limited
    assert Meter("x", 120).limited
    assert not Meter("x", 99.9).limited
    assert Meter("x", 10, limited=True).limited


def test_unavailable_short_form() -> None:
    assert str(Unavailable("Nope.")) == "Nope."
    assert Unavailable("Nope.").short == "error"
    assert Unavailable("Nope.", "no key").short == "no key"


def test_elapsed_midway() -> None:
    assert Meter("x", 0, resets_at=150, duration=100).elapsed(100) == 0.5


@pytest.mark.parametrize(
    "meter",
    [
        Meter("x", 0, duration=100),
        Meter("x", 0, resets_at=150),
        Meter("x", 0, resets_at=150, duration=0),
        Meter("x", 0, resets_at=100, duration=100),
        Meter("x", 0, resets_at=90, duration=100),
    ],
)
def test_elapsed_unknown(meter: Meter) -> None:
    assert meter.elapsed(100) is None


def test_elapsed_clamps_to_window() -> None:
    assert Meter("x", 0, resets_at=500, duration=100).elapsed(100) == 0


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        ((2026, 1, 15, 14), (2025, 12, 15, 14)),
        ((2026, 3, 31, 9, 30), (2026, 2, 28, 9, 30)),
        ((2028, 3, 31, 9, 30), (2028, 2, 29, 9, 30)),
        ((2026, 5, 31), (2026, 4, 30)),
    ],
)
def test_month_before(start: tuple[int, ...], expected: tuple[int, ...]) -> None:
    assert month_before(datetime(*start).timestamp()) == datetime(*expected).timestamp()
