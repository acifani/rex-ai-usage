"""Usage data shared by every provider and the presentation layer."""

from __future__ import annotations

import math
from dataclasses import dataclass

MONTHS = (
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
)


@dataclass(frozen=True)
class Meter:
    window: str
    percent: float
    resets_at: float | None = None
    reset_text: str | None = None
    limited: bool = False

    def __post_init__(self) -> None:
        if self.percent >= 100 and not self.limited:
            object.__setattr__(self, "limited", True)

    def used_percent(self) -> str:
        return f"{self.percent:.1f}".removesuffix(".0") + "%"


@dataclass(frozen=True)
class Reading:
    meters: tuple[Meter, ...]
    cached: bool = False


class Unavailable(Exception):
    """A fixed, safe message for the dashboard, with a one- or two-word form.

    The short form is what the single-line main view shows next to a provider.
    """

    def __init__(self, message: str, short: str = "error") -> None:
        super().__init__(message)
        self.short = short


def percentage(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError("invalid used percentage")
    return float(value)


def epoch_seconds(value: object) -> float | None:
    """Return a Unix timestamp from seconds, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None
