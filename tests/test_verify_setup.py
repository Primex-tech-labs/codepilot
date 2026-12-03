"""Tests for the offline clean-database startup verification script."""

from __future__ import annotations

import pytest

from scripts.verify_setup import main, verify_clean_setup


def test_verify_clean_setup_succeeds(capsys: pytest.CaptureFixture[str]) -> None:
    """Bootstraps a temporary SQLite DB and confirms GET /health returns 200."""
    assert main() == 0
    captured = capsys.readouterr()
    assert "Clean-database startup verification OK" in captured.out


def test_verify_clean_setup_fails_clearly_on_missing_flask_binary() -> None:
    """Surfaces a clear RuntimeError when database bootstrap cannot run."""
    with pytest.raises(FileNotFoundError):
        verify_clean_setup(flask_bin="/nonexistent/path/to/flask")
