"""Shared builders for layout and terminal tests."""

from __future__ import annotations

import curses
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rex_ai_usage.config import Thresholds
from rex_ai_usage.dashboard import ProviderStatus
from rex_ai_usage.layout import ASCII_GLYPHS, UNICODE_GLYPHS, Line, plain_text
from rex_ai_usage.model import Meter, Reading
from rex_ai_usage.providers import PROVIDERS

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


def utc(*args: int) -> float:
    return datetime(*args, tzinfo=timezone.utc).timestamp()


U = UNICODE_GLYPHS
A = ASCII_GLYPHS
T = Thresholds(warn=50, critical=80)
NOW = 1_796_562_000.0  # a fixed instant; clock strings below assume TZ=UTC


def meter(
    window: str,
    percent: float,
    ahead: float | None = None,
    reset_text: str | None = None,
    limited: bool = False,
) -> Meter:
    resets_at = None if ahead is None else NOW + ahead
    return Meter(window, percent, resets_at, reset_text, limited)


def status(
    *meters: Meter,
    error: str | None = None,
    cached: bool = False,
    updated: float | None = NOW - 600,
) -> ProviderStatus:
    return ProviderStatus(Reading(tuple(meters), cached), updated, error)


def failed(
    message: str = "Couldn't read usage.", short: str = "error"
) -> ProviderStatus:
    return ProviderStatus(error=message, error_short=short)


def realistic() -> dict[str, ProviderStatus]:
    return {
        "claude": status(
            meter("Session", 4, 17100), meter("Weekly", 16, 5 * 86400 + 9 * 3600)
        ),
        "codex": status(
            meter("5-hour", 0, 4 * 3600 + 700), meter("Weekly", 50, 4 * 86400 + 7200)
        ),
        "go": failed(
            "No Go key. Set OPENCODE_GO_API_KEY or install the key file.", "no key"
        ),
    }


def scenarios() -> dict[str, tuple[dict[str, ProviderStatus], set[str]]]:
    long_error = "Something went badly wrong while talking to the provider. " * 4
    return {
        "loading": (
            {k: ProviderStatus() for k in PROVIDERS},
            set(PROVIDERS),
        ),
        "all failed": ({k: failed() for k in PROVIDERS}, set()),
        "mixed": (realistic(), set()),
        "go limited": (
            {
                "claude": status(meter("Session", 1, 60), meter("Weekly", 1, 60)),
                "codex": status(meter("5-hour", 1, 60), meter("Weekly", 1, 60)),
                "go": status(meter("5-hour", 100, 3600, limited=True)),
            },
            set(),
        ),
        "stale and cached": (
            {
                "claude": status(meter("Session", 30, 600), error="boom"),
                "codex": status(meter("5-hour", 85, 600), cached=True),
                "go": status(
                    meter("5-hour", 55, 600),
                    meter("Weekly", 90, 9e5),
                    meter("Monthly", 100, 9e6, limited=True),
                    error="boom",
                    updated=None,
                ),
            },
            {"claude", "go"},
        ),
        "long errors": ({k: failed(long_error) for k in PROVIDERS}, set()),
        "reset text only": (
            {
                "claude": ProviderStatus(
                    Reading((Meter("Session", 12, reset_text="Dec 11, 10pm (UTC)"),))
                ),
                "codex": status(meter("5-hour", 3)),
                "go": ProviderStatus(
                    Reading((Meter("Weekly", 70, reset_text="x" * 80),))
                ),
            },
            set(),
        ),
    }


def text_of(lines: list[Line]) -> list[str]:
    return [plain_text(line) for line in lines]


class FakeWindow:
    def __init__(self, height: int, width: int, keys: list[int] | None = None) -> None:
        self.height, self.width = height, width
        self.keys = list(keys or [])
        self.resizes: dict[int, tuple[int, int]] = {}
        self.grid = [[" "] * width for _ in range(height)]
        self.dumps: list[str] = []
        self.refreshes = 0
        self.timeouts: list[int] = []
        self.keypad_on = False
        self.calls = 0

    def getmaxyx(self) -> tuple[int, int]:
        return self.height, self.width

    def erase(self) -> None:
        self.grid = [[" "] * self.width for _ in range(self.height)]

    def refresh(self) -> None:
        self.refreshes += 1
        self.dumps.append(self.dump())

    def timeout(self, ms: int) -> None:
        self.timeouts.append(ms)

    def keypad(self, flag: bool) -> None:
        self.keypad_on = flag

    def getch(self) -> int:
        self.calls += 1
        if self.calls in self.resizes:
            self.height, self.width = self.resizes[self.calls]
            self.erase()
        return self.keys.pop(0) if self.keys else ord("q")

    def addnstr(self, y: int, x: int, text: str, n: int, attr: int = 0) -> None:
        if not (0 <= y < self.height and 0 <= x < self.width):
            raise curses.error("out of bounds")
        for offset, char in enumerate(text[:n]):
            if x + offset >= self.width:
                raise curses.error("past the right edge")
            if y == self.height - 1 and x + offset == self.width - 1:
                raise curses.error("bottom-right cell")
            self.grid[y][x + offset] = char

    def addstr(self, y: int, x: int, text: str, attr: int = 0) -> None:
        self.addnstr(y, x, text, len(text), attr)

    def dump(self) -> str:
        return "\n".join("".join(row).rstrip() for row in self.grid)
