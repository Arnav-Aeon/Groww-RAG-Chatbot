"""Phase 6 — Streamlit shell for the facts-only FAQ assistant.

Orchestration lives in :mod:`src.orchestrator`; this module only renders it.
That keeps the Streamlit rerun model out of the answer pipeline and lets the
contract be tested headlessly.

Run:

    streamlit run src/app.py
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

# `streamlit run src/app.py` puts src/ on sys.path, not the project root.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import streamlit as st

from src.embedder import EmbedderError
from src.generator import GeneratorError, manifest_fetched_at
from src.guardrails import DISCLAIMER, format_source_date
from src.orchestrator import (
    COMPOSER_PLACEHOLDER,
    EXAMPLE_CHIPS,
    SUBTITLE,
    TRACE_LABEL,
    WELCOME,
    AnswerMessage,
    OrchestrationError,
    PreparedAnswer,
    build_error_message,
    prepare,
    startup_check,
    user_visible_query,
)
from src.retriever import RetrievalError

PAGE_TITLE = "HDFC Mutual Fund FAQ"
SOURCE_LABEL = "Official source · Groww"
AVATARS = {"user": "🧑", "assistant": "🌿"}
RULE_LABELS = {
    None: "No refusal — the answer is grounded in retrieved chunks.",
    "empty": "No question was provided.",
    "pii": "Guardrail 1 fired: personal or account information refused.",
    "advice": "Guardrail 2 fired: investment advice refused.",
    "performance": "Guardrail 3 fired: return comparison refused.",
    "out_of_corpus": "Guardrail 4 fired: outside the five-page corpus.",
    "low_confidence": "No answer served: retrieval confidence was too low.",
    "grounding": "Answer downgraded: a number was not present in the context.",
    "generator_error": "Generation failed; no unsourced fallback was shown.",
}

_CSS = """
<style>
  :root {
    --accent: #00a86b;
    --accent-soft: #e8f7f0;
    --ink: #1f2937;
    --muted: #4b5563;
    --line: #e5e7eb;
    --card: #ffffff;
    --wash: #f7faf8;
  }
  html, body, [class*="css"] {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
      "Helvetica Neue", Arial, sans-serif;
    color: var(--ink);
  }
  [data-testid="stHeader"], [data-testid="stToolbar"] { display: none; }
  .block-container {
    max-width: 780px;
    padding-top: 2rem;
    padding-bottom: 1.5rem;
  }
  h1, h2, h3 { letter-spacing: -0.02em; }
  .hero-kicker {
    color: var(--accent);
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    margin-bottom: 0.35rem;
  }
  .hero-subtitle { color: var(--muted); font-size: 1rem; margin-top: -0.35rem; }
  .page-footer {
    color: var(--muted);
    font-size: 0.78rem;
    border-top: 1px solid var(--line);
    margin-top: 1.25rem;
    padding-top: 0.65rem;
  }
  .answer-footer {
    color: var(--muted);
    font-size: 0.78rem;
    margin-top: 0.55rem;
  }
  .source-card {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    background: var(--wash);
    border: 1px solid var(--line);
    border-radius: 12px;
    padding: 0.55rem 0.75rem;
    margin: 0.55rem 0 0.1rem;
    font-size: 0.86rem;
  }
  .source-card a {
    color: #007a4d;
    font-weight: 650;
    text-decoration: none;
  }
  .source-card a:hover { text-decoration: underline; }
  .source-card .domain { color: var(--muted); }
  .chip-hint { color: var(--muted); font-size: 0.86rem; margin-bottom: 0.4rem; }
  div[data-testid="stChatMessage"] {
    border-radius: 16px;
    padding: 0.15rem 0.1rem;
  }
  div[data-testid="stChatMessage"]:has([aria-label="Chat message from user"]) {
    flex-direction: row-reverse;
    align-items: flex-start;
    background: transparent;
    padding: 0;
  }
  div[data-testid="stChatMessage"]:has([aria-label="Chat message from user"])
    [data-testid="stChatMessageContent"] {
    flex: 0 1 auto;
    max-width: 85%;
    margin-left: auto;
    background: var(--accent-soft);
    border: 1px solid #d7ecdf;
    border-radius: 16px;
    padding: 0.55rem 0.85rem;
  }
  div[data-testid="stChatMessage"]:has([aria-label="Chat message from user"]) .stMarkdown {
    text-align: left;
  }
  div[data-testid="stChatMessage"] p { line-height: 1.55; }
  div[data-testid="stCaptionContainer"] { color: var(--muted); }
  .stButton > button {
    border-radius: 999px;
    border: 1px solid var(--line);
    min-height: 2.75rem;
    height: auto;
    padding: 0.55rem 0.8rem;
    transition: border-color 120ms ease, background 120ms ease;
  }
  /* Streamlit truncates button labels by default; chips must wrap instead. */
  .stButton > button * {
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    overflow-wrap: anywhere;
  }
  .stButton > button:hover {
    border-color: var(--accent);
    background: var(--accent-soft);
    color: #065f46;
  }
  .stButton > button:focus-visible,
  button:focus-visible,
  a:focus-visible,
  input:focus-visible,
  textarea:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  div[data-testid="stExpander"] {
    border: 1px solid var(--line);
    border-radius: 12px;
    background: var(--card);
  }
  @media (max-width: 480px) {
    .block-container { padding-left: 0.75rem; padding-right: 0.75rem; }
    h1, h1 span { font-size: 1.95rem !important; line-height: 1.2 !important; }
    .source-card { align-items: flex-start; }
    .stButton > button { font-size: 0.82rem; padding: 0.5rem 0.6rem; }
    div[data-testid="stChatMessage"]:has([aria-label="Chat message from user"])
      [data-testid="stChatMessageContent"] { max-width: 88%; }
  }
