"""Phase 7 — four failure drills, runnable before a demo.

    python scripts/qa_failure_drills.py

Each drill asserts the designed degradation:

1. a dropped connection after the first token -> typed ``GeneratorError`` and
   the clear error card with a usable link, never a partial answer or a stack;
2. a bad ``GROQ_API_KEY`` -> a non-retryable configuration error;
3. a corrupt ``chunks.jsonl`` -> startup guard names the bad line and says how
   to rebuild, instead of serving a stale index;
4. a missing Chroma collection -> startup guard says how to rebuild.

Drill 1 simulates the network drop with a stub stream so the check is
deterministic and costs no tokens. Drill 2 is a live 401 against Groq, because
the point is the real SDK error shape.

The script writes ``logs/qa_failure_drills.json`` (gitignored). It never writes
the question text, a key, or PII.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from src.config import LOGS_DIR, settings
from src.embedder import EmbedderError, assert_index_matches_manifest, get_collection
from src.generator import GeneratorError, available_models
from src.orchestrator import (
    ERROR_MESSAGE,
    build_error_message,
    prepare,
)


class _BrokenStream:
    """One valid delta, then the connection dies."""

    def __init__(self) -> None:
        self._sent = False

    def __iter__(self):
        return self

    def __next__(self):
        if self._sent:
            raise ConnectionError("simulated network drop mid-answer")
        self._sent = True
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(content="The expense ratio is "),
                )
            ]
        )


class _BrokenClient:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_: _BrokenStream())
        )


def _record(name: str, passed: bool, detail: str) -> dict:
    print(f"[{'PASS' if passed else 'FAIL'}] {name}")
    print(f"       {detail}")
    return {"drill": name, "passed": passed, "detail": detail}


def drill_network_drop() -> dict:
    name = "network drops mid-answer"
    try:
        prepared = prepare("What is the expense ratio of HDFC Flexi Cap?")
        if prepared.immediate is not None:
            return _record(name, False, "fact question became a refusal")

        rendered: list[str] = []
        try:
            for delta in prepared.stream(client=_BrokenClient()):
                rendered.append(delta)
        except GeneratorError as exc:
            message = build_error_message(prepared, exc)
            checks = {
                "error copy": message.text == ERROR_MESSAGE,
                "usable link": message.citation
                == prepared.context_hits[0].source_url,
                "no fake footer": message.last_updated is None,
                "retryable": message.trace.get("retryable") is True,
                "no stack in text": "Traceback" not in message.text,
            }
            failed = [key for key, ok in checks.items() if not ok]
            detail = (
                f"streamed {len(rendered)} token(s), then raised "
                f"{type(exc).__name__}; error card link={message.citation}"
            )
            if failed:
                detail += f"; failed: {failed}"
            return _record(name, not failed, detail)
        return _record(name, False, "stream completed; the drop was not detected")
    except Exception as exc:  # pragma: no cover - drill harness guard
        return _record(name, False, f"unexpected {type(exc).__name__}: {exc}")


def drill_bad_key() -> dict:
    name = "bad GROQ_API_KEY"
    try:
        from groq import Groq

        client = Groq(
            api_key="gsk_" + "invalid" * 6 + "0000",
            max_retries=0,
        )
        try:
            available_models(client=client)
        except GeneratorError as exc:
            message = build_error_message(None, exc)
            checks = {
                "typed GeneratorError": True,
                "non-retryable": exc.retryable is False,
                "error copy": message.text == ERROR_MESSAGE,
                "AMC link": message.citation is not None,
                "no fake footer": message.last_updated is None,
            }
            failed = [key for key, ok in checks.items() if not ok]
            detail = (
                f"{type(exc).__name__} retryable={exc.retryable}; "
                f"error card link={message.citation}"
            )
            if failed:
                detail += f"; failed: {failed}"
            return _record(name, not failed, detail)
        return _record(name, False, "Groq accepted the invalid key")
    except ImportError as exc:  # pragma: no cover
        return _record(name, False, f"groq package missing: {exc}")
    except Exception as exc:  # pragma: no cover
        return _record(name, False, f"unexpected {type(exc).__name__}: {exc}")


def drill_corrupt_chunks() -> dict:
    name = "corrupt chunks.jsonl"
    tmp = Path(tempfile.mkdtemp(prefix="mf_faq_corrupt_")) / "chunks.jsonl"
    # A truncated line: valid-looking start, but invalid JSON.
    tmp.write_text('{"chunk_id": "broken", \n', encoding="utf-8")
    try:
        assert_index_matches_manifest(chunks_path=tmp)
    except EmbedderError as exc:
        text = str(exc)
        checks = {
            "names the JSON error": "not valid JSON" in text,
            "actionable rebuild": "python -m src.chunker" in text,
            "no traceback": "Traceback" not in text,
        }
        failed = [key for key, ok in checks.items() if not ok]
        detail = f"{type(exc).__name__}: {text.splitlines()[0]}"
        if failed:
            detail += f"; failed: {failed}"
        return _record(name, not failed, detail)
    except Exception as exc:  # pragma: no cover
        return _record(name, False, f"unexpected {type(exc).__name__}: {exc}")
    finally:
        tmp.unlink(missing_ok=True)
        tmp.parent.rmdir()
    return _record(name, False, "corrupt file was accepted")


def drill_missing_collection() -> dict:
    name = "missing collection"
    try:
        get_collection("mf_faq_1900_01_01")
    except EmbedderError as exc:
        text = str(exc)
        checks = {
            "names the collection": "mf_faq_1900_01_01" in text,
            "actionable rebuild": "python scripts/build_index.py" in text,
            "no traceback": "Traceback" not in text,
        }
        failed = [key for key, ok in checks.items() if not ok]
        detail = f"{type(exc).__name__}: {text.splitlines()[0]}"
        if failed:
            detail += f"; failed: {failed}"
        return _record(name, not failed, detail)
    except Exception as exc:  # pragma: no cover
        return _record(name, False, f"unexpected {type(exc).__name__}: {exc}")
    return _record(name, False, "missing collection was opened")


def main() -> int:
    print(f"model: {settings.groq_model}")
    print()
    results = [
        drill_network_drop(),
        drill_bad_key(),
        drill_corrupt_chunks(),
        drill_missing_collection(),
    ]
    passed = sum(1 for row in results if row["passed"])
    print()
    print(f"failure drills: {passed}/{len(results)} passed")

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    out = LOGS_DIR / "qa_failure_drills.json"
    out.write_text(
        json.dumps({"passed": passed, "total": len(results), "results": results}, indent=2),
        encoding="utf-8",
    )
    print(f"cached: {out}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
