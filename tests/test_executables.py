"""Tests for locating provider commands."""

from __future__ import annotations

from pathlib import Path

import pytest

from rex_ai_usage import executables
from rex_ai_usage.executables import search_path

HOME = Path("/home/u")


def test_search_path_order_dedup_and_well_known() -> None:
    result = search_path({"PATH": "/a::/b:/a:/c"}, HOME)
    assert result.split(":") == [
        "/a",
        "/b",
        "/c",
        "/home/u/.local/bin",
        "/home/u/.npm-global/bin",
        "/home/u/.bun/bin",
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]


def test_search_path_without_path() -> None:
    result = search_path({}, HOME)
    assert result.split(":")[0] == "/home/u/.local/bin"


def test_search_path_keeps_existing_position_of_well_known_dir() -> None:
    result = search_path({"PATH": "/usr/local/bin:/a"}, HOME).split(":")
    assert result[:2] == ["/usr/local/bin", "/a"]
    assert result.count("/usr/local/bin") == 1


def test_provider_command_returns_absolute_path_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[object] = []

    def which(name: str, path: str) -> str:
        seen.append((name, path))
        return "/z/claude"

    monkeypatch.setattr(executables.shutil, "which", which)
    monkeypatch.setenv("PATH", "/q:/r")
    command, env = executables.provider_command("claude")
    assert command == "/z/claude"
    assert env["PATH"] == "/q:/r"
    assert seen == [("claude", "/q:/r")]


def test_installed_searches_the_session_path(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str]] = []

    def which(name: str, path: str) -> str | None:
        seen.append((name, path))
        return None

    monkeypatch.setattr(executables.shutil, "which", which)
    monkeypatch.setenv("PATH", "/q")
    assert not executables.installed("codex")
    assert seen == [("codex", executables.session_path())]
