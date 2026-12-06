from __future__ import annotations

import time
from collections.abc import Iterator

import pytest

from rex_ai_usage import executables


@pytest.fixture(autouse=True)
def fresh_session_path() -> Iterator[None]:
    executables.session_path.cache_clear()
    yield
    executables.session_path.cache_clear()


@pytest.fixture
def utc_timezone(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()
