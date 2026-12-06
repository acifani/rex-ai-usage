"""Finding the provider command-line tools when PATH is short."""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from functools import cache
from pathlib import Path

from rex_ai_usage.model import Unavailable

WELL_KNOWN_DIRS = (
    "~/.local/bin",
    "~/.npm-global/bin",
    "~/.bun/bin",
    "/opt/homebrew/bin",
    "/usr/local/bin",
)


def search_path(environ: Mapping[str, str], home: Path) -> str:
    """Join the process PATH and common install dirs, without duplicates."""
    well_known = [
        str(home / entry[2:]) if entry.startswith("~/") else entry
        for entry in WELL_KNOWN_DIRS
    ]
    entries = environ.get("PATH", "").split(os.pathsep) + well_known
    return os.pathsep.join(dict.fromkeys(entry for entry in entries if entry))


@cache
def session_path() -> str:
    """The PATH for provider processes, computed once per dashboard session."""
    return search_path(os.environ, Path.home())


def installed(name: str) -> bool:
    """Whether a provider CLI is on the PATH that provider processes get."""
    return shutil.which(name, path=session_path()) is not None


def provider_command(name: str) -> tuple[str, dict[str, str]]:
    """Return the absolute path of a CLI and the environment to run it in."""
    path = os.environ.get("PATH", "")
    found = shutil.which(name, path=path)
    if found is None:
        raise Unavailable(
            f"Couldn't find the {name} command. Searched: {path}. "
            "Install it, or add its directory to PATH in your shell profile.",
            "not installed",
        )
    return found, {**os.environ, "PATH": path}
