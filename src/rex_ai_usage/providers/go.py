"""OpenCode Go usage, read from the Go usage API."""

from __future__ import annotations

import json
import os
import re
import stat
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from rex_ai_usage.model import (
    Meter,
    Reading,
    Unavailable,
    epoch_seconds,
    month_before,
    percentage,
)

GO_KEY = "OPENCODE_GO_API_KEY"
GO_URL = "https://opencode.ai/inference/go/v1/usage"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def go_key_path() -> Path:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "rex-ai-usage" / "opencode-go-key"


def go_configured() -> bool:
    """Whether a Go key is set or a key file exists, valid or not."""
    return bool(os.environ.get(GO_KEY, "").strip()) or os.path.lexists(go_key_path())


def go_key() -> str:
    key = os.environ.get(GO_KEY, "").strip()
    if not key:
        path = go_key_path()
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise Unavailable(
                        "Use a private Go key file owned by you (chmod 600).",
                        "key file",
                    )
                key = file.read(4097).decode("ascii").strip()
        except FileNotFoundError:
            raise Unavailable(
                f"No Go key. Set {GO_KEY} or save the key in {path}.", "no key"
            ) from None
        except (OSError, UnicodeError):
            raise Unavailable(
                "Couldn't read the Go key file. Check its type and permissions.",
                "key file",
            ) from None
    if not re.fullmatch(r"[!-~]{1,4096}", key):
        raise Unavailable("The Go key must be a single nonempty token.", "bad key")
    return key


GO_WINDOWS = (
    ("rolling", "5-hour", 5 * 3600),
    ("weekly", "Weekly", 7 * 86400),
    ("monthly", "Monthly", None),
)
MILLISECOND_EPOCH = 1e12


def go_reset(value: object) -> float | None:
    if isinstance(value, str):
        try:
            # Before Python 3.11, fromisoformat rejects a "Z" suffix.
            moment = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", value.strip()))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.timestamp()
    seconds = epoch_seconds(value)
    if seconds is not None and seconds > MILLISECOND_EPOCH:
        seconds /= 1000
    return seconds


def parse_go(payload: object) -> Reading:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    meters = []
    if isinstance(usage, dict):
        for key, name, duration in GO_WINDOWS:
            window = usage.get(key)
            if not isinstance(window, dict):
                continue
            resets_at = go_reset(window.get("resetsAt"))
            if key == "monthly" and resets_at is not None:
                duration = resets_at - month_before(resets_at)
            meters.append(
                Meter(
                    name,
                    percentage(window["percent"]),
                    resets_at,
                    limited=window.get("status") == "rate-limited",
                    duration=duration,
                )
            )
    if not meters:
        raise Unavailable("Go returned no usage limits.")
    return Reading(tuple(meters))


def fetch_go() -> Reading:
    request = urllib.request.Request(
        GO_URL,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {go_key()}",
            "User-Agent": "rex-ai-usage/0.1.0",
        },
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=15
        ) as response:
            payload = json.loads(response.read(65536))
    except urllib.error.HTTPError as error:
        message, short = {
            401: ("Go rejected the key. Check the Go key.", "key rejected"),
            403: (
                "Go denied access. Check the key and Go subscription.",
                "key rejected",
            ),
            429: ("Go is rate limited. Try again later.", "rate limited"),
        }.get(error.code, (f"Go request failed (HTTP {error.code}).", "error"))
        if 300 <= error.code < 400:
            message = "Go redirected the usage request."
        raise Unavailable(message, short) from None
    except OSError:
        raise Unavailable(
            "Couldn't reach Go. Check the network and try again.", "offline"
        ) from None
    return parse_go(payload)
