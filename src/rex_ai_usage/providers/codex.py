"""Codex usage, read from the Codex app server."""

from __future__ import annotations

import json
import subprocess
from contextlib import suppress

from rex_ai_usage.executables import provider_command
from rex_ai_usage.model import Meter, Reading, Unavailable, epoch_seconds, percentage


def codex_window(minutes: object, fallback: str) -> str:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        return fallback
    if name := {1440: "Daily", 10080: "Weekly"}.get(minutes):
        return name
    for unit, length in (("day", 1440), ("hour", 60)):
        if minutes % length == 0:
            return f"{minutes // length}-{unit}"
    return f"{minutes}-min"


def codex_duration(minutes: object) -> float | None:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        return None
    return minutes * 60


def parse_codex(result: object) -> Reading:
    if not isinstance(result, dict):
        raise Unavailable("Codex returned no usage limits.")
    buckets = result.get("rateLimitsByLimitId")
    bucket = buckets.get("codex") if isinstance(buckets, dict) else None
    snapshot = bucket or result.get("rateLimits")
    if not isinstance(snapshot, dict):
        raise Unavailable("Codex returned no usage limits.")
    meters = []
    for role in ("primary", "secondary"):
        window = snapshot.get(role)
        if not isinstance(window, dict):
            continue
        meters.append(
            Meter(
                codex_window(window.get("windowDurationMins"), role.capitalize()),
                percentage(window["usedPercent"]),
                epoch_seconds(window.get("resetsAt")),
                duration=codex_duration(window.get("windowDurationMins")),
            )
        )
    if not meters:
        raise Unavailable("Codex returned no usage limits.")
    return Reading(tuple(meters))


def fetch_codex() -> Reading:
    command, env = provider_command("codex")
    with subprocess.Popen(
        [command, "app-server", "--listen", "stdio://"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
    ) as proc:
        stdin, stdout = proc.stdin, proc.stdout
        if stdin is None or stdout is None:
            raise Unavailable("Couldn't talk to the Codex app server.")

        def send(method: str, **fields: object) -> None:
            stdin.write(json.dumps({"method": method, **fields}) + "\n")
            stdin.flush()

        def receive(request_id: int) -> object:
            for line in stdout:
                message = json.loads(line)
                if not isinstance(message, dict) or message.get("id") != request_id:
                    continue
                if "error" in message:
                    raise Unavailable(
                        "Codex refused the request. Check the Codex login.",
                        "sign in",
                    )
                return message["result"]
            raise Unavailable("Codex app server stopped before sending usage.")

        try:
            send(
                "initialize",
                id=1,
                params={
                    "clientInfo": {"name": "rex-ai-usage", "version": "0.1.0"},
                },
            )
            receive(1)
            send("initialized")
            send("account/rateLimits/read", id=2, params={})
            result = receive(2)
        finally:
            with suppress(OSError):
                stdin.close()
            try:
                proc.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                proc.kill()
    return parse_codex(result)
