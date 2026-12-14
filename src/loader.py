"""Phase 1 — Loading stage.

Turns the Phase 0 HTML snapshots into one clean, citable ``.txt`` per page and
fills the manifest fields every later stage depends on (``raw_path``,
``extractor``, ``content_chars``).

Extraction chain, per architecture §6.1 / implementation.md Phase 1:

    1. ``__NEXT_DATA__`` payload  → typed label/value facts   (preferred)
    2. readability main content   → readable text            (fallback)
    3. whole-body text            → last resort

An extractor's output is only accepted if it contains the labels we know Phase 2
needs (``Expense ratio`` and ``Exit load`` on scheme pages), so a markup change
degrades to the next extractor instead of producing a silently empty corpus.

Two deliberate rules:

* **Numbers are never recomputed.** Values keep the digits the source payload
  stores — no rounding, no thousands separators, no float re-formatting. Expense
  ratio, exit load, minimum SIP, lock-in and benchmark therefore match the live
  page exactly. Units Groww renders outside the value (%, ₹, Cr) are appended,
  because Phase 2 needs them for a citable sentence.
* **Performance data is never extracted.** ``return_stats``, ``analysis``,
  ``sip_return*`` and friends are ignored entirely — PRD §9 forbids performance
  claims, so the corpus must not contain them in the first place.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

import httpx
from bs4 import BeautifulSoup

from src.config import MANIFEST_PATH, PROJECT_ROOT, RAW_DIR, ensure_dirs
from src.constants import (
    AMC_NAME,
    BROWSER_USER_AGENT,
    PAGE_BY_DOC_ID,
    SOURCE_PAGES,
    SourcePage,
)

REQUEST_TIMEOUT = 20.0
MIN_TEXT_CHARS = 2_000
#: The `next_data` fact sheet is deliberately compact — one line per fact — so it
#: has a much lower floor than a prose extraction.
MIN_STRUCTURED_CHARS = 300
#: The AMC page is deliberately reduced to AMC-level facts (its bulk is ~85
#: out-of-scope scheme cards), so it is legitimately shorter than a scheme page.
MIN_AMC_TEXT_CHARS = 120

#: Markers that mean a fallback extraction picked up page chrome rather than the
#: scheme record: cross-sell widgets, calculators, and other funds' names.
CONTAMINATION_MARKERS = (
    "similar funds",
    "sip calculator",
    "mutual fund performance",
    "top rated funds",
    "hdfc pharma",
    "invest in stocks, etfs, ipos",
)
RISKOMETER_SUFFIX = re.compile(r"\s*riskometer\s*$", re.IGNORECASE)


class LoaderError(RuntimeError):
    """Raised when the corpus cannot be produced faithfully."""


@dataclass(frozen=True)
class Document:
    """One loaded corpus page, ready for chunking."""

    doc_id: str
    scheme: str
    amc: str
    url: str
    text: str
    fetched_at: str
    http_status: int
    extractor: str
    raw_path: str


# --------------------------------------------------------------------------
# small value formatters — digits preserved, units added
# --------------------------------------------------------------------------


def _one_line(value: Any) -> str:
    """Collapse whitespace/newlines without touching the digits themselves."""
    return " ".join(str(value).split())


def _num(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"not a number: {value!r}")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = str(value)
        # Guard against exponent notation for very large/small floats.
        if "e" in text.lower():
            text = f"{value:.2f}"
        return text
    return _one_line(value)


def _pct(value: Any) -> str:
    text = _num(value)
    return text if text.endswith("%") else f"{text}%"


def _rupees(value: Any, suffix: str = "") -> str:
    text = _num(value)
    return f"₹{text}{suffix}"


# --------------------------------------------------------------------------
# text builders
# --------------------------------------------------------------------------


def _header(page: SourcePage, fetched_at: str, extractor: str) -> str:
    return "\n".join(
        [
            f"Source URL: {page.url}",
            f"Fetched at: {fetched_at}",
            f"Extractor: {extractor}",
            f"Scheme: {page.scheme}",
            f"AMC: {AMC_NAME}",
            f"Category: {page.category}",
        ]
    )


def _scheme_text(page: SourcePage, data: dict, fetched_at: str, extractor: str) -> str:
    """Label/value facts from ``mfServerSideData``, one fact per line."""
    ss: dict = data["props"]["pageProps"]["mfServerSideData"]

    # The page's own scheme name must agree with the frozen manifest, otherwise
    # retrieval metadata and chunk text would disagree.
    page_scheme = _one_line(ss.get("scheme_name", page.scheme))
    if page_scheme != page.scheme:
        raise LoaderError(
            f"[{page.doc_id}] scheme name drifted: page says {page_scheme!r}, "
            f"constants say {page.scheme!r}. Update src/constants.py deliberately."
        )

    facts: list[tuple[str, str]] = []

    def add(label: str, value: Any, fmt=_one_line) -> None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return
        facts.append((label, fmt(value)))

    add("Expense ratio", ss.get("expense_ratio"), _pct)
    add("Base expense ratio", ss.get("base_expense_ratio"), _pct)
    add("Exit load", ss.get("exit_load"))
    add("Min. SIP", ss.get("min_sip_investment"), _rupees)
    add("Min. for 1st investment", ss.get("min_investment_amount"), _rupees)

    lock_years = (ss.get("additional_details") or {}).get("lock_in_yrs")
    if lock_years:
        facts.append(("Lock-in", f"{_num(lock_years)} years"))

    risk = ss.get("nfo_risk")
    if risk:
        facts.append(("Riskometer", RISKOMETER_SUFFIX.sub("", _one_line(risk)).strip()))

    add("Benchmark", ss.get("benchmark"))
    add("Benchmark index name", ss.get("benchmark_name"))
    add("Fund manager", ss.get("fund_manager"))
    add("NAV", ss.get("nav"), _rupees)
    add("AUM", ss.get("aum"), lambda v: _rupees(v, " Cr"))
    add("Launch date", ss.get("launch_date"))

    category = _one_line(ss.get("category") or "")
    sub = _one_line(ss.get("sub_category") or "")
    if category and sub:
        facts.append(("Fund category", f"{sub} ({category})"))

    body = [_header(page, fetched_at, extractor), ""]
    body += [f"{label}: {value}" for label, value in facts]

    description = ss.get("description")
    if description:
        body += ["", "About the fund:", _one_line(description)]

    return "\n".join(body) + "\n"


def _amc_text(page: SourcePage, data: dict, fetched_at: str, extractor: str) -> str:
    """AMC-level facts only.

    The payload also carries ~85 scheme cards; per field_inventory §5.4 those
    are out of scope and deliberately dropped to avoid cross-scheme blending.
    """
    blocks = data["props"]["pageProps"]["amcMainPageData"]
    info: dict = {}
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get("key_information"), dict):
            info = block["key_information"]
            break
    if not info:
        raise LoaderError(f"[{page.doc_id}] key_information block not found")

    facts: list[tuple[str, str]] = [
        ("AMC name", _one_line(info.get("fund_house") or info.get("asset_management_company") or AMC_NAME))
    ]
    if info.get("total_aum"):
        facts.append(("AMC total AUM", _rupees(info["total_aum"], " Cr")))
    if info.get("amc_incorporation_date"):
        facts.append(("AMC incorporation date", _one_line(info["amc_incorporation_date"])[:10]))
    if info.get("ceo"):
        ceo = _one_line(info["ceo"])
        ceo = re.sub(r"\s*\([^)]*\)\s*$", "", ceo).strip() or ceo
        facts.append(("AMC chief executive officer", ceo))

    body = [_header(page, fetched_at, extractor), ""]
    body += [f"{label}: {value}" for label, value in facts]
    return "\n".join(body) + "\n"


# --------------------------------------------------------------------------
# extractors
# --------------------------------------------------------------------------


def _next_data_payload(html: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    tag = soup.find("script", id="__NEXT_DATA__")
    if not tag or not tag.string:
        return None
    try:
        return json.loads(tag.string)
    except json.JSONDecodeError:
        return None


def _extract_next_data(page: SourcePage, html: str, fetched_at: str) -> str | None:
    data = _next_data_payload(html)
    if not data:
        return None
    page_props = data.get("props", {}).get("pageProps", {})
    if "mfServerSideData" in page_props and page_props["mfServerSideData"]:
        return _scheme_text(page, data, fetched_at, "next_data")
    if "amcMainPageData" in page_props and page_props["amcMainPageData"]:
        return _amc_text(page, data, fetched_at, "next_data")
    return None


def _extract_readability(page: SourcePage, html: str, fetched_at: str) -> str | None:
    try:
        from readability import Document as ReadabilityDocument
    except ImportError:  # optional dependency
        return None
    try:
        article = ReadabilityDocument(html)
        main_html = article.summary(html_partial=True)
    except Exception:
        return None
    text = BeautifulSoup(main_html, "lxml").get_text("\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text:
        return None
    return "\n".join([_header(page, fetched_at, "readability"), "", text]) + "\n"


def _extract_body(page: SourcePage, html: str, fetched_at: str) -> str | None:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        tag.decompose()
    text = soup.get_text("\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if not text:
        return None
    return "\n".join([_header(page, fetched_at, "body"), "", text]) + "\n"


def _looks_contaminated(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in CONTAMINATION_MARKERS)


def _is_usable(page: SourcePage, text: str, extractor: str) -> bool:
    if page.doc_id == "hdfc_amc_overview":
        return (
            len(text) >= MIN_AMC_TEXT_CHARS
            and "AMC name" in text
            and "HDFC Mutual Fund" in text
        )

    if "Expense ratio" not in text or "Exit load" not in text:
        return False

    if extractor == "next_data":
        # Curated fact sheet: no page chrome by construction.
        return len(text) >= MIN_STRUCTURED_CHARS

    # Fallback prose must be substantial *and* free of cross-sell noise. A noisy
    # fallback is rejected on purpose: shipping other funds' numbers or returns
    # into the corpus would break PRD §5 (scope) and §9 (no performance claims).
    return len(text) >= MIN_TEXT_CHARS and not _looks_contaminated(text)


def _extract(page: SourcePage, html: str, fetched_at: str) -> tuple[str, str]:
    """Return (text, extractor_name) using the first extractor that produces usable text."""
    tried: list[str] = []
    for name, fn in (
        ("next_data", _extract_next_data),
        ("readability", _extract_readability),
        ("body", _extract_body),
    ):
        text = fn(page, html, fetched_at)
        tried.append(name)
        if text and _is_usable(page, text, name):
            return text, name
    raise LoaderError(
        f"[{page.doc_id}] no extractor produced usable text (tried: {', '.join(tried)}). "
        f"Page markup probably changed — inspect {page.doc_id}.html before continuing."
    )


# --------------------------------------------------------------------------
# network
# --------------------------------------------------------------------------


class _RobotsCache:
    """robots.txt policy, fetched once per host per run."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client
        self._parsers: dict[str, Any] = {}

    def allowed(self, url: str) -> bool:
        parsed = urllib.parse.urlsplit(url)
        host = f"{parsed.scheme}://{parsed.netloc}"
        if host not in self._parsers:
            from urllib import robotparser

            parser = robotparser.RobotFileParser()
            parser.set_url(f"{host}/robots.txt")
            response = self._client.get(f"{host}/robots.txt")
            if response.status_code == 200:
                parser.parse(response.text.splitlines())
            else:
                # No readable policy — treat as allowed, but say so in the build log.
                parser.parse(["User-agent: *", "Allow: /"])
            self._parsers[host] = parser
        return self._parsers[host].can_fetch(BROWSER_USER_AGENT, url)


