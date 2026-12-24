"""Hard guardrails: paper only, localhost only."""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from shadowdesk.settings import PROJECT_ROOT, Settings

SRC = PROJECT_ROOT / "src"

#: Top-level module names of broker / exchange order-routing SDKs. None of them
#: may be installed in the environment or imported anywhere under src/.
BROKER_SDKS = (
    "ib_insync",
    "ib_async",
    "ibapi",
    "alpaca",
    "alpaca_trade_api",
    "ccxt",
    "oandapyV20",
    "v20",
    "MetaTrader5",
    "tda",
    "schwab",
    "robin_stocks",
    "tradier",
    "degiro_connector",
    "saxo_openapi",
    "binance",
    "kiteconnect",
)


@pytest.mark.parametrize("module", BROKER_SDKS)
def test_no_broker_sdk_importable(module: str) -> None:
    assert importlib.util.find_spec(module) is None, (
        f"Broker SDK {module!r} is installed. Shadow Desk is paper only."
    )


def _imported_top_levels(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_src_never_imports_a_broker_sdk() -> None:
    sources = sorted(SRC.rglob("*.py"))
    assert sources, "no source files found"
    offenders = {
        str(path.relative_to(PROJECT_ROOT)): sorted(_imported_top_levels(path) & set(BROKER_SDKS))
        for path in sources
    }
    assert {k: v for k, v in offenders.items() if v} == {}


# --- Engine libraries that ship live connectors -----------------

#: The parts of NautilusTrader that simulate. ``adapters`` and ``live`` reach venues.
NAUTILUS_ALLOWED = {"backtest", "common", "core", "model", "risk", "trading"}

#: Backtrader's live connectors sit in these packages; only these names may be used.
BACKTRADER_ALLOWED = {
    "stores": set[str](),
    "brokers": {"BackBroker"},
    "feeds": {"PandasData"},
}


def _used_names(source: str) -> set[str]:
    """Dotted names a module imports, or reads off an imported module (``bt.feeds.X``)."""
    tree = ast.parse(source)
    aliases: dict[str, str] = {}
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    top = alias.name.split(".")[0]
                    aliases[top] = top
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                names.add(full)
                aliases[alias.asname or alias.name] = full
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            parts = [node.attr]
            value = node.value
            while isinstance(value, ast.Attribute):
                parts.append(value.attr)
                value = value.value
            if isinstance(value, ast.Name) and value.id in aliases:
                names.add(".".join([aliases[value.id], *reversed(parts)]))
    return names


def _live_connector_uses(source: str) -> list[str]:
    offenders = []
    for name in _used_names(source):
        top, *rest = name.split(".")
        if top == "nautilus_trader":
            if not rest or rest[0] not in NAUTILUS_ALLOWED:
                offenders.append(name)
        elif top == "backtrader" and rest and rest[0] in BACKTRADER_ALLOWED:
            allowed = BACKTRADER_ALLOWED[rest[0]]
            # The bare package is only a step on the way to a name inside it.
            if (len(rest) == 1 and not allowed) or (len(rest) > 1 and rest[1] not in allowed):
                offenders.append(name)
    return sorted(offenders)


@pytest.mark.parametrize(
    "source",
    [
        "import nautilus_trader",
        "import nautilus_trader.live.node",
        "from nautilus_trader import adapters",
        "from nautilus_trader.adapters.binance import factories",
        "from nautilus_trader.config import LoggingConfig",
        "import backtrader.stores",
        "from backtrader import stores",
        "import backtrader as bt\nbt.stores.IBStore()",
        "from backtrader.brokers.ibbroker import IBBroker",
        "import backtrader as bt\nbt.brokers.IBBroker()",
        "from backtrader.feeds import ibdata",
        "import backtrader\nbacktrader.feeds.YahooFinanceData()",
    ],
)
def test_the_connector_check_catches_live_imports(source: str) -> None:
    assert _live_connector_uses(source)


def test_src_uses_only_the_simulated_side_of_the_engine_libraries() -> None:
    offenders = {
        str(path.relative_to(PROJECT_ROOT)): _live_connector_uses(path.read_text(encoding="utf-8"))
        for path in SRC.rglob("*.py")
    }
    assert {k: v for k, v in offenders.items() if v} == {}


def test_the_engine_adapters_load_no_venue_adapter() -> None:
    code = (
        "import sys\n"
        "import shadowdesk.engines.backtrader_adapter, shadowdesk.engines.nautilus_adapter\n"
        "loaded = [m for m in sys.modules if m.startswith('nautilus_trader.adapters')]\n"
        "sys.exit(', '.join(loaded) or 0)\n"
    )
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_api_binds_to_localhost_by_default() -> None:
    assert Settings().api.host == "127.0.0.1"


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "localhost.example.com"])  # noqa: S104
def test_api_refuses_non_localhost_host(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHADOWDESK_API__HOST", host)
    with pytest.raises(ValidationError):
        Settings()


# --- No telemetry ------------------------------------------------------

OTEL_EXPORTING_PACKAGES = (
    "opentelemetry.sdk",
    "opentelemetry.exporter",
    "opentelemetry.instrumentation",
)


@pytest.mark.parametrize("module", OTEL_EXPORTING_PACKAGES)
def test_no_telemetry_sdk_or_exporter_installed(module: str) -> None:
    # FastAPI depends on opentelemetry-api only; without an SDK nothing can be exported.
    try:
        found = importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        found = False
    assert not found, f"{module} is installed: telemetry could leave the machine"


def test_fastapi_telemetry_is_switched_off() -> None:
    from shadowdesk.api.main import create_app

    app = create_app(web_dist=None)
    config = app._telemetry
    assert not any(config[k] for k in ("tracing", "metrics", "logs", "operation_spans"))
    assert not config["auto_configure"]
    assert not app._native_telemetry.enabled()


def test_job_code_opens_no_network_server() -> None:
    """The worker talks to SQLite only; it never listens on a port."""
    forbidden = {"socket", "socketserver", "http", "uvicorn", "asyncio"}
    for path in (SRC / "shadowdesk" / "jobs").rglob("*.py"):
        assert not (_imported_top_levels(path) & forbidden), path
