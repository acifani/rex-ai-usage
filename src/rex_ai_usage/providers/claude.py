"""Claude usage, read from `claude -p /usage`."""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rex_ai_usage.executables import provider_command
from rex_ai_usage.model import (
    MONTHS,
    Meter,
    Reading,
    Unavailable,
    month_before,
    percentage,
)

CLAUDE_METER = re.compile(
    r"Current (session|day|week|month)(?: \(([a-zA-Z0-9 /+.,_-]{1,32})\))?:"
    r"\s*([0-9]+(?:\.[0-9]+)?)% used\b",
    re.IGNORECASE,
)
CLAUDE_RESET = re.compile(r"\s*[·-]\s*resets?\s+([ -~]{1,100})", re.IGNORECASE)
CLAUDE_RESET_TIME = re.compile(
    r"""
    (?:(?P<month>[A-Za-z]{3,9})\.?\s+(?P<day>\d{1,2})(?:,\s*(?P<year>\d{4}))?,?\s+)?
    (?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<meridiem>am|pm)
    (?:\s*\((?P<zone>[^()]{1,64})\))?
    """,
    re.IGNORECASE | re.VERBOSE,
)
CLAUDE_PERIODS = {
    "session": "Session",
    "day": "Daily",
    "week": "Weekly",
    "month": "Monthly",
}

CLAUDE_DURATIONS = {"session": 5 * 3600, "day": 86400, "week": 7 * 86400}


def claude_window(period: str, qualifier: str | None) -> str:
    name = CLAUDE_PERIODS[period.lower()]
    if qualifier:
        qualifier = re.sub(r"\s+only$", "", qualifier.strip(), flags=re.IGNORECASE)
        if qualifier and qualifier.lower() != "all models":
            name += f" ({qualifier})"
    return name


def parse_claude_reset(text: str, now: float) -> float | None:
    """Parse the text after "resets" in a Claude usage line into a Unix time."""
    match = CLAUDE_RESET_TIME.fullmatch(text.strip())
    if not match:
        return None
    hour = int(match["hour"])
    if not 1 <= hour <= 12:
        return None
    hour = hour % 12 + (12 if match["meridiem"].lower() == "pm" else 0)
    minute = int(match["minute"] or 0)
    if minute > 59:
        return None
    zone: tzinfo | None
    if match["zone"]:
        try:
            zone = ZoneInfo(match["zone"].strip())
        except (ZoneInfoNotFoundError, ValueError):
            return None
    else:
        zone = datetime.fromtimestamp(now).astimezone().tzinfo
    today = datetime.fromtimestamp(now, zone)

    def at(year: int, month: int, day: int) -> float | None:
        try:
            return datetime(year, month, day, hour, minute, tzinfo=zone).timestamp()
        except ValueError:
            return None

    if match["month"] is None:
        for offset in range(2):
            date = today.date() + timedelta(days=offset)
            when = at(date.year, date.month, date.day)
            if when is not None and when > now:
                return when
        return None
    prefix = match["month"][:3].lower()
    if prefix not in MONTHS:
        return None
    month = MONTHS.index(prefix) + 1
    day = int(match["day"])
    if match["year"]:
        return at(int(match["year"]), month, day)
    candidates = [
        when
        for year in (today.year - 1, today.year, today.year + 1)
        if (when := at(year, month, day)) is not None
    ]
    return min(candidates, key=lambda when: abs(when - now), default=None)


def parse_claude(report: object, now: float) -> Reading:
    if not isinstance(report, dict) or report.get("num_turns", 0) != 0:
        raise Unavailable("Expected a Claude /usage report without a model turn.")
    text = report.get("result")
    if not isinstance(text, str):
        raise Unavailable("Claude returned no usage report.")
    summary = text.split("What's contributing", 1)[0].split("What’s contributing", 1)[0]
    lower = text.lower()
    cooling_down = "rate limited until" in lower or any(
        marker in summary.lower()
        for marker in ("temporarily limiting requests", "cooldown")
    )
    cached = (
        cooling_down
        or "showing last-known usage" in lower
        or bool(re.search(r"\bcached\b", summary, re.IGNORECASE))
    )
    meters = []
    for raw_line in summary.splitlines():
        line = raw_line.strip()
        match = CLAUDE_METER.match(line)
        if not match:
            continue
        period, qualifier, used = match.groups()
        reset = CLAUDE_RESET.fullmatch(line[match.end() :])
        resets_at = parse_claude_reset(reset[1], now) if reset else None
        reset_text = reset[1] if reset and resets_at is None else None
        duration = CLAUDE_DURATIONS.get(period.lower())
        if period.lower() == "month" and resets_at is not None:
            duration = resets_at - month_before(resets_at)
        meters.append(
            Meter(
                claude_window(period, qualifier),
                percentage(float(used)),
                resets_at,
                reset_text,
                duration=duration,
            )
        )
    if cooling_down and not meters:
        raise Unavailable(
            "Claude usage is cooling down. Try again later.", "cooling down"
        )
    if report.get("is_error"):
        raise Unavailable(
            "Couldn't read /usage. Check Claude Code and its login.", "sign in"
        )
    if not meters:
        raise Unavailable("Claude returned no usage limits.")
    return Reading(tuple(meters), cached=cached)


def fetch_claude() -> Reading:
    command, env = provider_command("claude")
    result = subprocess.run(
        [
            command,
            "-p",
            "/usage",
            "--no-session-persistence",
            "--safe-mode",
            "--output-format",
            "json",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
        env=env,
    )
    if result.returncode:
        raise Unavailable(
            "Couldn't run /usage. Check Claude Code and its login.", "sign in"
        )
    return parse_claude(json.loads(result.stdout), time.time())