def _fetch_pages() -> dict[str, tuple[str, str, int]]:
    """Fetch every permitted URL once. Returns doc_id -> (html, fetched_at, status)."""
    out: dict[str, tuple[str, str, int]] = {}
    with httpx.Client(
        headers={
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-IN,en;q=0.9",
        },
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:
        robots = _RobotsCache(client)
        for page in SOURCE_PAGES:
            if not robots.allowed(page.url):
                raise LoaderError(
                    f"[{page.doc_id}] robots.txt disallows {page.url}. "
                    f"The corpus cannot be built from a disallowed page."
                )
            fetched_at = _iso(datetime.now(timezone.utc))
            response = client.get(page.url)
            if response.status_code != 200:
                raise LoaderError(
                    f"[{page.doc_id}] {page.url} returned HTTP {response.status_code}. "
                    f"Corpus would be incomplete; previous snapshot kept."
                )
            if "groww.in" not in response.url.host:
                raise LoaderError(
                    f"[{page.doc_id}] redirected off-site to {response.url}. Not permitted."
                )
            out[page.doc_id] = (response.text, fetched_at, response.status_code)
    return out


# --------------------------------------------------------------------------
# manifest helpers
# --------------------------------------------------------------------------


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path) -> str:
    return path.relative_to(PROJECT_ROOT).as_posix()


