"""Usage data shared by every provider and the presentation layer."""

from __future__ import annotations

import math
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime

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
    duration: float | None = None

    def __post_init__(self) -> None:
        if self.percent >= 100 and not self.limited:
            object.__setattr__(self, "limited", True)

    def used_percent(self) -> str:
        return f"{self.percent:.1f}".removesuffix(".0") + "%"

    def elapsed(self, now: float) -> float | None:
        if self.resets_at is None or not self.duration or now >= self.resets_at:
            return None
        return max(0.0, 1 - (self.resets_at - now) / self.duration)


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


def month_before(timestamp: float) -> float:
    moment = datetime.fromtimestamp(timestamp)
    year, month = moment.year, moment.month - 1
    if month == 0:
        year, month = year - 1, 12
    day = min(moment.day, monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day).timestamp()


def epoch_seconds(value: object) -> float | None:
    """Return a Unix timestamp from seconds, or None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None
