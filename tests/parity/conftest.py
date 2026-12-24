"""Options and shared state of the parity suite.

The option is only known when pytest loads this file at start-up, which is why
``tests/parity`` is listed in ``testpaths``.
"""

from __future__ import annotations

import pytest

from _support.parity import Case, Measured


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--write-parity-status",
        action="store_true",
        help="record the measured parity in engines/parity_status.json",
    )


@pytest.fixture(scope="session")
def measured() -> dict[Case, Measured]:
    """What every case that ran has shown so far."""
    return {}
