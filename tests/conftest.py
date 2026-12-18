from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from shadowdesk.settings import get_settings


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point var/ (data, results, logs) at a temp dir so tests never touch real state."""
    monkeypatch.setenv("SHADOWDESK_PATHS__VAR_DIR", str(tmp_path / "var"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
