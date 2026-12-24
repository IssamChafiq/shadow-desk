from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from _support.api import VAULT_ENV
from shadowdesk.settings import get_settings


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Point var/ (data, results, logs) at a temp dir so tests never touch real state.

    The vault gets a period in the past: it stays enforced, away from the test data.
    """
    monkeypatch.setenv("SHADOWDESK_PATHS__VAR_DIR", str(tmp_path / "var"))
    for name, value in VAULT_ENV.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
