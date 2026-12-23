"""Verify clean-database bootstrap and /health startup offline.

Creates a temporary SQLite database, runs ``flask --app wsgi init-db``,
instantiates the Flask application via ``app.create_app()``, and asserts
that ``GET /health`` returns HTTP 200 with ``{"status": "ok"}``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    """Run clean-database startup verification and return exit code."""
    with tempfile.TemporaryDirectory(prefix="codepilot-verify-") as tmpdir:
        db_path = Path(tmpdir) / "verify_setup.db"
        db_url = f"sqlite:///{db_path}"

        env = os.environ.copy()
        env["DATABASE_URL"] = db_url
        env.setdefault("APP_ENV", "development")
        env.setdefault("LLM_PROVIDER", "mock")

        init_cmd = [sys.executable, "-m", "flask", "--app", "wsgi", "init-db"]
        proc = subprocess.run(
            init_cmd,
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            sys.stderr.write(
                "Clean-DB startup check failed during `flask --app wsgi init-db`:\n"
                f"{proc.stdout}\n{proc.stderr}\n"
            )
            return proc.returncode or 1

        if not db_path.exists():
            sys.stderr.write(f"Expected SQLite database was not created at {db_path}\n")
            return 1

        os.environ["DATABASE_URL"] = db_url
        os.environ.setdefault("APP_ENV", env["APP_ENV"])
        os.environ.setdefault("LLM_PROVIDER", env["LLM_PROVIDER"])
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))

        from app import create_app

        flask_app = create_app()
        with flask_app.test_client() as client:
            resp = client.get("/health")
            if resp.status_code != 200:
                sys.stderr.write(
                    f"Expected GET /health to return 200, got {resp.status_code}: "
                    f"{resp.get_data(as_text=True)}\n"
                )
                return 1
            payload = resp.get_json(silent=True) or {}
            if payload.get("status") != "ok":
                sys.stderr.write(f"Unexpected GET /health JSON payload: {payload!r}\n")
                return 1

    print("Clean-DB startup verification passed: init-db + GET /health -> 200")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
