from __future__ import annotations

from collections.abc import Iterator

import pytest

from shadowdesk.db.engine import Database
from shadowdesk.db.migrate import upgrade
from shadowdesk.settings import get_settings


@pytest.fixture
def db() -> Iterator[Database]:
    database = Database(get_settings().paths.db_path)
    upgrade(database)
    yield database
    database.dispose()
