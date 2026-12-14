"""Phase 6 — orchestration, kept out of the Streamlit script on purpose.

The UI contract is small and testable::

    precheck -> retrieve -> (low confidence? template)
             -> stream_answer -> postcheck -> message

``src/app.py`` owns rendering only. Keeping the sequence here means the demo can
also be exercised headlessly (``python -m src.orchestrator "…"``) and the tests
do not need a browser or a running Streamlit server.

The message object is exactly the contract in implementation.md Phase 6::

    {"role", "text", "citation", "last_updated", "trace"}

``text`` is prose only. Citation and footer are parsed out of the *post-checked*
string, so the UI can never render a link that validation later removed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Iterator

from src.config import settings
from src.constants import AMC_OVERVIEW_URL
from src.embedder import EmbedderError, assert_index_matches_manifest
from src.generator import (
    MAX_CONTEXT_CHUNKS,
    GeneratorError,
    manifest_fetched_at,
    stream_answer,
)
from src.guardrails import (
    NO_MATCH_MESSAGE,
    Decision,
    format_source_date,
    postcheck,
    precheck,
    render_refusal,
)
from src.retriever import Hit, RetrievalError, RetrievalResult, retrieve

#: PRD §7 copy. Kept here so the UI and its tests share one source.
WELCOME = "HDFC Mutual Fund, answered from official pages"
SUBTITLE = (
    "Facts-only answers about expense ratio, exit load, lock-in, SIP, NAV and "
    "the other published details of four HDFC schemes."
)
COMPOSER_PLACEHOLDER = "Ask about expense ratio, exit load, lock-in…"
TRACE_LABEL = "Why this answer"
ERROR_MESSAGE = "Couldn't fetch an answer right now. Please try again."
REDACTED_INPUT = "[personal information hidden]"

#: Static chips per implementation.md decision #5 (predictable demo).
EXAMPLE_CHIPS: tuple[str, ...] = (
    "What is the expense ratio of HDFC Flexi Cap Direct Growth?",
    "What is the lock-in period for HDFC ELSS Tax Saver?",
    "How do I download my capital-gains statement?",
)

_FOOTER_PREFIX = "Last updated from sources: "
_PREVIEW_CHARS = 200


class OrchestrationError(RuntimeError):
    """Startup or wiring failure that should be shown to the operator."""


# --------------------------------------------------------------------------
# startup
# --------------------------------------------------------------------------


def startup_check() -> None:
    """Validate the two things a demo cannot recover from at runtime.

    * a matching index (architecture §9 / embedder startup guard);
    * a Groq key, because the landing page otherwise looks healthy and fails on
      the first real question.

    Both messages tell the operator exactly what to run. They are never rendered
    as a model answer.
    """
    if not settings.groq_api_key:
        raise OrchestrationError(
            "GROQ_API_KEY is not set. Add it to .env and restart the app."
        )
    try:
        assert_index_matches_manifest()
    except EmbedderError:
        raise
    except Exception as exc:  # pragma: no cover - defensive startup wrapper
        raise OrchestrationError(f"could not validate the index: {exc}") from exc


# --------------------------------------------------------------------------
# message contract
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AnswerMessage:
    """The object the UI renders and the tests assert against."""

    role: str
    text: str
    citation: str | None
    last_updated: str | None
    trace: dict = field(default_factory=dict)

    def to_row(self) -> dict:
        return {
            "role": self.role,
            "text": self.text,
            "citation": self.citation,
            "last_updated": self.last_updated,
            "trace": self.trace,
        }


def _split_final(final: str) -> tuple[str, str, str]:
    """``prose\\n\\nURL\\nLast updated…`` → ``(prose, URL, date)``."""
    body, rest = final.split("\n\n", 1)
    citation, footer = rest.rsplit("\n", 1)
    date = footer[len(_FOOTER_PREFIX) :] if footer.startswith(_FOOTER_PREFIX) else footer
    return body.strip(), citation.strip(), date.strip()


def _preview(text: str) -> str:
    flat = " ".join((text or "").split())
    return flat[:_PREVIEW_CHARS] + ("…" if len(flat) > _PREVIEW_CHARS else "")


def _hit_row(hit: Hit) -> dict:
    return {
        "chunk_id": hit.chunk_id,
        "field": hit.field,
        "score": round(float(hit.score), 3),
        "raw_score": round(float(hit.raw_score), 3),
        "source_url": hit.source_url,
        "preview": _preview(hit.text),
    }


def _refusal_trace(decision: Decision) -> dict:
    return {
        "rule": decision.rule,
        "status": "refused",
        "hits": [],
        "notes": [],
    }


def user_visible_query(prepared: PreparedAnswer, raw_query: str) -> str:
    """What may be rendered/stored as the user's bubble.

    A PII refusal is complete before this call, so its raw value must never
    enter session state, a trace or the rendered transcript (AC-7).
    """
    if prepared.decision.rule == "pii":
        return REDACTED_INPUT
    return raw_query.strip()


def _no_match_trace(result: RetrievalResult | None) -> dict:
    return {
        "rule": "low_confidence" if getattr(result, "status", "") == "low_confidence" else "out_of_corpus",
        "status": getattr(result, "status", "low_confidence"),
        "resolved_scheme": getattr(result, "resolved_scheme", None),
        "top_score": round(float(getattr(result, "top_score", 0.0)), 3),
        "hits": [],
        "notes": list(getattr(result, "notes", []) or []),
    }


# --------------------------------------------------------------------------
# prepared answer
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedAnswer:
    """Everything needed to stream, finalize or render one question.

    ``query`` is blank for a PII refusal: the raw value must not survive in an
    object the UI might keep, log or render. The refusal message is already
    complete in ``immediate``.
    """

    query: str
    fetched_at: str
    decision: Decision
    result: RetrievalResult | None
    context_hits: tuple[Hit, ...]
    immediate: AnswerMessage | None = None

    @property
    def needs_generation(self) -> bool:
        return self.immediate is None

    def stream(self, *, client=None) -> Iterator[str]:
        """Yield prose deltas only; citation/footer are added by ``finalize``."""
        if self.immediate is not None:
            return
        yield from stream_answer(
            self.query, self.context_hits, self.fetched_at, client=client
        )

    def finalize(self, prose: str) -> AnswerMessage:
        """Run post-checks and split the validated answer into the UI contract."""
        if self.immediate is not None:
            return self.immediate

        final = postcheck(prose, self.context_hits, self.fetched_at)
        body, citation, date = _split_final(final)
        downgraded = body == NO_MATCH_MESSAGE and citation == AMC_OVERVIEW_URL
        trace = {
            "rule": "grounding" if downgraded else None,
            "status": "no_match" if downgraded else "ok",
            "resolved_scheme": getattr(self.result, "resolved_scheme", None),
            "top_score": round(float(getattr(self.result, "top_score", 0.0)), 3),
            "hits": [_hit_row(hit) for hit in self.context_hits],
            "notes": list(getattr(self.result, "notes", []) or []),
        }
        return AnswerMessage(
            role="assistant",
            text=body,
            citation=citation,
            last_updated=date,
            trace=trace,
        )


def prepare(
    query: str,
    *,
    fetched_at: str | None = None,
    collection=None,
) -> PreparedAnswer:
    """Run precheck and retrieval, returning either a finished refusal or a stream.

    Refusals and low-confidence results never reach generation. This is the
    whole point of the gate sequence in architecture §6.6.
    """
    text = query.strip() if isinstance(query, str) else ""
    date = fetched_at or manifest_fetched_at()
    decision = precheck(text)

    if decision.action == "refuse":
        body, citation, updated = _split_final(render_refusal(decision, date))
        safe_query = "" if decision.rule == "pii" else text
        return PreparedAnswer(
            query=safe_query,
            fetched_at=date,
            decision=decision,
            result=None,
            context_hits=(),
            immediate=AnswerMessage(
                role="assistant",
                text=body,
                citation=citation,
                last_updated=updated,
                trace=_refusal_trace(decision),
            ),
        )

    result = retrieve(text, collection=collection)

    if result.status != "ok":
        body, citation, updated = _split_final(
            postcheck(NO_MATCH_MESSAGE, [], date)
        )
        return PreparedAnswer(
            query=text,
            fetched_at=date,
            decision=decision,
            result=result,
            context_hits=(),
            immediate=AnswerMessage(
                role="assistant",
                text=body,
                citation=citation,
                last_updated=updated,
                trace=_no_match_trace(result),
            ),
        )

    return PreparedAnswer(
        query=text,
        fetched_at=date,
        decision=decision,
        result=result,
        context_hits=tuple(result.hits[:MAX_CONTEXT_CHUNKS]),
    )


def answer(
    query: str,
    *,
    fetched_at: str | None = None,
    client=None,
    collection=None,
) -> AnswerMessage:
    """Headless form of the full pipeline, used by tests and the CLI."""
    prepared = prepare(query, fetched_at=fetched_at, collection=collection)
    if prepared.immediate is not None:
        return prepared.immediate
    prose = "".join(prepared.stream(client=client)).strip()
    return prepared.finalize(prose)


def build_error_message(
    prepared: PreparedAnswer | None, exc: Exception
) -> AnswerMessage:
    """Generic user-facing failure with the most relevant link, never a stack.

    A failed generation is not a sourced answer, so it carries no footer; the
    citation is still shown because the requirement says failures keep a usable
    link, and the trace records whether a retry is worth offering.
    """
    citation = AMC_OVERVIEW_URL
    hits: list[dict] = []
    if prepared is not None and prepared.context_hits:
        citation = prepared.context_hits[0].source_url
        hits = [_hit_row(hit) for hit in prepared.context_hits]
    return AnswerMessage(
        role="assistant",
        text=ERROR_MESSAGE,
        citation=citation,
        last_updated=None,
        trace={
            "rule": "generator_error",
            "status": "error",
            "retryable": bool(getattr(exc, "retryable", False)),
            "hits": hits,
            "notes": [],
        },
    )


# --------------------------------------------------------------------------
# CLI — orchestration without the browser
# --------------------------------------------------------------------------


def _print_message(message: AnswerMessage) -> None:
    print(message.text)
    if message.citation:
        print(f"\n{message.citation}")
    if message.last_updated:
        print(f"{_FOOTER_PREFIX}{message.last_updated}")


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="Phase 6 — orchestrate one question without the UI."
    )
    parser.add_argument("query", help="natural-language fact question")
    parser.add_argument("--json", action="store_true", help="emit the message object")
    args = parser.parse_args(argv)

    try:
        message = answer(args.query)
    except (RetrievalError, EmbedderError, GeneratorError) as exc:
        print(f"orchestration failed: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(message.to_row(), ensure_ascii=False, indent=2))
    else:
        _print_message(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
