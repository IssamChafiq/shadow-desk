from __future__ import annotations

import json
import platform
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from shadowdesk import __version__
from shadowdesk.api.main import create_app
from shadowdesk.cli import app as cli_app
from shadowdesk.settings import get_settings


@pytest.fixture
def app() -> FastAPI:
    return create_app(web_dist=None, worker="embedded")


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def test_health(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["paper_only"] is True
    assert body["app_version"] == __version__
    assert body["python_version"] == platform.python_version()
    assert body["latest_session"] is None
    assert "git_commit" in body


def test_request_id_is_echoed_or_generated(client: TestClient) -> None:
    echoed = client.get("/api/v1/health", headers={"X-Request-ID": "abc123"})
    assert echoed.headers["X-Request-ID"] == "abc123"
    generated = client.get("/api/v1/health")
    assert len(generated.headers["X-Request-ID"]) == 32


def test_unknown_route_returns_problem_details(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "detail": "Not Found",
        "instance": "/api/v1/does-not-exist",
    }


def test_validation_error_returns_field_level_problem(app: FastAPI) -> None:
    @app.get("/api/v1/_test/echo")
    def echo(n: int) -> int:
        return n

    response = TestClient(app).get("/api/v1/_test/echo", params={"n": "not-a-number"})
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["title"] == "Validation failed"
    assert body["errors"][0]["loc"] == ["query", "n"]


def test_unhandled_error_returns_500_problem_and_is_logged(app: FastAPI) -> None:
    @app.get("/api/v1/_test/boom")
    def boom() -> None:
        raise RuntimeError("kaboom")

    response = TestClient(app, raise_server_exceptions=False).get("/api/v1/_test/boom")
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/problem+json")
    assert "kaboom" not in response.text  # internals never leak to the client

    log_file = get_settings().paths.logs_dir / "shadowdesk.jsonl"
    lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines()]
    errors = [line for line in lines if line["event"] == "unhandled_exception"]
    assert errors and errors[-1]["level"] == "error" and "request_id" in errors[-1]


def test_spa_fallback_serves_index_but_not_for_api(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>shell</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    client = TestClient(create_app(web_dist=dist, worker="embedded"))

    assert "shell" in client.get("/lab").text
    assert "shell" in client.get("/runs/42").text
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/favicon.svg").text == "<svg/>"
    assert client.get("/api/v1/nope").status_code == 404
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert "shell" in client.get("/../../pyproject.toml").text  # no traversal


def test_cli_openapi_writes_schema(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    result = CliRunner().invoke(cli_app, ["openapi", "--out", str(out)])
    assert result.exit_code == 0, result.output
    schema = json.loads(out.read_text(encoding="utf-8"))
    assert "/api/v1/health" in schema["paths"]
    assert schema["paths"]["/api/v1/health"]["get"]["operationId"] == "getHealth"
    assert b"\r\n" not in out.read_bytes()
