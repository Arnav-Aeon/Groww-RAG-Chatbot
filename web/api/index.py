"""Vercel function: POST /api/chat, GET /api/health.

A minimal WSGI app (no framework) so the bundle stays small. The pipeline is the
same one the Streamlit app uses:

    precheck -> retrieve -> (refusal / low confidence? template)
             -> Groq -> postcheck -> message

Only three runtime dependencies are needed: numpy, onnxruntime and tokenizers.
Groq is called over its OpenAI-compatible REST endpoint with the standard
library, which avoids shipping the SDK and pydantic.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from encoder import EncoderError, MiniLMEncoder  # noqa: E402
from rag import (  # noqa: E402
    AMC_OVERVIEW_URL,
    DISCLAIMER,
    ERROR_MESSAGE,
    MAX_ANSWER_SENTENCES,
    MAX_CONTEXT_CHUNKS,
    NO_MATCH_MESSAGE,
    REDACTED_INPUT,
    Decision,
    Hit,
    build_messages,
    format_source_date,
    postcheck,
    precheck,
    render_refusal,
    retrieve,
    split_final,
)

DATA_DIR = HERE / "data"
MODEL_DIR = HERE / "model"

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "qwen/qwen3.8-27b"
REQUEST_TIMEOUT = 25
MAX_QUESTION_CHARS = 500
MAX_BODY_BYTES = 4096
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class ConfigError(RuntimeError):
    pass


class GenerationError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class State:
    chunks: list[dict]
    matrix: np.ndarray
    encoder: MiniLMEncoder
    fetched_at: str
    corpus_version: str
    model: str
    temperature: float
    top_k: int
    min_score: float


_STATE: State | None = None


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def load_state() -> State:
    global _STATE
    if _STATE is not None:
        return _STATE

    if not os.environ.get("GROQ_API_KEY", "").strip():
        raise ConfigError("GROQ_API_KEY is not set on this deployment")

    payload = json.loads((DATA_DIR / "chunks.json").read_text(encoding="utf-8"))
    chunks = payload.get("chunks") or []
    if not chunks:
        raise ConfigError("chunks.json contains no chunks")
    matrix = np.asarray([chunk["embedding"] for chunk in chunks], dtype=np.float32)
    norms = np.clip(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12, None)
    matrix = matrix / norms

    encoder = MiniLMEncoder(MODEL_DIR / "model.onnx", MODEL_DIR / "tokenizer.json")

    _STATE = State(
        chunks=chunks,
        matrix=matrix,
        encoder=encoder,
        fetched_at=str(payload["fetched_at"]),
        corpus_version=str(payload.get("corpus_version") or ""),
        model=os.environ.get("GROQ_MODEL", "").strip() or DEFAULT_MODEL,
        temperature=_env_float("LLM_TEMPERATURE", 0.1),
        top_k=max(1, _env_int("RETRIEVAL_TOP_K", 4)),
        min_score=_env_float("RETRIEVAL_MIN_SCORE", 0.35),
    )
    return _STATE


# --------------------------------------------------------------------------
# Groq (REST, stdlib)
# --------------------------------------------------------------------------


def _post_groq(messages: list[dict], state: State) -> str:
    api_key = os.environ["GROQ_API_KEY"].strip()
    body = json.dumps(
        {
            "model": state.model,
            "messages": messages,
            "temperature": state.temperature,
            "max_tokens": 300,
            "stream": False,
        }
    ).encode("utf-8")

    delays = (0.0, 1.0, 3.0)
    last: Exception | None = None
    for attempt, delay in enumerate(delays):
        if delay:
            time.sleep(delay)
        request = urllib.request.Request(
            GROQ_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "hdfc-faq-vercel/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            choices = payload.get("choices") or []
            if not choices:
                raise GenerationError("Groq returned no choices")
            message = choices[0].get("message") or {}
            return str(message.get("content") or "").strip()
        except urllib.error.HTTPError as exc:
            last = exc
            retryable = exc.code in RETRYABLE_STATUS
            if attempt == len(delays) - 1 or not retryable:
                raise GenerationError(f"Groq HTTP {exc.code}", retryable=retryable) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt == len(delays) - 1:
                raise GenerationError(type(exc).__name__, retryable=True) from exc
        except (ValueError, KeyError) as exc:
            raise GenerationError("Groq returned a malformed response") from exc

    raise GenerationError(f"Groq failed: {type(last).__name__}", retryable=True)


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------


def _message(text: str, citation: str, updated: str | None, trace: dict) -> dict:
    return {
        "text": text,
        "citation": citation,
        "last_updated": updated,
        "trace": trace,
    }


def _refusal(decision: Decision, state: State) -> dict:
    body, citation, updated = split_final(render_refusal(decision, state.fetched_at))
    return _message(
        body,
        citation,
        updated,
        {"rule": decision.rule, "status": "refused", "hits": [], "notes": []},
    )


def _no_match(result, state: State) -> dict:
    body, citation, updated = split_final(postcheck(NO_MATCH_MESSAGE, [], state.fetched_at))
    return _message(
        body,
        citation,
        updated,
        {
            "rule": "low_confidence" if getattr(result, "status", "") == "low_confidence" else "out_of_corpus",
            "status": getattr(result, "status", "low_confidence"),
            "resolved_scheme": getattr(result, "resolved_scheme", None),
            "top_score": round(float(getattr(result, "top_score", 0.0)), 3),
            "hits": [],
            "notes": list(getattr(result, "notes", []) or []),
        },
    )


def _error(citation: str, exc: Exception, hits: Iterable[Hit] = ()) -> dict:
    return _message(
        ERROR_MESSAGE,
        citation or AMC_OVERVIEW_URL,
        None,
        {
            "rule": "generator_error",
            "status": "error",
            "retryable": bool(getattr(exc, "retryable", False)),
            "hits": [hit.to_trace() for hit in hits],
            "notes": [],
        },
    )


def answer(question: str, state: State) -> dict:
    text = question.strip()
    decision = precheck(text)
    if decision.action == "refuse":
        body = _refusal(decision, state)
        body["user_text"] = REDACTED_INPUT if decision.rule == "pii" else text
        return body

    vector = state.encoder.encode([text])[0]
    result = retrieve(
        text,
        state.chunks,
        state.matrix,
        vector,
        top_k=state.top_k,
        min_score=state.min_score,
    )
    if result.status != "ok":
        body = _no_match(result, state)
        body["user_text"] = text
        return body

    hits = result.hits[:MAX_CONTEXT_CHUNKS]
    messages = build_messages(text, hits, state.fetched_at)
    try:
        prose = _post_groq(messages, state)
    except GenerationError as exc:
        print(f"chat status=generator_error retryable={exc.retryable}", flush=True)
        body = _error(hits[0].source_url if hits else AMC_OVERVIEW_URL, exc, hits)
        body["user_text"] = text
        body["http_status"] = 502
        return body

    final = postcheck(prose, hits, state.fetched_at, max_sentences=MAX_ANSWER_SENTENCES)
    body, citation, updated = split_final(final)
    downgraded = body == NO_MATCH_MESSAGE and citation == AMC_OVERVIEW_URL
    print(
        f"chat status={'no_match' if downgraded else 'ok'} "
        f"scheme={result.resolved_scheme!r} top={result.top_score:.3f} chunks={len(hits)}",
        flush=True,
    )
    return {
        "user_text": text,
        "text": body,
        "citation": citation,
        "last_updated": updated,
        "trace": {
            "rule": "grounding" if downgraded else None,
            "status": "no_match" if downgraded else "ok",
            "resolved_scheme": result.resolved_scheme,
            "top_score": round(result.top_score, 3),
            "hits": [hit.to_trace() for hit in hits],
            "notes": result.notes,
        },
    }


# --------------------------------------------------------------------------
# WSGI
# --------------------------------------------------------------------------


def _json_response(start_response, status: int, payload: dict):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(data))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    ]
    start_response(f"{status} {'OK' if status == 200 else 'ERROR'}", headers)
    return [data]


def _read_body(environ) -> bytes:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        return b""
    if length > MAX_BODY_BYTES:
        raise ValueError("request body is too large")
    return environ["wsgi.input"].read(length)


def app(environ, start_response):
    path = str(environ.get("PATH_INFO") or "")
    method = str(environ.get("REQUEST_METHOD") or "GET").upper()

    if method == "GET":
        try:
            state = load_state()
        except Exception as exc:  # configuration or asset failure
            print(f"health status=error error={type(exc).__name__}", flush=True)
            return _json_response(start_response, 500, {"ok": False, "error": "not ready"})
        return _json_response(
            start_response,
            200,
            {
                "ok": True,
                "chunks": len(state.chunks),
                "fetched_at": state.fetched_at,
                "corpus_version": state.corpus_version,
                "model": state.model,
            },
        )

    if method != "POST":
        return _json_response(start_response, 405, {"ok": False, "error": "method not allowed"})

    started = time.time()
    try:
        raw = _read_body(environ)
    except ValueError as exc:
        return _json_response(start_response, 413, {"ok": False, "error": str(exc)})

    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _json_response(start_response, 400, {"ok": False, "error": "invalid JSON"})

    question = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(question, str) or not question.strip():
        return _json_response(start_response, 400, {"ok": False, "error": "message is required"})
    if len(question) > MAX_QUESTION_CHARS:
        return _json_response(
            start_response,
            400,
            {"ok": False, "error": f"message must be at most {MAX_QUESTION_CHARS} characters"},
        )

    try:
        state = load_state()
        result = answer(question, state)
    except ConfigError as exc:
        print(f"chat status=config_error error={type(exc).__name__}", flush=True)
        return _json_response(start_response, 500, {"ok": False, "error": "service is not configured"})
    except EncoderError as exc:
        print(f"chat status=encoder_error error={type(exc).__name__}", flush=True)
        return _json_response(start_response, 500, {"ok": False, "error": "service could not start"})
    except Exception as exc:  # never leak a stack to the browser
        print(f"chat status=unhandled error={type(exc).__name__}", flush=True)
        return _json_response(start_response, 500, {"ok": False, "error": "internal error"})

    status = int(result.pop("http_status", 200))
    result["ok"] = status == 200
    result["disclaimer"] = DISCLAIMER
    result["footer"] = (
        f"Last updated from sources: {result.get('last_updated')}"
        if result.get("last_updated")
        else None
    )
    print(
        f"chat status={'error' if not result['ok'] else 'done'} "
        f"rule={result.get('trace', {}).get('rule')} ms={int((time.time() - started) * 1000)}",
        flush=True,
    )
    return _json_response(start_response, status, result)
