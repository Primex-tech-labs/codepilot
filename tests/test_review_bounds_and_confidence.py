"""Regression tests for AI review bounds, severity thresholds, and confidence labels (#47)."""

import json

import pytest

from app.services.reviews import build_pr_context, parse_review_response


def test_build_pr_context_enforces_max_files_and_appends_truncation_note():
    files = [
        {
            "filename": f"app/module_{i}.py",
            "status": "modified",
            "additions": 5,
            "deletions": 1,
            "patch": f"@@ -1,2 +1,5 @@\n+def fn_{i}():\n+    return {i}\n",
        }
        for i in range(6)
    ]
    ctx = build_pr_context(
        {"title": "Refactor"},
        files,
        {"max_files": 2, "max_context_chars": 8000},
    )
    assert ctx["selected_count"] == 2
    assert ctx["total_count"] == 6
    assert "only 2 of 6 changed files are shown" in ctx["files_text"]


def test_build_pr_context_respects_max_context_chars_while_keeping_note():
    files = [
        {
            "filename": f"src/file_{i}.py",
            "status": "modified",
            "additions": 200,
            "deletions": 0,
            "patch": "+x = '" + ("a" * 3000) + "'\n",
        }
        for i in range(4)
    ]
    budget = 2200
    ctx = build_pr_context(
        {"title": "Large PR"},
        files,
        {"max_files": 2, "max_context_chars": budget},
    )
    assert ctx["selected_count"] == 2
    assert "only 2 of 4 changed files are shown" in ctx["files_text"]
    assert len(ctx["files_text"]) <= budget + 32


@pytest.mark.parametrize(
    "threshold,expected_severities",
    [
        ("critical", ["critical"]),
        ("high", ["critical", "high"]),
        ("medium", ["critical", "high", "medium"]),
        ("low", ["critical", "high", "medium", "low"]),
        (None, ["critical", "high", "medium", "low"]),
    ],
)
def test_parse_review_response_filters_by_severity_threshold(threshold, expected_severities):
    payload = {
        "summary": {"overview": "Review complete.", "strengths": [], "risks": []},
        "findings": [
            {
                "file": "app/a.py",
                "line": idx + 1,
                "severity": sev,
                "category": "security",
                "confidence": "confirmed",
                "explanation": f"[CONFIRMED] Finding of severity {sev}",
                "recommendation": "Fix it.",
            }
            for idx, sev in enumerate(["critical", "high", "medium", "low"])
        ],
    }
    parsed = parse_review_response(json.dumps(payload), kind="security", threshold=threshold)
    assert [f["severity"] for f in parsed["findings"]] == expected_severities


def test_parse_review_response_normalizes_confidence_labels_and_fallbacks():
    payload = {
        "summary": {"overview": "Checked diff.", "strengths": [], "risks": []},
        "findings": [
            {
                "file": "/app/auth.py",
                "line": "42",
                "severity": "high",
                "category": "security",
                "confidence": "confirmed",
                "explanation": "[CONFIRMED] Missing auth check on route.",
                "recommendation": "Add @login_required.",
            },
            {
                "file": "app/utils.py",
                "line": None,
                "severity": "unknown-level",
                "category": "nonexistent-category",
                "confidence": "invalid-confidence",
                "explanation": "[SUGGESTION] Consider extracting helper.",
                "recommendation": "",
            },
            {
                "file": "app/empty.py",
                "severity": "high",
                "explanation": "   ",
            },
        ],
    }
    parsed = parse_review_response(json.dumps(payload), kind="security")
    assert len(parsed["findings"]) == 2

    confirmed = parsed["findings"][0]
    assert confirmed["file"] == "app/auth.py"
    assert confirmed["line"] == 42
    assert confirmed["confidence"] == "confirmed"
    assert confirmed["explanation"].startswith("[CONFIRMED]")

    suggestion = parsed["findings"][1]
    assert suggestion["severity"] == "medium"
    assert suggestion["category"] == "other"
    assert suggestion["confidence"] == "suggestion"
    assert suggestion["recommendation"] is None
    assert suggestion["explanation"].startswith("[SUGGESTION]")
