"""Fail when the committed OpenAPI schema or generated TS client is stale.

The web client is generated from the API's OpenAPI schema. This
regenerates both into a temporary directory and compares them byte for byte with
the committed copies, so a backend change without `just gen-client` fails `just check`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
COMMITTED_SPEC = WEB / "openapi.json"
COMMITTED_CLIENT = WEB / "src" / "api" / "generated"


def _files(directory: Path) -> dict[str, bytes]:
    return {
        p.relative_to(directory).as_posix(): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def main() -> int:
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        print("pnpm not found on PATH")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        fresh_spec = tmp_dir / "openapi.json"
        fresh_client = tmp_dir / "generated"
        subprocess.run(  # noqa: S603 - fixed argv
            [sys.executable, "-m", "shadowdesk.cli", "openapi", "--out", str(fresh_spec)],
            check=True,
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
        )
        env = {
            **os.environ,
            "SHADOWDESK_OPENAPI": str(fresh_spec),
            "SHADOWDESK_CLIENT_DIR": str(fresh_client),
        }
        subprocess.run(  # noqa: S603 - fixed argv
            [pnpm, "exec", "orval", "--config", "orval.config.ts"],
            check=True,
            cwd=WEB,
            env=env,
            stdout=subprocess.DEVNULL,
        )
        problems: list[str] = []
        if not COMMITTED_SPEC.is_file() or COMMITTED_SPEC.read_bytes() != fresh_spec.read_bytes():
            problems.append("web/openapi.json")
        committed = _files(COMMITTED_CLIENT) if COMMITTED_CLIENT.is_dir() else {}
        fresh = _files(fresh_client)
        for name in sorted(committed.keys() | fresh.keys()):
            if committed.get(name) != fresh.get(name):
                problems.append(f"web/src/api/generated/{name}")
    if problems:
        print("Generated API artefacts are stale; run `just gen-client`:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("OpenAPI schema and generated client are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