def _read_manifest() -> dict | None:
    if not MANIFEST_PATH.exists():
        return None
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise LoaderError(f"{_rel(MANIFEST_PATH)} is not valid JSON: {exc}") from exc


def _write_manifest(manifest: dict) -> None:
    tmp = MANIFEST_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    tmp.replace(MANIFEST_PATH)


def _assert_loaded(manifest: dict) -> None:
    missing = [
        row["doc_id"]
        for row in manifest["pages"]
        if not row.get("raw_path") or not (PROJECT_ROOT / row["raw_path"]).exists()
    ]
    if missing:
        raise LoaderError(
            "snapshot exists but has not been extracted to text: "
            f"{', '.join(missing)}. Run: python -m src.loader"
        )


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def _extract_existing(manifest: dict) -> dict:
    """Extract text from the HTML already on disk. No network access."""
    html_by_doc: dict[str, str] = {}
    for row in manifest["pages"]:
        html_path = PROJECT_ROOT / (row.get("raw_html_path") or "")
        if not row.get("raw_html_path") or not html_path.exists():
            raise LoaderError(
                f"missing HTML snapshot for {row['doc_id']}. Run: "
                f"python scripts/fetch_corpus.py --refresh"
            )
        html_by_doc[row["doc_id"]] = html_path.read_text(encoding="utf-8")

    # Extract everything first so a failure leaves the previous corpus intact.
    extracted: dict[str, tuple[str, str]] = {}
    for page in SOURCE_PAGES:
        row = next(r for r in manifest["pages"] if r["doc_id"] == page.doc_id)
        extracted[page.doc_id] = _extract(
            page, html_by_doc[page.doc_id], row["fetched_at"]
        )

    for row in manifest["pages"]:
        page = PAGE_BY_DOC_ID[row["doc_id"]]
        text, extractor = extracted[row["doc_id"]]
        txt_path = RAW_DIR / f"{page.doc_id}.txt"
        txt_path.write_text(text, encoding="utf-8")
        row["raw_path"] = _rel(txt_path)
        row["extractor"] = extractor
        row["content_chars"] = len(text)
        row["html_chars"] = len(html_by_doc[row["doc_id"]])

    manifest["loader"] = "src/loader.py"
    _write_manifest(manifest)
    return manifest


