"""Alerts for meters that get close to their limit.

Rex has no notification API, but it implements the Program Status Protocol
(OSC 7501): a program reports a "done" state with a message and Rex marks the
session until the user looks at it. Each batch of new alerts is delivered as one
such report, plus an optional terminal bell.
"""

from __future__ import annotations

import base64
import enum
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TextIO

from rex_ai_usage.config import Thresholds
from rex_ai_usage.dashboard import ProviderStatus
from rex_ai_usage.providers import PROVIDERS

APP_ID = "rex-ai-usage"
MESSAGE_LIMIT = 120
BELL = "\a"

_VALUE = re.compile(r"[A-Za-z0-9_.,+/=-]*")


class Level(enum.IntEnum):
    OK = 0
    WARN = 1
    CRITICAL = 2
    LIMIT = 3


MeterKey = tuple[str, str]


@dataclass(frozen=True)
class AlertState:
    """Remembered meter levels and the providers whose baseline is established."""

    levels: Mapping[MeterKey, Level] = field(default_factory=dict)
    baselined: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Alert:
    provider: str
    window: str
    percent: float
    level: Level

    def message(self) -> str:
        subject = f"{self.provider} {self.window}"
        if self.level is Level.LIMIT:
            return f"{subject} limit reached"
        percent = f"{self.percent:.1f}".removesuffix(".0")
        return f"{subject} at {percent}% used ({self.level.name.lower()})"


def level_of(percent: float, limited: bool, thresholds: Thresholds) -> Level:
    if limited:
        return Level.LIMIT
    if percent >= thresholds.critical:
        return Level.CRITICAL
    if percent >= thresholds.warn:
        return Level.WARN
    return Level.OK


def crossings(
    state: AlertState,
    provider: str,
    status: ProviderStatus,
    thresholds: Thresholds,
) -> tuple[AlertState, list[Alert]]:
    """Return the new state and the alerts a status update raises.

    The first fresh reading of a provider sets its baseline silently. After
    that, a meter alerts when its level rises above the level remembered for
    it; a meter seen for the first time counts as rising from OK. A lower level
    replaces the remembered one, so a later rise alerts again. Failed, stale and
    cached updates change nothing and do not set a baseline; meters missing
    from a fresh reading are forgotten.
    """
    reading = status.reading
    if status.error is not None or reading is None or reading.cached:
        return state, []

    armed = state.levels
    quiet = provider not in state.baselined
    remembered = {key: level for key, level in armed.items() if key[0] != provider}
    label = PROVIDERS[provider].label if provider in PROVIDERS else provider
    alerts: list[Alert] = []
    seen: set[MeterKey] = set()
    for meter in reading.meters:
        key = (provider, meter.window)
        level = level_of(meter.percent, meter.limited, thresholds)
        if key in seen:  # a window repeated within one reading
            remembered[key] = max(level, remembered[key])
            continue
        seen.add(key)
        remembered[key] = level
        if not quiet and level > armed.get(key, Level.OK):
            alerts.append(Alert(label, meter.window, meter.percent, level))
    return AlertState(remembered, state.baselined | {provider}), alerts


def printable(text: str) -> str:
    """Keep printable ASCII so the decoded message never holds a control character."""
    return "".join(c if " " <= c <= "~" else "?" for c in text)


def summary(alerts: list[Alert]) -> str:
    top = max(alerts, key=lambda alert: (alert.level, alert.percent))
    if len(alerts) == 1:
        text = top.message()
    else:
        text = f"{len(alerts)} usage alerts: {top.message()}"
    return printable(text)[:MESSAGE_LIMIT]


def report_sequence(alerts: list[Alert], bell: bool) -> str:
    """Build the terminal output for a batch of alerts; empty when there are none."""
    if not alerts:
        return ""
    message = base64.b64encode(summary(alerts).encode("ascii")).decode("ascii")
    if not _VALUE.fullmatch(message):
        raise ValueError("invalid program status message")
    report = f"\x1b]7501;state=done:app={APP_ID}:msg={message}\x1b\\"
    return report + (BELL if bell else "")


class AlertMonitor:
    """Tracks which levels were already announced and emits new alerts."""

    def __init__(
        self, thresholds: Thresholds, bell: bool, stream: TextIO | None = None
    ) -> None:
        self.thresholds = thresholds
        self.bell = bell
        self.stream = stream
        self.state = AlertState()

    def observe(self, key: str, status: ProviderStatus) -> None:
        """Dashboard update callback; never raises."""
        try:
            self.state, alerts = crossings(self.state, key, status, self.thresholds)
            if alerts:
                self.emit(alerts)
        except Exception:  # noqa: BLE001 - alerts must not disturb the dashboard
            return

    def emit(self, alerts: list[Alert]) -> None:
        stream = self.stream if self.stream is not None else sys.stdout
        stream.write(report_sequence(alerts, self.bell))
        stream.flush()
