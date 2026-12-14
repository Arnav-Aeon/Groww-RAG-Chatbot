"""Single source of configuration.

No other module reads ``os.environ`` directly — they import ``settings`` from
here. That keeps defaults, types and the .env contract in one place, per
architecture §9.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "Data"
RAW_DIR = DATA_DIR / "raw"
MANIFEST_PATH = DATA_DIR / "manifest.json"
CHUNKS_PATH = DATA_DIR / "chunks.jsonl"
LOGS_DIR = PROJECT_ROOT / "logs"
CHROMA_DIR = PROJECT_ROOT / "chroma"
TESTS_DIR = PROJECT_ROOT / "tests"

load_dotenv(PROJECT_ROOT / ".env", override=False)


def _str(name: str, default: str | None) -> str | None:
    value = os.environ.get(name)
    return default if value is None or value.strip() == "" else value.strip()


def _int(name: str, default: int) -> int:
    raw = _str(name, None)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _float(name: str, default: float) -> float:
    raw = _str(name, None)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def _bool(name: str, default: bool) -> bool:
    raw = _str(name, None)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Runtime settings, defaults matching architecture §9."""

    groq_api_key: str | None
    groq_model: str
    embedding_model: str
    retrieval_top_k: int
    retrieval_min_score: float
    max_answer_sentences: int
    llm_temperature: float
    allow_refresh: bool

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            groq_api_key=_str("GROQ_API_KEY", None),
            groq_model=_str("GROQ_MODEL", "qwen/qwen3.8-27b"),
            embedding_model=_str(
                "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
            ),
            retrieval_top_k=_int("RETRIEVAL_TOP_K", 4),
            retrieval_min_score=_float("RETRIEVAL_MIN_SCORE", 0.35),
            max_answer_sentences=_int("MAX_ANSWER_SENTENCES", 3),
            llm_temperature=_float("LLM_TEMPERATURE", 0.1),
            allow_refresh=_bool("ALLOW_REFRESH", False),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()


settings = get_settings()


def ensure_dirs() -> None:
    """Create the writable directories this project expects to exist."""
    for path in (RAW_DIR, LOGS_DIR, CHROMA_DIR, TESTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
