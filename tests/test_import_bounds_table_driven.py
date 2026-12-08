"""Table-driven tests for project import bounds and path sanitization (#46)."""

import io
import zipfile

import pytest
from flask import Flask

from app.services.importing import (
    ProjectImportError,
    extract_archive,
    sanitize_member_path,
    should_fetch_text,
)


def _make_zip(entries: dict[str, bytes]) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    buf.seek(0)
    return buf


def _make_app(**overrides) -> Flask:
    app = Flask(__name__)
    app.config.update(
        PROJECT_MAX_ARCHIVE_BYTES=1024 * 1024,
        PROJECT_MAX_SIZE_BYTES=1024 * 1024,
        PROJECT_MAX_FILE_COUNT=100,
        PROJECT_MAX_FILE_CHARS=10_000,
        PROJECT_SKIP_DIRS=".git,node_modules,__pycache__",
        PROJECT_SKIP_EXTENSIONS=".png,.jpg,.wasm",
    )
    app.config.update(overrides)
    return app


@pytest.mark.parametrize(
    "raw_path,expected_valid",
    [
        ("src/main.py", True),
        ("./README.md", True),
        ("../etc/passwd", False),
        ("a/../../secret.env", False),
        ("/etc/passwd", False),
    ],
)
def test_sanitize_member_path_table(raw_path, expected_valid):
    if expected_valid:
        cleaned = sanitize_member_path(raw_path)
        assert cleaned
        assert ".." not in cleaned
    else:
        with pytest.raises(ProjectImportError):
            sanitize_member_path(raw_path)


@pytest.mark.parametrize(
    "config_override,entries,match_error",
    [
        (
            {"PROJECT_MAX_ARCHIVE_BYTES": 10},
            {"a.py": b"print('hello world')\n"},
            "exceeds the maximum allowed upload size",
        ),
        (
            {"PROJECT_MAX_FILE_COUNT": 2},
            {"a.py": b"1", "b.py": b"2", "c.py": b"3"},
            "too many files",
        ),
        (
            {"PROJECT_MAX_SIZE_BYTES": 50},
            {"big.py": b"x" * 120},
            "larger than the project size limit",
        ),
        (
            {"PROJECT_MAX_SIZE_BYTES": 50},
            {"a.py": b"x" * 30, "b.py": b"y" * 30},
            "expands beyond the project size limit",
        ),
    ],
)
def test_extract_archive_enforces_configured_bounds(config_override, entries, match_error):
    app = _make_app(**config_override)
    zbuf = _make_zip(entries)
    with app.app_context(), pytest.raises(ProjectImportError, match=match_error):
        extract_archive(zbuf, "repo.zip")


def test_extract_archive_omits_content_when_file_exceeds_max_file_chars():
    app = _make_app(PROJECT_MAX_FILE_CHARS=25)
    zbuf = _make_zip({"src/small.py": b"x = 1", "src/large.py": b"a" * 100})
    with app.app_context():
        rows = extract_archive(zbuf, "repo.zip")
    by_path = {r["path"]: r for r in rows}
    assert by_path["src/small.py"]["content"] == "x = 1"
    assert by_path["src/large.py"]["content"] is None


@pytest.mark.parametrize(
    "size,max_chars,fetched,max_fetches,expected",
    [
        (100, 1000, 0, 5, True),
        (5000, 1000, 0, 5, False),
        (100, 1000, 5, 5, False),
    ],
)
def test_should_fetch_text_bounds_table(size, max_chars, fetched, max_fetches, expected):
    assert should_fetch_text(size, max_chars, fetched, max_fetches) is expected
