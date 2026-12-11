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
    r"Current\s+(session|day|week|month)"
    r"(?:\s+\((.{1,64})\))?\s*:"
    r"\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*used\b",
    re.IGNORECASE,
)
CLAUDE_RESET = re.compile(
    r"(?:^|[\s·•–—-])resets?\s+(.+?)(?=\s+-\s+|\s*[·•–—]\s*|$)",
    re.IGNORECASE,
)
CLAUDE_RESET_TIME = re.compile(
    r"""
    (?:(?P<weekday>mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?
    (?:
        (?P<month>[A-Za-z]{3,9})\.?\s+(?P<day>\d{1,2})
        (?:st|nd|rd|th)?(?:,\s*(?P<year>\d{4}))?,?\s+
    )?
    (?:at\s+)?
    (?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<meridiem>am|pm)?
    (?:\s*\((?P<zone>[^()]{1,64})\))?
    """,
    re.IGNORECASE | re.VERBOSE,
)
CLAUDE_RELATIVE_RESET = re.compile(
    r"in\s+(?P<body>\d+(?:\.\d+)?\s*[a-z]+(?:\s*\d+(?:\.\d+)?\s*[a-z]+)*)",
    re.IGNORECASE,
)
CLAUDE_DURATION = re.compile(
    r"(?P<count>\d+(?:\.\d+)?)\s*(?P<unit>[a-z]+)", re.IGNORECASE
)
CLAUDE_UNITS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
    "w": 7 * 86400,
    "week": 7 * 86400,
    "weeks": 7 * 86400,
}
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Above the dashboard's 60 s provider deadline, so the dashboard kills the whole
# worker process group. This bound only protects direct provider calls.
CLAUDE_TIMEOUT = 70
CLAUDE_PERIODS = {
    "session": "Session",
    "day": "Daily",
    "week": "Weekly",
    "month": "Monthly",
}
CLAUDE_WEEKDAYS = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
}

CLAUDE_DURATIONS = {"session": 5 * 3600, "day": 86400, "week": 7 * 86400}


def claude_window(period: str, qualifier: str | None) -> str:
    name = CLAUDE_PERIODS[period.lower()]
    if qualifier:
        qualifier = re.sub(r"\s+", " ", qualifier).strip()
        qualifier = re.sub(r"\s+only$", "", qualifier, flags=re.IGNORECASE)
        if qualifier and qualifier.lower() != "all models":
            name += f" ({qualifier})"
    return name


def parse_claude_reset(text: str, now: float) -> float | None:
    """Parse the text after "resets" in a Claude usage line into a Unix time."""
    cleaned = re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()
    relative = CLAUDE_RELATIVE_RESET.fullmatch(cleaned)
    if relative:
        seconds = 0.0
        for part in CLAUDE_DURATION.finditer(relative["body"]):
            unit = CLAUDE_UNITS.get(part["unit"].lower())
            if unit is None:
                return None
            seconds += float(part["count"]) * unit
        return now + seconds if seconds > 0 else None
    cleaned = re.sub(r"^(?:at|on)\s+", "", cleaned, flags=re.IGNORECASE)
    match = CLAUDE_RESET_TIME.fullmatch(cleaned)
    if not match or not any((match["month"], match["minute"], match["meridiem"])):
        return None
    hour = int(match["hour"])
    minute = int(match["minute"] or 0)
    if minute > 59:
        return None
    if match["meridiem"]:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if match["meridiem"].lower() == "pm" else 0)
    elif not 0 <= hour <= 23:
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

    if match["weekday"] and match["month"] is None:
        weekday = CLAUDE_WEEKDAYS[match["weekday"][:3].lower()]
        date = today.date() + timedelta(days=(weekday - today.weekday()) % 7)
        when = at(date.year, date.month, date.day)
        if when is None or when <= now:
            date += timedelta(days=7)
            when = at(date.year, date.month, date.day)
        return when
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
    text = ANSI_ESCAPE.sub("", text).replace("\xa0", " ")
    summary = re.split(
        r"What['’]s contributing", text, maxsplit=1, flags=re.IGNORECASE
    )[0]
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
        resets_at = None
        reset_text = None
        for reset in CLAUDE_RESET.finditer(line[match.end() :]):
            candidate = reset[1].strip()
            if not candidate:
                continue
            candidate_at = parse_claude_reset(candidate, now)
            if candidate_at is not None:
                resets_at = candidate_at
                reset_text = None
                break
            if reset_text is None:
                reset_text = candidate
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
    try:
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
            capture_output=True,
            timeout=CLAUDE_TIMEOUT,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise Unavailable(
            "Claude took too long to report usage.", "timed out"
        ) from None
    if result.returncode:
        stderr = getattr(result, "stderr", b"") or b""
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")
        unsupported = (
            "unknown option",
            "unknown argument",
            "unrecognized option",
            "unrecognized argument",
            "unrecognized flag",
            "invalid option",
        )
        if any(marker in stderr.lower() for marker in unsupported):
            raise Unavailable("Update Claude Code to read /usage.", "update Claude")
        raise Unavailable(
            "Couldn't run /usage. Check Claude Code and its login.", "sign in"
        )
    try:
        report = json.loads(result.stdout)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise Unavailable(
            "Claude returned an unreadable usage report.", "bad report"
        ) from None
    return parse_claude(report, time.time())
