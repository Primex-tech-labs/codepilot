"""Repeatable clean-database startup verification script for CodePilot.

Creates an isolated temporary SQLite database, runs ``flask --app wsgi init-db``,
boots the Flask WSGI app, verifies ``GET /health`` returns HTTP 200, and exits
non-zero on any failure.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def verify_clean_startup(repo_root: Path | None = None) -> dict[str, object]:
    """Run clean-DB initialization and verify ``/health`` via Flask test client."""
    root = repo_root or Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix="codepilot-verify-") as tmpdir:
        db_path = Path(tmpdir) / "verify.db"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{db_path}"
        env["APP_ENV"] = "development"
        env.setdefault("SECRET_KEY", "ci-verify-secret-key")
        env.setdefault("JWT_SECRET_KEY", "ci-verify-jwt-secret-key")

        init_proc = subprocess.run(
            [sys.executable, "-m", "flask", "--app", "wsgi", "init-db"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if init_proc.returncode != 0:
            raise RuntimeError(
                f"flask --app wsgi init-db failed (rc={init_proc.returncode}):\n"
                f"{init_proc.stdout}\n{init_proc.stderr}"
            )
        if not db_path.exists():
            raise RuntimeError(f"Expected SQLite database file was not created: {db_path}")

        probe_code = (
            "import json, sys; "
            "from wsgi import app; "
            "resp = app.test_client().get('/health'); "
            "print(json.dumps({'status': resp.status_code, 'body': resp.get_json(silent=True)})); "
            "sys.exit(0 if resp.status_code == 200 else 1)"
        )
        health_proc = subprocess.run(
            [sys.executable, "-c", probe_code],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if health_proc.returncode != 0:
            raise RuntimeError(
                f"/health check failed (rc={health_proc.returncode}):\n"
                f"{health_proc.stdout}\n{health_proc.stderr}"
            )
        return {
            "ok": True,
            "db_created": True,
            "health_output": health_proc.stdout.strip(),
        }


def main() -> int:
    result = verify_clean_startup()
    print(f"Clean-database startup verification PASSED: {result['health_output']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
