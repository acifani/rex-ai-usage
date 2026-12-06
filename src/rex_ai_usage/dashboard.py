"""Fetching usage in worker processes and tracking what each provider returned."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO

import rex_ai_usage
from rex_ai_usage.config import Config
from rex_ai_usage.executables import session_path
from rex_ai_usage.model import Meter, Reading, Unavailable
from rex_ai_usage.providers import PROVIDERS, detect_providers
from rex_ai_usage.providers.go import GO_KEY

# Workers run as `python -m rex_ai_usage`, so they need the directory that
# contains the package even when the parent found it some other way.
PACKAGE_ROOT = str(Path(rex_ai_usage.__file__).resolve().parent.parent)


def provider_worker(key: str) -> None:
    def stop(signum: int, frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    try:
        result = asdict(PROVIDERS[key].fetch())
    except Unavailable as error:
        result = {"error": str(error), "error_short": error.short}
    except FileNotFoundError as error:
        name = Path(str(error.filename or key)).name
        result = {
            "error": f"Couldn't find the {name} command.",
            "error_short": "not installed",
        }
    except (ValueError, KeyError, TypeError, AttributeError, OSError, OverflowError):
        result = {
            "error": "Couldn't read usage. Check the provider setup and try again."
        }
    print(json.dumps(result, allow_nan=False))


@dataclass
class Fetch:
    proc: subprocess.Popen
    output: BinaryIO
    deadline: float

    @classmethod
    def start(cls, key: str, now: float) -> Fetch:
        env = os.environ.copy()
        env["PATH"] = session_path()
        if key != "go":
            env.pop(GO_KEY, None)
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, [PACKAGE_ROOT, env.get("PYTHONPATH")])
        )
        output = tempfile.TemporaryFile()  # noqa: SIM115
        try:
            proc = subprocess.Popen(
                [sys.executable or "python3", "-m", "rex_ai_usage", "--provider", key],
                cwd=Path.home(),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            output.close()
            raise
        return cls(proc, output, now + PROVIDERS[key].timeout)

    def close(self) -> None:
        if self.proc.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(self.proc.pid, signal.SIGTERM)
            try:
                self.proc.wait(timeout=0.35)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(self.proc.pid, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=0.15)
        self.output.close()


@dataclass
class ProviderStatus:
    reading: Reading | None = None
    updated_at: float | None = None
    error: str | None = None
    error_short: str = "error"

    def apply(self, reply: dict) -> None:
        error = reply.get("error")
        if error is not None:
            self.error = str(error)
            self.error_short = str(reply.get("error_short") or "error")
            return
        meters = reply.get("meters")
        if not isinstance(meters, list) or not all(isinstance(m, dict) for m in meters):
            raise ValueError("invalid meters in reply")
        cached = bool(reply.get("cached", False))
        if cached and self.reading and not self.reading.cached:
            self.error = "The provider returned only cached usage."
            self.error_short = "error"
            return
        self.reading = Reading(tuple(Meter(**meter) for meter in meters), cached)
        self.error = None
        if not cached:
            self.updated_at = time.time()


class Dashboard:
    def __init__(
        self,
        config: Config,
        on_update: Callable[[str, ProviderStatus], None] | None = None,
    ) -> None:
        self.config = config
        self.on_update = on_update
        providers = config.providers or detect_providers()
        self.states = {key: ProviderStatus() for key in providers}
        self.fetches: dict[str, Fetch] = {}
        self.next_refresh = 0.0
        self.exit_signal = 0

    def stop(self, signum: int, frame: object) -> None:
        self.exit_signal = signum

    def refresh(self) -> None:
        self.next_refresh = 0.0

    def tick(self) -> None:
        now = time.monotonic()
        for key, fetch in list(self.fetches.items()):
            status = fetch.proc.poll()
            if status is None and now < fetch.deadline:
                continue
            try:
                if status is None:
                    reply = {
                        "error": "Usage request timed out.",
                        "error_short": "timed out",
                    }
                elif status != 0:
                    reply = {
                        "error": "Usage request failed.",
                        "error_short": "failed",
                    }
                else:
                    fetch.output.seek(0)
                    reply = json.load(fetch.output)
                self.states[key].apply(reply)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                state = self.states[key]
                state.error = "Couldn't read usage result."
                state.error_short = "failed"
            else:
                self.notify(key)
            finally:
                fetch.close()
                del self.fetches[key]

        if not self.fetches and now >= self.next_refresh and not self.exit_signal:
            self.next_refresh = now + self.config.refresh_seconds
            for key, state in self.states.items():
                try:
                    self.fetches[key] = Fetch.start(key, now)
                except OSError:
                    state.error = "Couldn't start the usage request."
                    state.error_short = "failed"

    def notify(self, key: str) -> None:
        if self.on_update is None:
            return
        # A misbehaving observer must not stop usage from refreshing.
        with suppress(Exception):
            self.on_update(key, self.states[key])

    def close(self) -> None:
        for fetch in self.fetches.values():
            fetch.close()
