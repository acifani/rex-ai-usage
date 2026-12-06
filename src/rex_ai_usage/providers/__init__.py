"""The usage providers and the order they are listed in by default."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from rex_ai_usage.executables import installed
from rex_ai_usage.model import Reading
from rex_ai_usage.providers.claude import fetch_claude
from rex_ai_usage.providers.codex import fetch_codex
from rex_ai_usage.providers.go import fetch_go, go_configured


@dataclass(frozen=True)
class Provider:
    label: str
    short: str
    timeout: int
    fetch: Callable[[], Reading]
    set_up: Callable[[], bool] = lambda: True


PROVIDERS = {
    "claude": Provider(
        "Claude", "Claude", 60, fetch_claude, lambda: installed("claude")
    ),
    "codex": Provider("Codex", "Codex", 25, fetch_codex, lambda: installed("codex")),
    "go": Provider("OpenCode Go", "Go", 20, fetch_go, go_configured),
}


def detect_providers() -> tuple[str, ...]:
    """The providers that are set up, or all of them when none is."""
    found = tuple(key for key, provider in PROVIDERS.items() if provider.set_up())
    return found or tuple(PROVIDERS)