def load_all(refresh: bool = False) -> dict:
    """Load the corpus.

    ``refresh=False`` is fully offline: it reads the existing snapshot, and if
    the HTML is present but not yet extracted to text, extracts from that HTML
    rather than re-fetching (provenance stays with the original fetch).
    """
    ensure_dirs()

    if not refresh:
        manifest = _read_manifest()
        if manifest is None:
            raise LoaderError(
                f"no snapshot at {_rel(MANIFEST_PATH)}. Run: "
                f"python scripts/fetch_corpus.py  then  python -m src.loader"
            )
        if all(
            row.get("raw_path") and (PROJECT_ROOT / row["raw_path"]).exists()
            for row in manifest["pages"]
        ):
            return manifest
        return _extract_existing(manifest)

    return _load_refresh()


def _load_refresh() -> dict:
    """Fetch every page, then extract. Previous snapshot is kept on any failure."""
    fetched = _fetch_pages()

    # Extract everything in memory first: a failure on page 5 must not leave a
    # half-updated corpus on disk (architecture §10).
    texts: dict[str, tuple[str, str]] = {}
    for page in SOURCE_PAGES:
        html, fetched_at, _status = fetched[page.doc_id]
        texts[page.doc_id] = _extract(page, html, fetched_at)

    build_time = datetime.now(timezone.utc)
    rows = []
    for page in SOURCE_PAGES:
        html, fetched_at, status = fetched[page.doc_id]
        text, extractor = texts[page.doc_id]

        html_path = RAW_DIR / f"{page.doc_id}.html"
        txt_path = RAW_DIR / f"{page.doc_id}.txt"
        html_path.write_text(html, encoding="utf-8")
        txt_path.write_text(text, encoding="utf-8")

        rows.append(
            {
                "doc_id": page.doc_id,
                "scheme": page.scheme,
                "amc": AMC_NAME,
                "category": page.category,
                "url": page.url,
                "raw_html_path": _rel(html_path),
                "raw_path": _rel(txt_path),
                "extractor": extractor,
                "fetched_at": fetched_at,
                "http_status": status,
                "content_chars": len(text),
                "html_chars": len(html),
            }
        )

    manifest = {
        "corpus_version": _iso(build_time),
        "fetched_at": build_time.date().isoformat(),
        "amc": AMC_NAME,
        "page_count": len(rows),
        "fetcher": "src/loader.py",
        "pages": rows,
    }
    _write_manifest(manifest)
    return manifest


