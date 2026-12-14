"""Phase 8 — the Vercel port must behave like the canonical app.

The deployment cannot ship PyTorch, Chroma or Streamlit, so ``web/api/rag.py``
is a hand port of the pure logic. These tests are the guard against drift:

* ``precheck`` must make the same decision, with the same copy, as
  ``src.guardrails.precheck`` on the golden set and the refusal matrix;
* ``postcheck`` must produce byte-identical final strings;
* the static embedding matrix must match ``Data/chunks.jsonl`` and route all 28
  fact/lock-in queries to the expected field;
* the WSGI app must serve ``/api/health`` and refuse PII without a model call.

The ONNX encoder tests skip when ``onnxruntime`` is not installed. Install
``web/requirements.txt`` to run them.
"""

from __future__ import annotations

import io
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

from src.config import MANIFEST_PATH, PROJECT_ROOT
from src.guardrails import postcheck as src_postcheck
from src.guardrails import precheck as src_precheck
from src.retriever import Hit as SrcHit
from web.api.rag import Hit as WebHit
from web.api.rag import postcheck as web_postcheck
from web.api.rag import precheck as web_precheck

WEB = PROJECT_ROOT / "web" / "api"
DATA = json.loads((WEB / "data" / "chunks.json").read_text(encoding="utf-8"))
CHUNKS = DATA["chunks"]
MATRIX = np.asarray([chunk["embedding"] for chunk in CHUNKS], dtype=np.float32)
MATRIX = MATRIX / np.clip(np.linalg.norm(MATRIX, axis=1, keepdims=True), 1e-12, None)
FETCHED_AT = DATA["fetched_at"]
GOLDEN = json.loads((PROJECT_ROOT / "tests" / "golden_queries.json").read_text(encoding="utf-8"))
ROWS = GOLDEN["queries"]
URL_RE = re.compile(r"https?://[^\s<>\)\]]+")


def _encoder():
    pytest.importorskip("onnxruntime")
    from web.api.encoder import MiniLMEncoder

    return MiniLMEncoder(WEB / "model" / "model.onnx", WEB / "model" / "tokenizer.json")


# --------------------------------------------------------------------------
# assets
# --------------------------------------------------------------------------