</style>
"""


# --------------------------------------------------------------------------
# startup
# --------------------------------------------------------------------------


@st.cache_resource(show_spinner=False)
def _validate_startup() -> None:
    startup_check()


def _init_state() -> None:
    """Only the in-memory message list and transient controls live here.

    Nothing is written to disk. On reload/new session Streamlit clears this
    dictionary, which is the required privacy behaviour.
    """
    defaults = {
        "messages": [],
        "pending": None,
        "last_query": None,
        "last_error_query": None,
        "stop_requested": False,
        "generating": False,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------


def _source_card(url: str) -> None:
    safe_url = html.escape(url, quote=True)
    st.markdown(
        f'<div class="source-card">'
        f'<span aria-hidden="true">↗</span>'
        f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer" '
        f'aria-label="Open the official Groww source in a new tab">'
        f"{SOURCE_LABEL}</a>"
        f'<span class="domain">groww.in</span>'
        f"</div>",
        unsafe_allow_html=True,
    )


def _answer_footer(last_updated: str | None) -> None:
    if not last_updated:
        return
    st.markdown(
        f'<div class="answer-footer">Last updated from sources: '
        f"{html.escape(last_updated)}</div>",
        unsafe_allow_html=True,
    )


def _trace_text(trace: dict) -> str:
    status = trace.get("status") or "ok"
    rule = trace.get("rule")
    if status == "error":
        retry = "retryable" if trace.get("retryable") else "not retryable"
        return f"{RULE_LABELS['generator_error']} ({retry})."
    if status == "stopped":
        return "Generation stopped before the full answer was checked."
    if status in {"refused", "no_match", "ok", "low_confidence", "out_of_corpus"}:
        return RULE_LABELS.get(rule, RULE_LABELS[None])
    return f"Status: {status}."


def _render_trace(trace: dict | None) -> None:
    trace = trace or {}
    with st.expander(TRACE_LABEL, expanded=False):
        st.caption(_trace_text(trace))

        if trace.get("resolved_scheme"):
            st.caption(f"Resolved scheme: {trace['resolved_scheme']}")
        if trace.get("top_score") is not None:
            st.caption(f"Top score: {trace['top_score']:.3f}")

        for note in trace.get("notes") or []:
            st.caption(f"Note: {note}")

        hits = trace.get("hits") or []
        if not hits:
            st.caption("No retrieved chunk was used for this answer.")
            return

        for index, hit in enumerate(hits, start=1):
            st.markdown(
                f"**{index}. {hit['field']}** · score `{hit['score']:.3f}`"
            )
            st.caption(hit["preview"])
            st.markdown(f"[{hit['source_url']}]({hit['source_url']})")


def _render_answer(message: dict) -> None:
    st.markdown(message["text"])
    if message.get("citation"):
        _source_card(message["citation"])
    _answer_footer(message.get("last_updated"))
    _render_trace(message.get("trace"))


def _render_message(message: dict) -> None:
    with st.chat_message(message["role"], avatar=AVATARS.get(message["role"])):
        if message["role"] == "assistant":
            _render_answer(message)
        else:
            st.markdown(message["text"])


def _render_empty_state() -> None:
    st.markdown(
        '<div class="hero-kicker">HDFC Mutual Fund · 5 official pages</div>',
        unsafe_allow_html=True,
    )
    st.title(WELCOME)
    st.markdown(f'<p class="hero-subtitle">{html.escape(SUBTITLE)}</p>', unsafe_allow_html=True)
    st.markdown("#### Try a fact question")
    st.markdown(
        '<p class="chip-hint">Three examples — each answer cites one official page.</p>',
        unsafe_allow_html=True,
    )
    columns = st.columns(3)
    for index, (column, chip) in enumerate(zip(columns, EXAMPLE_CHIPS)):
        with column:
            if st.button(chip, key=f"chip_{index}", use_container_width=True):
                st.session_state.pending = chip
                st.rerun()


def _pending_step() -> str | None:
    pending = st.session_state.get("pending")
    if pending:
        st.session_state.pending = None
        return str(pending)
    return None


# --------------------------------------------------------------------------
# the pipeline
# --------------------------------------------------------------------------


def _stream_assistant(prepared: PreparedAnswer) -> None:
    """Stream prose, then reveal only the post-checked citation and footer."""
    placeholder = st.empty()
    typing = st.empty()
    typing.caption("Generating answer…")

    stop_slot = st.empty()
    if stop_slot.button("Stop generating", key=f"stop_{len(st.session_state.messages)}"):
        st.session_state.stop_requested = True

    chunks: list[str] = []

    def tapped():
        for delta in prepared.stream():
            if st.session_state.get("stop_requested"):
                break
            chunks.append(delta)
            yield delta

    try:
        with placeholder.container():
            st.write_stream(tapped())
    except GeneratorError as exc:
        typing.empty()
        stop_slot.empty()
        placeholder.empty()
        message = build_error_message(prepared, exc)
        with placeholder.container():
            st.markdown(message.text)
        if message.citation:
            _source_card(message.citation)
        _render_trace(message.trace)
        st.session_state.last_error_query = prepared.query
        st.session_state.messages.append(message.to_row())
        return

    typing.empty()
    stop_slot.empty()
    stopped = bool(st.session_state.pop("stop_requested", False))

    message = prepared.finalize("".join(chunks))
    if stopped:
        message = AnswerMessage(
            role=message.role,
            text=message.text,
            citation=message.citation,
            last_updated=message.last_updated,
            trace={**message.trace, "status": "stopped", "stopped": True},
        )

    # If post-check truncated or replaced the prose, erase the streamed version
    # before showing the validated answer. A stripped citation must never linger.
    streamed = " ".join("".join(chunks).split())
    if " ".join(message.text.split()) != streamed:
        placeholder.empty()
        with placeholder.container():
            st.markdown(message.text)

    if message.citation:
        _source_card(message.citation)
    _answer_footer(message.last_updated)
    _render_trace(message.trace)

    st.session_state.messages.append(message.to_row())
    st.session_state.last_query = prepared.query
    st.session_state.last_error_query = None


def _handle_question(raw_query: str, fetched_at: str) -> None:
    st.session_state.generating = True
    st.session_state.stop_requested = False
    try:
        error: Exception | None = None
        prepared: PreparedAnswer | None = None
        try:
            prepared = prepare(raw_query, fetched_at=fetched_at)
        except (RetrievalError, EmbedderError) as exc:
            error = exc

        if prepared is None:
            user_message = {
                "role": "user",
                "text": raw_query.strip(),
                "citation": None,
                "last_updated": None,
                "trace": {},
            }
            st.session_state.messages.append(user_message)
            with st.chat_message("user", avatar=AVATARS["user"]):
                st.markdown(user_message["text"])
            message = build_error_message(None, error)
            with st.chat_message("assistant", avatar=AVATARS["assistant"]):
                st.markdown(message.text)
                if message.citation:
                    _source_card(message.citation)
                _render_trace(message.trace)
            st.session_state.messages.append(message.to_row())
            st.session_state.last_error_query = raw_query.strip()
        else:
            # AC-7: a PII query must not be stored or echoed. The refusal is
            # already built; only a neutral placeholder enters the transcript.
            user_text = user_visible_query(prepared, raw_query)
            user_message = {
                "role": "user",
                "text": user_text,
                "citation": None,
                "last_updated": None,
                "trace": {},
            }
            st.session_state.messages.append(user_message)
            with st.chat_message("user", avatar=AVATARS["user"]):
                st.markdown(user_text)

            if prepared.decision.rule == "pii":
                st.toast("Personal information was not stored or sent to the model.")

            if prepared.immediate is not None:
                message = prepared.immediate
                with st.chat_message("assistant", avatar=AVATARS["assistant"]):
                    _render_answer(message.to_row())
                st.session_state.messages.append(message.to_row())
                st.session_state.last_query = None
                st.session_state.last_error_query = None
            else:
                with st.chat_message("assistant", avatar=AVATARS["assistant"]):
                    _stream_assistant(prepared)
    finally:
        st.session_state.generating = False

    # Render the final transcript from state on the next pass. This removes the
    # empty-state chips in the same interaction and makes Retry/Regenerate
    # reflect the message just produced.
    st.rerun()


def _render_controls() -> None:
    messages = st.session_state.messages
    if not messages:
        return
    last = messages[-1]
    trace = last.get("trace") or {}
    status = trace.get("status")
    _, action, clear = st.columns([5, 1.35, 1.35])

    with action:
        if status == "error" and st.session_state.last_error_query:
            if st.button("Retry", key="retry_answer", use_container_width=True):
                st.session_state.pending = st.session_state.last_error_query
                st.rerun()
        elif status == "ok" and st.session_state.last_query:
            if st.button("Regenerate", key="regen_answer", use_container_width=True):
                st.session_state.pending = st.session_state.last_query
                st.rerun()

    with clear:
        if st.button("Clear chat", key="clear_chat", use_container_width=True):
            st.session_state.messages = []
            st.session_state.last_query = None
            st.session_state.last_error_query = None
            st.rerun()


# --------------------------------------------------------------------------
# page
# --------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(
        page_title=PAGE_TITLE,
        page_icon="🌿",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    st.markdown(_CSS, unsafe_allow_html=True)
    _init_state()

    try:
        _validate_startup()
        fetched_at = manifest_fetched_at()
    except (EmbedderError, OrchestrationError, GeneratorError) as exc:
        st.error("The assistant can't start yet.")
        st.code(str(exc), language="text")
        st.caption(
            "Index problems: run `python scripts/build_index.py`. "
            "Missing key: add `GROQ_API_KEY` to `.env`, then restart."
        )
        st.stop()

    messages = st.session_state.messages
    if not messages:
        _render_empty_state()
    else:
        st.markdown(
            '<div class="hero-kicker">HDFC Mutual Fund · facts only</div>',
            unsafe_allow_html=True,
        )
        for message in messages:
            _render_message(message)

    _render_controls()
    st.markdown(
        f'<div class="page-footer">{html.escape(DISCLAIMER)} · '
        f"Snapshot: {html.escape(format_source_date(fetched_at))}</div>",
        unsafe_allow_html=True,
    )
    st.caption(f"{DISCLAIMER} · Enter to send · Shift+Enter for a new line")

    incoming = _pending_step()
    typed = st.chat_input(COMPOSER_PLACEHOLDER, disabled=st.session_state.generating)
    if not incoming and typed:
        incoming = typed.strip()

    if incoming:
        if not st.session_state.generating:
            _handle_question(incoming, fetched_at)


if __name__ == "__main__":
    main()
