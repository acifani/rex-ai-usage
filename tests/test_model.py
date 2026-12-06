"""Tests for the shared usage data types."""

from __future__ import annotations

import math

import pytest

from rex_ai_usage.model import Meter, Unavailable, percentage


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
