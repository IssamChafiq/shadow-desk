"""Read a Server-Sent Events stream from the test client."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient


@dataclass
class SseEvent:
    event: str | None
    id: str | None
    data: Any


def read_sse(client: TestClient, url: str, headers: dict[str, str] | None = None) -> list[SseEvent]:
    """Collect every event of a stream until the server closes it (comments are skipped)."""
    events: list[SseEvent] = []
    fields: dict[str, str] = {}
    with client.stream("GET", url, headers=headers or {}) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if not line:
                if "data" in fields:
                    events.append(
                        SseEvent(fields.get("event"), fields.get("id"), json.loads(fields["data"]))
                    )
                fields = {}
                continue
            if line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            fields[name] = value.removeprefix(" ")
    return events
