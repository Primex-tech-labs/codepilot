"""Offline verification that a clean checkout can initialize SQLite and serve /health."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def verify_clean_setup(flask_bin: str | None = None) -> None:
    """Bootstrap a temporary SQLite database and assert GET /health returns 200."""
    flask_executable = flask_bin or str(Path(sys.executable).with_name("flask"))
    if not Path(flask_executable).exists():
        flask_executable = "flask"

    with tempfile.TemporaryDirectory(prefix="codepilot-verify-") as tmpdir:
        db_path = Path(tmpdir) / "clean_setup.db"
        db_uri = f"sqlite:///{db_path.as_posix()}"

        env = os.environ.copy()
        env["APP_ENV"] = "development"
        env["DATABASE_URL"] = db_uri
        env["SECRET_KEY"] = "verify-setup-ephemeral-key"

        result = subprocess.run(
            [flask_executable, "--app", "wsgi", "init-db"],
            cwd=ROOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Database bootstrap failed (exit {result.returncode}): "
                f"{result.stderr.strip() or result.stdout.strip()}"
            )

        if not db_path.exists():
            raise RuntimeError(f"Expected SQLite database was not created at {db_path}")

        previous_env = {
            key: os.environ.get(key) for key in ("APP_ENV", "DATABASE_URL", "SECRET_KEY")
        }
        try:
            os.environ["APP_ENV"] = "development"
            os.environ["DATABASE_URL"] = db_uri
            os.environ["SECRET_KEY"] = "verify-setup-ephemeral-key"

            from app import create_app

            application = create_app("development")
            client = application.test_client()
            response = client.get("/health")
            if response.status_code != 200:
                raise RuntimeError(f"GET /health returned unexpected status {response.status_code}")
            payload = response.get_json(silent=True) or {}
            if payload.get("status") != "ok":
                raise RuntimeError(f"GET /health returned unexpected payload: {payload}")
        finally:
            for key, old_val in previous_env.items():
                if old_val is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old_val


def main() -> int:
    try:
        verify_clean_setup()
    except Exception as exc:
        print(f"Clean-database startup verification FAILED: {exc}", file=sys.stderr)
        return 1
    print("Clean-database startup verification OK (init-db + GET /health -> 200).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
