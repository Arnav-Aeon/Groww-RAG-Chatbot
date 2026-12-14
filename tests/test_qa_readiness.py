"""Phase 7 — keep the QA artefacts and the demo gate from rotting.

These are deliberately shallow: they check that the checked-in report, runbook,
gitignore and offline golden gate still describe the system. The deep checks
live in the stage tests; the live gate is `scripts/eval_golden.py --live`.
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
from pathlib import Path

from src.config import PROJECT_ROOT
from src.retriever import retrieve

DATA = PROJECT_ROOT / "Data"


def test_qa_report_covers_every_acceptance_criterion():
    report = (DATA / "qa_report.md").read_text(encoding="utf-8")
    for number in range(1, 12):
        assert f"**AC-{number}**" in report, f"AC-{number} missing from qa_report"
    assert "AC-4" in report
    assert "PARTIAL" in report
    assert "statement-download" in report.lower()


def test_demo_script_has_the_eight_steps_and_recovery():
    script = (DATA / "demo_script.md").read_text(encoding="utf-8")
    for step in range(1, 9):
        assert f"| {step} |" in script, f"step {step} missing"
    for expected in (
        "eval_golden.py",
        "qa_failure_drills.py",
        "build_index.py --verify",
        "375",
        "Regenerate",
    ):
        assert expected in script


def test_gitignore_excludes_secrets_logs_and_index():
    ignored = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for line in (".env", "logs/", "chroma/", ".venv/"):
        assert line in ignored.splitlines()


def test_retrieval_logs_do_not_contain_the_query_text():
    query = "What is the expense ratio of HDFC Flexi Cap?"
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger("mf_faq.retrieval")
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    try:
        retrieve(query)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    text = stream.getvalue()
    assert "status=ok" in text
    assert "hdfc_flexi_cap" in text or "hdfc-equity-fund" in text
    assert query not in text
    assert "what is" not in text.lower()


def test_offline_golden_gate_is_green():
    result = subprocess.run(
        [sys.executable, "scripts/eval_golden.py"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "fact accuracy" in result.stdout
    assert "100.0%" in result.stdout
    assert "queries" in result.stdout and "35" in result.stdout