def load_document(doc_id: str) -> Document:
    """Read one already-loaded document from disk. No network access."""
    manifest = _read_manifest()
    if manifest is None:
        raise LoaderError("no snapshot; run: python -m src.loader --refresh")
    _assert_loaded(manifest)

    row = next((r for r in manifest["pages"] if r["doc_id"] == doc_id), None)
    if row is None:
        raise LoaderError(
            f"unknown doc_id {doc_id!r}; known: {[r['doc_id'] for r in manifest['pages']]}"
        )

    path = PROJECT_ROOT / row["raw_path"]
    if not path.exists():
        raise LoaderError(f"missing extracted text for {doc_id}: {row['raw_path']}")

    return Document(
        doc_id=row["doc_id"],
        scheme=row["scheme"],
        amc=row["amc"],
        url=row["url"],
        text=path.read_text(encoding="utf-8"),
        fetched_at=row["fetched_at"],
        http_status=row["http_status"],
        extractor=row["extractor"],
        raw_path=row["raw_path"],
    )


def iter_documents() -> Iterator[Document]:
    manifest = _read_manifest()
    if manifest is None:
        raise LoaderError("no snapshot; run: python -m src.loader --refresh")
    for row in manifest["pages"]:
        yield load_document(row["doc_id"])


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Stage 1 — load corpus pages to text.")
    parser.add_argument("--refresh", action="store_true", help="re-fetch from groww.in")
    args = parser.parse_args(argv)

    manifest = load_all(refresh=args.refresh)

    print(f"corpus_version : {manifest['corpus_version']}")
    print(f"pages          : {manifest['page_count']}\n")
    print(f"{'doc_id':<22}{'extractor':<14}{'chars':>9}  scheme")
    for row in manifest["pages"]:
        print(
            f"{row['doc_id']:<22}{row['extractor']:<14}"
            f"{row['content_chars']:>9,}  {row['scheme']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