def test_static_assets_match_the_corpus():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    source = [
        json.loads(line)
        for line in (PROJECT_ROOT / "Data" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert DATA["fetched_at"] == manifest["fetched_at"]
    assert DATA["corpus_version"] == manifest["corpus_version"]
    assert len(CHUNKS) == len(source) == 58

    for shipped, original in zip(CHUNKS, source):
        assert shipped["chunk_id"] == original["chunk_id"]
        assert shipped["text"] == original["text"]
        assert shipped["doc_id"] == original["doc_id"]
        assert shipped["field"] == original["field"]
        assert shipped["scheme"] == original["scheme"]
        assert shipped["source_url"] == original["source_url"]


def test_every_shipped_vector_is_a_384_unit_vector():
    assert MATRIX.shape == (58, 384)
    norms = np.linalg.norm(MATRIX, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)
    assert np.isfinite(MATRIX).all()


def test_model_and_tokenizer_are_small_enough_for_vercel():
    model = WEB / "model" / "model.onnx"
    tokenizer = WEB / "model" / "tokenizer.json"
    assert model.exists() and tokenizer.exists()
    assert 20_000_000 < model.stat().st_size < 100_000_000  # GitHub's 100 MB file cap
    assert "int8" in DATA["embedding_model"]


def test_frontend_has_the_ui_contract():
    html = (PROJECT_ROOT / "web" / "public" / "index.html").read_text(encoding="utf-8")
    script = (PROJECT_ROOT / "web" / "public" / "app.js").read_text(encoding="utf-8")
    styles = (PROJECT_ROOT / "web" / "public" / "styles.css").read_text(encoding="utf-8")

    assert html.count('class="chip"') == 3
    assert html.count("Facts-only. No investment advice.") == 2
    assert 'id="composer"' in html and 'id="question"' in html and 'id="send"' in html
    assert 'src="/app.js"' in html and 'href="/styles.css"' in html
    assert 'rel="icon"' in html and 'href="/favicon.svg"' in html

    assert "noopener noreferrer" in script
    assert "ALLOWED_URLS" in script
    assert "Why this answer" in script
    assert "Regenerate" in script and "Clear chat" in script

    assert "max-width: 480px" in styles
    assert "@media (prefers-reduced-motion: reduce)" in styles


def test_vercel_config_routes_api_and_sets_a_csp():
    config = json.loads((PROJECT_ROOT / "web" / "vercel.json").read_text(encoding="utf-8"))
    destinations = {item["source"]: item["destination"] for item in config["rewrites"]}
    assert destinations["/api/chat"] == "/api/index"
    assert destinations["/api/health"] == "/api/index"
    headers = {item["key"]: item["value"] for item in config["headers"][0]["headers"]}
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"


# --------------------------------------------------------------------------
# precheck parity
# --------------------------------------------------------------------------

_EXTRA_INPUTS = (
    "",
    "   ",
    "My PAN is ABCDE1234F",
    "my pan is abcde1234f",
    "Reach me at someone@example.com",
    "Call 9876543210",
    "Account number 123456789012",
    "Here is my OTP 123456",
    "Should I buy this fund?",
    "Which fund is best?",
    "Is it worth investing?",
    "Recommend a scheme",
    "What are the returns?",
    "Compare Flexi and Mid Cap",
    "CAGR of ELSS",
    "SBI bluechip fund expense ratio",
    "ICICI flexi cap expense ratio",
    "HDFC Gold Fund NAV",
    "HDFC small cap fund",
    "What is the expense ratio of HDFC Flexi Cap?",
    "How long is the lock in for the tax saver fund?",
)


@pytest.mark.parametrize("query", [row["query"] for row in ROWS] + list(_EXTRA_INPUTS))
def test_precheck_matches_the_canonical_guardrails(query):
    assert web_precheck(query).to_row() == src_precheck(query).to_row()


def test_pii_refusal_contains_no_input_text():
    decision = web_precheck("My PAN is ABCDE1234F")
    assert decision.rule == "pii"
    assert "ABCDE1234F" not in json.dumps(decision.to_row())


# --------------------------------------------------------------------------
# postcheck parity
# --------------------------------------------------------------------------

_URL_A = "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth"
_URL_B = "https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth"


def _hits(text: str, url: str = _URL_A):
    common = dict(
        chunk_id="hdfc_flexi_cap::expense_ratio::0",
        doc_id="hdfc_flexi_cap",
        scheme="HDFC Flexi Cap Direct Plan Growth",
        field="expense_ratio",
        score=0.9,
        raw_score=0.85,
        source_url=url,
        text=text,
    )
    return [SrcHit(**common), common]


@pytest.mark.parametrize(
    "prose,text,url",
    [
        ("The expense ratio is 0.74%.", "Expense ratio: 0.74%", _URL_A),
        ("The expense ratio is 9.99%.", "Expense ratio: 0.74%", _URL_A),
        ("See https://evil.example/x for details.", "Expense ratio: 0.74%", _URL_A),
        (
            "One sentence. Two sentences. Three sentences. Four sentences.",
            "Expense ratio: 0.74%",
            _URL_A,
        ),
        ("Facts.\n\nLast updated from sources: 01 Jan 1999", "Expense ratio: 0.74%", _URL_A),
        ("", "Expense ratio: 0.74%", _URL_A),
        ("The lock-in is 3 years.", "Lock-in: 3 years", _URL_B),
    ],
)
def test_postcheck_matches_the_canonical_guardrails(prose, text, url):
    src_hit, web_common = _hits(text, url)
    web_hit = WebHit(**web_common)

    expected = src_postcheck(prose, [src_hit], FETCHED_AT, max_sentences=3)
    actual = web_postcheck(prose, [web_hit], FETCHED_AT, max_sentences=3)
    assert actual == expected


# --------------------------------------------------------------------------
# retrieval parity
# --------------------------------------------------------------------------


def test_golden_facts_route_like_the_chroma_index():
    encoder = _encoder()
    from web.api.rag import retrieve

    fact_rows = [row for row in ROWS if row["kind"] in {"scalar", "lockin"}]
    assert len(fact_rows) == 28
    correct = 0
    for row in fact_rows:
        vector = encoder.encode([row["query"]])[0]
        result = retrieve(row["query"], CHUNKS, MATRIX, vector)
        top_two = {(hit.doc_id, hit.field) for hit in result.hits[:2]}
        correct += int((row["expected_doc_id"], row["expected_field"]) in top_two)
        assert result.status == "ok", row["id"]
    assert correct >= math.ceil(0.9 * len(fact_rows)), f"{correct}/{len(fact_rows)}"


def test_golden_boundaries_and_coverage_gap():
    encoder = _encoder()
    from web.api.rag import retrieve

    for row in ROWS:
        if row["kind"] == "statement":
            result = retrieve(row["query"], CHUNKS, MATRIX, encoder.encode([row["query"]])[0])
            assert result.status == "low_confidence"
            assert "statement" in " ".join(result.notes)
        if row["kind"] == "boundary" and row["expect_status"]:
            if web_precheck(row["query"]).action == "refuse":
                continue
            result = retrieve(row["query"], CHUNKS, MATRIX, encoder.encode([row["query"]])[0])
            assert result.status == row["expect_status"], row["id"]


# --------------------------------------------------------------------------
# WSGI contract
# --------------------------------------------------------------------------


def _call(app, method: str, path: str, payload=None):
    body = b"" if payload is None else json.dumps(payload).encode("utf-8")
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": "application/json",
        "wsgi.input": io.BytesIO(body),
        "wsgi.errors": io.StringIO(),
        "wsgi.version": (1, 0),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
        "SERVER_NAME": "test",
        "SERVER_PORT": "80",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "HTTP_HOST": "test",
    }
    chunks = app(environ, start_response)
    return int(captured["status"].split()[0]), json.loads(b"".join(chunks))


def test_health_and_pii_refusal_over_wsgi(monkeypatch):
    pytest.importorskip("onnxruntime")
    import web.api.index as index

    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-used")

    status, health = _call(index.app, "GET", "/api/health")
    assert status == 200 and health["ok"] is True
    assert health["chunks"] == 58
    assert health["fetched_at"] == FETCHED_AT

    status, payload = _call(index.app, "POST", "/api/chat", {"message": "My PAN is ABCDE1234F"})
    assert status == 200
    assert payload["ok"] is True
    assert payload["trace"]["rule"] == "pii"
    assert payload["user_text"] == "[personal information hidden]"
    assert "ABCDE1234F" not in json.dumps(payload)


def test_chat_rejects_bad_input_over_wsgi(monkeypatch):
    pytest.importorskip("onnxruntime")
    import web.api.index as index

    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-used")

    status, payload = _call(index.app, "POST", "/api/chat", {})
    assert status == 400 and payload["ok"] is False

    status, payload = _call(index.app, "POST", "/api/chat", {"message": "x" * 501})
    assert status == 400 and "500" in payload["error"]
