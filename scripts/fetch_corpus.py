"""Phase 0 — corpus snapshot fetcher.

Minimal by design: fetch the five permitted pages once, save the raw HTML, and
record provenance in ``Data/manifest.json``. Text extraction is Phase 1
(``src/loader.py``), so this script never tries to interpret markup.

Rules enforced here:
  * exactly the URLs frozen in ``src/constants.py`` — no link following
  * one request per URL, spaced out (be a polite client)
  * a non-200, a redirect off groww.in, or a short body aborts the run loudly
  * refuses to overwrite an existing snapshot without ``--refresh``
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Running as a script puts scripts/ on sys.path, not the project root.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import httpx

from src.config import MANIFEST_PATH, PROJECT_ROOT, RAW_DIR, ensure_dirs, settings
from src.constants import AMC_NAME, BROWSER_USER_AGENT, SOURCE_PAGES

REQUEST_TIMEOUT = 30.0
POLITE_DELAY_SECONDS = 1.5
#: Below this the page is a shell/block page rather than real content.
MIN_USEFUL_BYTES = 20_000


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path: Path) -> str:
    return path.relative_to(PROJECT_ROOT).as_posix()


def _existing_manifest() -> dict | None:
    if not MANIFEST_PATH.exists():
        return None
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def fetch_all(refresh: bool = False, force: bool = False) -> dict:
    """Fetch every permitted page and write the manifest. Returns the manifest."""
    ensure_dirs()

    existing = _existing_manifest()
    if existing and not (refresh or settings.allow_refresh or force):
        print(
            "Snapshot already exists at {}".format(_rel(MANIFEST_PATH)),
            file=sys.stderr,
        )
        print(
            "Refusing to overwrite. Re-run with --refresh "
            "(or set ALLOW_REFRESH=true) to re-fetch the corpus.",
            file=sys.stderr,
        )
        return existing

    build_time = _utc_now()
    pages: list[dict] = []

    with httpx.Client(
        headers={
            "User-Agent": BROWSER_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-IN,en;q=0.9",
        },
        timeout=REQUEST_TIMEOUT,
        follow_redirects=True,
    ) as client:
        for index, page in enumerate(SOURCE_PAGES):
            if index:
                time.sleep(POLITE_DELAY_SECONDS)

            print(f"fetching {page.doc_id} -> {page.url}", flush=True)
            fetched_at = _utc_now()
            response = client.get(page.url)

            if response.status_code != 200:
                raise SystemExit(
                    f"FETCH FAILED [{page.doc_id}] {page.url} -> "
                    f"HTTP {response.status_code}. Corpus is incomplete; fix the "
                    f"source or the URL before continuing."
                )
            if "groww.in" not in response.url.host:
                raise SystemExit(
                    f"FETCH FAILED [{page.doc_id}] redirected off-site to "
                    f"{response.url}. Not a permitted source."
                )

            html = response.text
            if len(html) < MIN_USEFUL_BYTES:
                raise SystemExit(
                    f"FETCH FAILED [{page.doc_id}] body is only {len(html)} chars "
                    f"(< {MIN_USEFUL_BYTES}). Likely a JS shell or a block page."
                )

            html_path = RAW_DIR / f"{page.doc_id}.html"
            html_path.write_text(html, encoding="utf-8")

            pages.append(
                {
                    "doc_id": page.doc_id,
                    "scheme": page.scheme,
                    "amc": AMC_NAME,
                    "category": page.category,
                    "url": page.url,
                    "final_url": str(response.url),
                    "raw_html_path": _rel(html_path),
                    "raw_path": None,  # filled by Phase 1 (clean text)
                    "extractor": None,  # filled by Phase 1
                    "fetched_at": _iso(fetched_at),
                    "http_status": response.status_code,
                    "content_chars": len(html),
                }
            )
            print(f"  ok {response.status_code} {len(html):,} chars")

    manifest = {
        "corpus_version": _iso(build_time),
        "fetched_at": build_time.date().isoformat(),
        "amc": AMC_NAME,
        "page_count": len(pages),
        "fetcher": "scripts/fetch_corpus.py",
        "pages": pages,
    }

    tmp_path = MANIFEST_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(MANIFEST_PATH)

    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the 5 permitted Groww pages.")
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="re-fetch even if a snapshot already exists",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="same as --refresh, kept for scripting symmetry",
    )
    args = parser.parse_args(argv)

    manifest = fetch_all(refresh=args.refresh, force=args.force)

    print()
    print(f"corpus_version : {manifest['corpus_version']}")
    print(f"pages          : {len(manifest['pages'])}")
    print(f"manifest       : {_rel(MANIFEST_PATH)}")
    for row in manifest["pages"]:
        print(
            f"  {row['doc_id']:<22} {row['http_status']} "
            f"{row['content_chars']:>8,} chars  {row['fetched_at']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
