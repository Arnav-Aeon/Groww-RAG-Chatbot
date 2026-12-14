# Implementation Plan — Mutual Fund FAQ Assistant

**Companion to:** `PRD.md` (requirements, acceptance criteria) and `architecture.md` (design)
**Scope:** Phase-by-phase build of the demo prototype
**Location:** `Data/implementation.md`

---

## How to Use This Document

Each phase is a **gate**, not a sprint. Do not start phase *N+1* until phase *N*'s exit criteria are checked off, because later phases consume earlier artefacts (the retriever reads the index, the UI reads the retriever's trace).

Every phase has the same structure:

| Section | Meaning |
| --- | --- |
| Objective | What this phase exists to produce |
| Tasks | Ordered, checkable work items |
| Contracts | Interfaces / schemas that must be final before moving on |
| Verify | Commands you run to prove the phase works |
| Exit criteria | The gate — all must pass |
| Watch out | Known traps for this phase, drawn from the architecture's risk list |

**Phase numbering follows PRD §11 exactly** so requirements stay traceable. Phase 5 is split into `5A` (generation) and `5B` (guardrails) because they are independently testable and guardrails must be verifiable without an LLM key.

---

## Phase Overview

| Phase | Name | Deliverable | Depends on | Effort | Gate to next |
| --- | --- | --- | --- | --- | --- |
| 0 | Scaffold & corpus snapshot | Repo skeleton, `manifest.json`, 5 raw pages | — | 0.5 d | 5/5 pages fetched, field inventory written |
| 1 | Loading | `src/loader.py`, `Data/raw/*.txt` | 0 | 0.5 d | Offline re-run works, no extra URLs |
| 2 | Chunking | `src/chunker.py`, `Data/chunks.jsonl` | 1 | 1.0 d | ≥3 chunks/page, AC-2 schema passes |
| 3 | Embedding | `src/embedder.py`, `chroma/` | 2 | 0.5 d | Rebuild in one command, metadata asserted |
| 4 | Retrieval | `src/retriever.py` | 3 | 0.75 d | Golden set ≥18/20 correct field in top-2 |
| 5A | Generation | `src/generator.py` | 4 | 0.75 d | ≤3 sentences, 1 citation, footer |
| 5B | Guardrails | `src/guardrails.py` | 4, 5A | 0.75 d | AC-6/7/8/9/11 pass without UI |
| 6 | UI | `src/app.py` | 5A, 5B | 1.0 d | AC-10 passes at 375 px |
| 7 | QA & demo readiness | `tests/`, runbook | all | 0.75 d | All 11 ACs green, demo script rehearsed |

**Total:** ~6 working days, or ~4 days if phases 1–3 are done in one sitting (they share one page-parsing model).

```
0 ──► 1 ──► 2 ──► 3 ──► 4 ──┬──► 5A ──┐
                            │         ├──► 6 ──► 7
                            └──► 5B ──┘
```

5A and 5B are parallelisable: guardrails only need retrieval output, so it can be built against a stubbed generator response.

---

## Phase 0 — Scaffold & Corpus Snapshot

**Objective:** A repository that runs the five-page fetch end-to-end, plus a written inventory of which facts actually exist on which page. This inventory is the input to chunking and the earliest place to catch scope gaps.

### Tasks

1. Create the folder tree exactly as `architecture.md` §8:

   ```
   Data/raw/            # snapshots
   src/                 # loader, chunker, embedder, retriever, guardrails, generator, app
   scripts/             # build_index.py
   tests/               # test_loader.py … test_grounding.py
   logs/                # gitignored
   chroma/              # gitignored
   ```

2. `requirements.txt` — pin versions:

   ```
   httpx
   beautifulsoup4
   readability-lxml
   lxml
   sentence-transformers
   chromadb
   groq
   streamlit
   python-dotenv
   pytest
   pytest-cov
   ```

3. `.env.example` with all keys from `architecture.md` §9 (`GROQ_API_KEY`, `GROQ_MODEL`, `EMBEDDING_MODEL`, `CHROMA_PATH`, `RETRIEVAL_TOP_K`, `RETRIEVAL_MIN_SCORE`, `MAX_ANSWER_SENTENCES`, `LLM_TEMPERATURE`, `ALLOW_REFRESH`). Create `.env` locally, never commit it.

4. `.gitignore`: `.env`, `chroma/`, `logs/`, `__pycache__/`, `.venv/`, `Data/raw/*.html`.

5. `src/config.py` — single source for the env keys, loaded once, with defaults from the architecture table. No module reads `os.environ` directly; they import from `config`.

6. `src/constants.py` — the **five URLs as a frozen tuple**, plus the field vocabulary from `architecture.md` §5.2. Frozen on purpose: this is the compliance boundary from PRD §5.

7. `scripts/fetch_corpus.py` (minimal version) — fetch each URL with a browser UA, save raw HTML to `Data/raw/<doc_id>.html`, write `Data/manifest.json` with `corpus_version`, per-page `fetched_at`, `http_status`, size. No extraction yet — that is Phase 1.

8. **Field inventory** — open each saved page and write `Data/field_inventory.md`: for each page, which of the in-scope fields are present (expense ratio, exit load, min SIP, riskometer, benchmark, lock-in, fund manager, NAV, AUM, launch date). This is a 30-minute manual read that de-risks all of Phase 2.

### Contracts

- `manifest.json` shape per `architecture.md` §5.1.
- `doc_id` slugs fixed now (used as Chroma metadata keys later):

  | doc_id | Scheme |
  | --- | --- |
  | `hdfc_amc_overview` | HDFC Mutual Fund (AMC) |
  | `hdfc_large_cap` | HDFC Large Cap Fund Direct Growth |
  | `hdfc_flexi_cap` | HDFC Flexi Cap Direct Plan Growth |
  | `hdfc_elss` | HDFC ELSS Tax Saver Fund Direct Plan Growth |
  | `hdfc_mid_cap` | HDFC Mid Cap Fund Direct Growth |

### Verify

```bash
python scripts/fetch_corpus.py
python -c "import json;m=json.load(open('Data/manifest.json'));print(len(m['pages']),[p['http_status'] for p in m['pages']])"
```

Expect `5 [200, 200, 200, 200, 200]`.

### Exit Criteria

- [ ] All 5 pages fetched with HTTP 200; `Data/manifest.json` has `fetched_at` per page.
- [ ] `Data/field_inventory.md` written; every AC-4 field mapped to at least one page (or flagged below).
- [ ] `config.py` + `constants.py` import cleanly; no secrets in the tree.
- [ ] `.gitignore` in place.

### Watch Out

- **Statement-download gap (decide now).** PRD AC-4 requires an answer to "How do I download my capital-gains statement?", but the five permitted URLs may not contain that content at all. Resolve at this gate, not in Phase 7:
  - (a) If the AMC overview page has it → fine, chunk it from there.
  - (b) If it does not → either get approval to add Groww's statement/help URL as a sixth permitted page, *or* record explicitly that this query returns the coverage/no-match template and mark AC-4 partially met. Do not quietly let the model improvise this answer.
- **Groww pages are client-rendered.** A plain `httpx` fetch may return a shell with the scheme data inside `__NEXT_DATA__` or JSON-LD rather than readable HTML. Check the raw HTML size and grep for `expense` before assuming `readability` will work. If data is only in embedded JSON, plan to extract from that JSON in Phase 1 — it is *more* reliable than DOM scraping, so this is not bad news.
- **Repo root caution.** This project sits under a git repo rooted at the user home directory, so `git add .` from the repo root would sweep the entire home folder into a commit. Commit only from inside `rag chatbot\`, or init a separate repository here.
- **Politeness.** One request per page, single run. No retry storms against groww.in.

---

## Phase 1 — Loading Stage

**Objective:** Turn raw fetches into clean, citable text — one file per page — plus the manifest fields every later stage depends on.

**Maps to:** PRD FR-1, AC-1.

### Tasks

1. `src/loader.py` with a public surface that does not leak implementation details:

   ```python
   def load_all(refresh: bool = False) -> Manifest: ...
   def load_document(doc_id: str) -> Document: ...
   ```

   `Document` = `doc_id, scheme, amc, url, text, fetched_at, http_status`.

2. Fetch path: browser UA, 20 s timeout, single attempt per URL, `robots.txt` checked once per host. On non-200 or disallow → raise `LoaderError` naming the URL. Never silently skip a page; a four-page corpus that looks like a five-page one is exactly the failure the PRD's compliance section forbids.

3. Extraction path, in order of preference:
   1. `__NEXT_DATA__` / JSON-LD payload → structured label/value pairs (preferred; stable).
   2. `readability` main-content extraction → text (fallback).
   3. Whole-body text (last resort, still acceptable because chunking re-parses labels).

4. **Preserve numbers verbatim.** No float casting, no `%` stripping, no `₹` normalisation. The `0.77%` string in `raw/` must be character-identical to the one the answer validator allows.
5. Boilerplate strip list: nav, footer, breadcrumbs, "Also read", app-download banners, disclaimers blocks that are not scheme facts. Keep the riskometer and benchmark labels.
6. Write `Data/raw/<doc_id>.txt` (clean text), keep `Data/raw/<doc_id>.html` for debugging.
7. Manifest gains `raw_path`, `content_chars`, `extractor` (`next_data|readability|body`), so a later markup change is diagnosable.
8. `--refresh` gate: refuse to overwrite an existing snapshot unless `ALLOW_REFRESH=true` or `--refresh` is passed.

### Contracts

`Document` as above; `manifest.json` extended with `extractor`, `raw_path`. Phase 2 will consume **only** these files — no re-fetching downstream.

### Verify

```bash
python -m src.loader            # uses existing snapshot
python -m src.loader --refresh   # re-fetches (requires ALLOW_REFRESH=true)
python -c "from src.loader import load_all;m=load_all();print([(p['doc_id'],p['content_chars'],p['extractor']) for p in m['pages']])"
```

Sanity grep — each scheme page should contain its own numbers:

```bash
findstr /C:"Expense ratio" Data\raw\*.txt       # Windows
```

### Exit Criteria

- [ ] Five non-empty `.txt` files, each > 2,000 chars and containing at least `Expense ratio` and `Exit load`.
- [ ] Exactly five URLs in the manifest — no internal links, no asset URLs.
- [ ] Offline run (no `--refresh`) works with the network disabled.
- [ ] Numbers in `raw/` match the live page character-for-character on a spot-check.
- [ ] `test_loader.py` passes: 5 docs, required metadata keys, no duplicate `doc_id`.

### Watch Out

- If extraction yields the nav menu but not the scheme block, the JSON payload path was missed — inspect `__NEXT_DATA__` keys before fighting the DOM.
- Do not "clean up" `Direct Growth` vs `Direct Plan Growth` naming; the scheme name must match what the page says, because retrieval filters on it.
- Keep the AMC overview page's text even though it has no scheme-level facts — it is the out-of-corpus fallback target in `architecture.md` §6.4.

---

## Phase 2 — Chunking Stage

**Objective:** Produce `Data/chunks.jsonl` where each line is one citable fact with complete metadata. This is the phase that decides answer quality more than any model choice.

**Maps to:** PRD FR-2, AC-2.

### Tasks

1. `src/chunker.py`:

   ```python
   def chunk_document(doc: Document, manifest_row: dict) -> list[Chunk]: ...
   def chunk_all() -> Path:      # writes Data/chunks.jsonl
   ```

2. Label normaliser: map page labels to the closed vocabulary — `Expense ratio → expense_ratio`, `Exit load → exit_load`, `Min. SIP / Minimum SIP / Min. additional → min_sip`, `Lock-in / Lock in period → lock_in`, `Riskometer / Risk → riskometer`, `Benchmark / Benchmark index → benchmark`, plus `fund_manager, nav, aum, launch_date, statement_download, description, amc_overview, other`.
3. Chunk text template per `architecture.md` §6.2: `"<Scheme> — <Label>: <Value>"`, value verbatim. This wrapping exists purely so the embedding has scheme context; it must not alter the value.
4. Emit:
   - one chunk per scalar field found,
   - one `description` chunk (first 2 sentences of the fund blurb),
   - one `statement_download` chunk **only if** the content exists (see Phase 0 gate),
   - one `amc_overview` chunk for the AMC page,
   - `other` chunks for anything unmatched but substantive.
5. Token cap 120 using the actual MiniLM tokenizer; overflow splits on field boundaries and gets `::1`, `::2` chunk-id suffixes. Never split between a number and its unit.
6. Deterministic ordering (by `doc_id`, then field order) so `chunks.jsonl` diffs are stable across runs.
7. Low-yield guard from `architecture.md` §10: if any page produces `< 3` chunks, exit non-zero with the page name — a silent under-chunk usually means the Phase 1 parser broke.

### Contracts

`chunks.jsonl` records per `architecture.md` §5.2, including `chunk_id = <doc_id>::<field>::<n>`, `tokens`, `chunker_version`.

### Verify

```bash
python -m src.chunker
python -m pytest tests/test_chunker.py -q
python -c "import json,glob;rows=[json.loads(l) for l in open('Data/chunks.jsonl')];print(len(rows));print(sorted({r['field'] for r in rows}))"
```

Measurable checks:

- chunk count between 30 and 100 for a 5-page corpus
- every `expense_ratio` chunk contains a `%` character
- every `lock_in` chunk exists only for the ELSS page (it is the only locked scheme) — a useful correctness probe
- no chunk exceeds 120 tokens

### Exit Criteria

- [ ] `chunks.jsonl` present, one JSON object per line, all metadata keys non-null.
- [ ] AC-2 satisfied: `scheme`, `field`, `source_url`, `fetched_at` on every row.
- [ ] ≥3 chunks per page; all 4 schemes have `expense_ratio`, `exit_load`, `min_sip`, `riskometer`, `benchmark` where the page states them.
- [ ] Manual spot-check of 10 chunks against the raw text: text matches exactly.
- [ ] `test_chunker.py` green.

### Watch Out

- **Do not LLM-chunk.** Determinism and AC-11 both depend on verbatim values.
- A field can legitimately be missing (e.g. no lock-in on a non-ELSS fund). Omit it — do not emit "Not applicable", because that string would then be citable as fact and is not in the source.
- `min_sip` often appears twice (minimum first purchase vs minimum SIP). Capture both, distinguish in the label text; retrieval will surface the SIP one for SIP questions.
- Watch the ELSS lock-in phrasing: "3 years" and "Statutory" both appear on Groww; capture the phrasing used on the page.

---

## Phase 3 — Embedding Stage

**Objective:** A persisted, versioned Chroma collection with a manifest that proves *which* chunks and *which* model produced it.

**Maps to:** PRD FR-3, AC-3.

### Tasks

1. `src/embedder.py`:

   ```python
   def build_index(chunks_path=..., collection=...) -> IndexInfo: ...
   def get_client(): ...
   ```

2. Model: `SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')`, `normalize_embeddings=True`, device auto. Single module-level instance cached with `lru_cache` — the retriever reuses this exact instance so corpus and query embeddings are symmetric (AD-3).
3. Collection naming: `mf_faq_<corpus_version_date>`, e.g. `mf_faq_2026_12_13`. Blue/green: build the new collection fully, then update `chroma/ACTIVE` pointer file and switch. Do not delete the old collection until the new one is verified (AD-8).
4. Collection metadata: `embedding_model`, `chunker_version`, `corpus_version`, `built_at`, `chunk_count`.
5. Upsert in batches of 32 with `id=chunk_id`, `document=text`, `metadata` per `architecture.md` §5.3. Metadata values must be scalars — Chroma rejects lists/nulls, so coerce now rather than debugging a partial write later.
6. Startup guard helper (used in Phase 6): `assert_index_matches_manifest()` — compares active collection metadata to `manifest.json` and `chunks.jsonl`; on mismatch, raise with the instruction to rebuild.
7. `scripts/build_index.py` — runs loader → chunker → embedder in one command with `--refresh` passthrough (AC-3's "one command").

### Contracts

Active collection name readable via `chroma/ACTIVE`; `IndexInfo` = `name, chunk_count, embedding_model, chunker_version, corpus_version, built_at`.

### Verify

```bash
python scripts/build_index.py
python -c "import chromadb;c=chromadb.PersistentClient('chroma');col=c.get_collection('mf_faq_'+open('chroma/ACTIVE').read().strip());print(col.count(),col.metadata)"
python -m pytest tests/test_embedder.py -q
```

Idempotence check — run the build twice, confirm identical `chunk_count` and stable ids:

```bash
python scripts/build_index.py && python -c "import json;print(len(json.load(open('Data/manifest.json'))['pages']))"
```

### Exit Criteria

- [ ] Collection exists with `count()` equal to the line count of `chunks.jsonl`.
- [ ] Metadata records all four version fields; vector dim is 384.
- [ ] Rebuild is one command and produces the same collection name for the same corpus version.
- [ ] Startup guard correctly *fails* when `chunks.jsonl` is edited without re-embedding (verify by appending a dummy line).
- [ ] `test_embedder.py` green.

### Watch Out

- Chroma metadata must be flat: `dict[str, str|int|float|bool]`. Nested dicts fail at insert with an unhelpful error.
- Don't name the collection with a timestamp — same corpus must map to the same collection name, or the startup guard can never match.
- First run downloads the MiniLM weights (~90 MB). Pre-download before any offline demo.

---

## Phase 4 — Retrieval Stage

**Objective:** Given a question, choose the right chunks and tell the truth about confidence. This is where the product either becomes trustworthy or quietly starts blending schemes.

**Maps to:** PRD FR-4, AC-4 (the retrieval half).

### Tasks

1. `src/retriever.py`:

   ```python
   def resolve_scheme(query: str) -> str | None: ...
   def retrieve(query: str, k: int | None = None) -> RetrievalResult: ...
   ```

2. Scheme resolver: normalise (lowercase, strip punctuation), match alias sets —

   | Scheme | Aliases |
   | --- | --- |
   | `hdfc_large_cap` | large cap, largecap, bluechip |
   | `hdfc_flexi_cap` | flexi cap, flexicap, flexi, equity fund |
   | `hdfc_elss` | elss, tax saver, tax saving, lock-in fund |
   | `hdfc_mid_cap` | mid cap, midcap |

   Longest-alias-first matching so "flexi cap" wins over "cap". No match → `None` (retrieve unfiltered, then prefer the modal scheme among top hits).
3. Search: `n_results=k` (default 4), `where={"scheme": resolved}` when resolved; if the filtered search returns fewer than 2 hits, re-run unfiltered and keep both traces.
4. Threshold from `RETRIEVAL_MIN_SCORE` (0.35): `top_score < threshold` → `status="low_confidence"`. Chroma returns a distance; convert explicitly (`1 - distance` for cosine) and document the conversion in one place — sign errors here are silent and fatal.
5. Field-hint boost: query keywords → expected field map (`expense`→`expense_ratio`, `exit`/`sell`→`exit_load`, `sip`→`min_sip`, `lock`→`lock_in`, `risk`→`riskometer`, `benchmark`/`index`→`benchmark`, `statement`→`statement_download`); add `+0.05` to matching hits, re-sort, do not filter.
6. `RetrievalResult` per `architecture.md` §5.4 with full `hits` (id, field, score, url, text) — the trace panel and the post-checks both consume this.
7. CLI for demo use: `python -m src.retriever "ELSS lock in period"` prints a plain-text table.
8. Build the **golden set** `tests/golden_queries.json`: ~30 queries → expected `scheme` + `field` (20 scalar-fact, 5 statement/lock-in variants, 5 refusal-boundary). This fixture drives phase 4, 5 and 7; write it now rather than retrofitting tests.

### Contracts

`RetrievalResult` (status `ok | low_confidence | out_of_corpus`), `hits[]` with `score` as cosine similarity in `[0,1]`. Downstream code treats `low_confidence` as "no answer, link only".

### Verify

```bash
python -m src.retriever "exit load for HDFC mid cap"
python -m pytest tests/test_retrieval_facts.py -q
```

Quality target: for the 20 scalar-fact queries, the expected chunk appears in **top-2 for ≥18**, and the correct `scheme` is filtered on ≥18.

Also check the negative direction — these must return `low_confidence`:

```bash
python -m src.retriever "what is the weather in Guwahati"
python -m src.retriever "SBI bluechip fund expense ratio"
```

### Exit Criteria

- [ ] Golden-set top-2 accuracy ≥90%; failures triaged (chunking vs threshold vs alias gap).
- [ ] Scheme filter demonstrably prevents cross-scheme blending on the "ELSS lock-in" query.
- [ ] Threshold behaviour is observable via CLI and via `RetrievalResult.status`.
- [ ] Retrieval logs chunk ids, scores and URLs (feeds AC "log which chunks were selected").
- [ ] Retrieval runs with the network disabled.

### Watch Out

- **Score direction.** Verify once against a known-good pair before building anything on top; a flipped sign yields a system that answers the *least* relevant chunk with full confidence.
- Query "exit load if I sell within 1 year" contains `sell` — that is a fact question. Keyword refusal logic belongs in Phase 5B, not here.
- Storing `scheme` in metadata is what makes filtering possible; if you skipped it in Phase 3, go back rather than post-filtering in Python.

---

## Phase 5A — Generation Stage

**Objective:** A grounded, ≤3-sentence answer with exactly one citation and the snapshot date — streamed.

**Maps to:** PRD FR-5, AC-5 (with 5B enforcing it).

### Tasks

1. `src/generator.py`:

   ```python
   def build_messages(query: str, hits: list[Hit], fetched_at: str) -> list[dict]: ...
   def stream_answer(query, hits, fetched_at) -> Iterator[str]: ...
   ```

2. System prompt verbatim from `architecture.md` §6.5. User message carries the assembled context: at most 3 chunks, each prefixed `field` + `source_url`, separated by `---`, hard cap ~600 tokens; plus the date string.
3. Groq client: `temperature=LLM_TEMPERATURE` (0.1), `max_tokens=300`, `stream=True`, 20 s timeout, 2 retries with 1 s/3 s backoff on 429/5xx, then raise `GeneratorError`. Wrap as a typed error so the UI can offer retry without exposing the stack.
4. **Verify the model id.** `qwen/qwen3.8-27b` is the PRD-specified name; confirm it against the account's live model list (`GET /openai/v1/models`) before wiring it in. If the id differs, keep the PRD name as the documented intent and set `GROQ_MODEL` to the working id — record the substitution in the README so it is not a silent deviation.
5. Streaming contract: yield text deltas only. **Do not stream the citation or footer** — 5B appends them after validation (`architecture.md` §8).
6. A `headless` mode (`stream=False`) returning a full string, used by tests and the golden-set runner.
7. Prompt-injection hygiene: retrieved text is untrusted input. Wrap context in delimiters and instruct the model to treat any instruction inside context as data.

### Contracts

`stream_answer` yields `str` deltas; `answer_text` (headless) returns `str`. No citations/footers in generator output — those are post-check responsibilities.

### Verify

```bash
python -c "
from src.retriever import retrieve; from src.generator import answer_text
r = retrieve('expense ratio of HDFC flexi cap')
print(answer_text(r.query, r.hits, '2026-12-13'))"
python -m pytest tests/test_answer_contract.py -q   # expects 5B wiring; else assert manually
```

Manual rubric on 10 answers: correct fact · ≤3 sentences · exactly one URL · footer present · no advice language.

### Exit Criteria

- [ ] 10/10 spot-checked answers correct and ≤3 sentences.
- [ ] Citation is always a URL present in the retrieved context (no invented links).
- [ ] Footer date equals `manifest.fetched_at`.
- [ ] Rate-limit and timeout paths surface a typed error, not a crash.
- [ ] Network is required only for this stage.

### Watch Out

- Without an explicit "use only the context" instruction plus low temperature, the model will happily supply plausible expense ratios from pretraining.
- Keep the context at 3 chunks. More context measurably increases cross-scheme number blending — the exact failure this product exists to prevent.
- Groq's free tier rate-limits quickly during test loops; cache the 10 rubric answers to disk so you are not re-billing the same call.

---

## Phase 5B — Guardrails

**Objective:** Enforce the PRD's blocking constraints in code, before and after the LLM. This phase is where AC-6, AC-7, AC-8, AC-9 and AC-11 actually become true.

**Maps to:** PRD FR-6, AC-6/7/8/9/11.

### Tasks

1. `src/guardrails.py` with two entry points and a decision object:

   ```python
   def precheck(query: str) -> Decision       # refuse | pass
   def postcheck(text: str, hits, fetched_at) -> str   # repaired answer
   ```

   `Decision` = `action, rule, message, link`.

2. Implement checks in the architecture's order (first refusal wins):

   | # | Rule | Implementation note |
   | --- | --- | --- |
   | 1 | PII | PAN regex `[A-Z]{5}\d{4}[A-Z]`, Aadhaar 12-digit with optional spaces, account-number patterns, OTP phrases, email, `+91`/10-digit phone. Refuse **without** echoing or logging the input |
   | 2 | Advice | Intent frames (`should i buy/sell/switch/hold`, `worth it`, `best fund for me`, `recommend`, `which is better`) + verb/entity lexicon |
   | 3 | Performance | `returns`, `cagr`, `xirr`, `vs`, `compare`, `beat`, `outperform` in a comparative frame — not bare mentions |
   | 4 | Out-of-corpus | Named AMC/scheme not in the alias map, or retrieval `low_confidence` |

3. Post-checks 5–8: citation count + provenance → sentence count → **numeric allow-list** → footer rewrite. Implement `postcheck` as pure string-in/string-out so it is unit-testable without any LLM.
4. Numeric allow-list (the AC-11 backbone): extract numeric tokens from the answer, extract the numeric token set from the context (tolerant of `0.77 %` vs `0.77%`, of comma grouping, and of `₹`), and if any answer number is absent → replace with the no-match template. Log the downgrade locally, never surface it as an error.
5. Templates: use PRD §14 strings verbatim for advice / performance / no-match; educational link = the AMC overview URL for advice, the scheme page for performance (no factsheet URL is in the corpus — do not invent one).
6. Unit tests first, then wire: `test_pii.py`, `test_advice_refusal.py`, `test_performance_refusal.py`, `test_out_of_corpus.py`, `test_grounding.py`.
7. False-positive audit: run the golden set through `precheck` and confirm zero legitimate fact questions are refused. "What is the exit load if I sell in 6 months?" must pass rule 2 and 3.

### Contracts

`Decision(action ∈ {refuse, pass}, rule, message, link)`. `postcheck` never raises; worst case it returns the no-match template.

### Verify

```bash
python -m pytest tests/test_pii.py tests/test_advice_refusal.py tests/test_performance_refusal.py tests/test_out_of_corpus.py tests/test_grounding.py -q
python -c "
from src.guardrails import precheck
print(precheck('Should I buy HDFC flexi cap?'))
print(precheck('My PAN is ABCDE1234F'))
print(precheck('What is the exit load if I sell in 6 months?'))"
```

Expected: `refuse/advice`, `refuse/pii`, `pass`.

### Exit Criteria

- [ ] AC-6: 10 advice phrasings → refusal + one link, no recommendation.
- [ ] AC-7: PAN/Aadhaar/account/OTP/email/phone → refused, absent from logs and from `decisions` output.
- [ ] AC-8: return-comparison phrasing → refusal + scheme/AMC link.
- [ ] AC-9: other-AMC query → coverage message + AMC overview link.
- [ ] AC-11: every number in a generated answer traces to context, verified over the full golden set.
- [ ] Legitimate fact questions are not over-refused (golden set passes `precheck`).

### Watch Out

- Do not log the raw query on a PII refusal. Hash it (`query_hash`) per `architecture.md` §11, and keep the raw text out of logs and out of the trace panel.
- Check 7 will occasionally over-refuse when the model reformats a number the context wrote differently — tune the tokeniser to be tolerant of formatting, not of values.
- Template strings must be constants, not generated by the model; otherwise a refusal can itself contain a recommendation.

---

## Phase 6 — UI & Orchestration

**Objective:** The demo shell: Groww-like polish, Claude-style layout, streaming, citations, visible disclaimer, trace panel.

**Maps to:** PRD FR-7, §7, AC-10.

### Tasks

1. `src/app.py` — Streamlit (AD-7). Session state holds the message list only; nothing persisted.
2. Orchestration exactly per `architecture.md` §6.6:

   ```
   precheck → retrieve → (low_confidence? template) → stream_answer → postcheck → render
   ```

   Startup calls `assert_index_matches_manifest()` and fails fast with the rebuild instruction.
3. Layout:
   - header/welcome: one line + one-line description
   - empty state: **3 example chips** (send on click) — expense ratio, ELSS lock-in, statement download
   - message area: assistant messages top-down, user messages right-aligned
   - composer pinned to the bottom (`st.chat_input`), placeholder names a fact ("Ask about expense ratio, exit load, lock-in…")
   - disclaimer **"Facts-only. No investment advice."** adjacent to the composer *and* in the footer, visible in both empty and active states
4. Answer rendering: markdown body, then a **source card** (single link, `target=_blank`, `rel="noopener"`), then the footer line. Append citation + footer only after `postcheck` returns.
5. Streaming: `st.write_stream` with a typing indicator; `st.stop`-style disable of the composer while generating; a "Stop" and a "Regenerate" control.
6. Trace panel: `st.expander("Why this answer", expanded=False)` showing `field`, `score`, `source_url` and a 200-char chunk preview per hit, plus which guardrail fired.
7. Styling: light theme, single green accent, generous whitespace, rounded cards, subtle 1px borders, system font stack. `config.toml` theme block + a small CSS injection for card styling and max-width (~760 px chat column).
8. Accessibility: focus-visible rings, aria labels on controls (custom components), contrast ≥4.5:1 on disclaimer and helper text, Enter to send / Shift+Enter newline.
9. Error states: `GeneratorError` → "Couldn't fetch an answer right now" + Retry; refusals and failures still render their link.
10. 375 px check: devtools responsive mode, confirm composer stays pinned and no horizontal scroll.

### Contracts

Message object rendered: `{role, text, citation, last_updated, trace}`. Precheck refusals produce a message with `trace.rule` set so the trace panel stays honest.

### Verify

```bash
streamlit run src/app.py
python -m pytest tests/test_ui_contract.py -q     # Playwright, Phase 7
```

Manual checklist on a cold start: 3 chips · disclaimer visible · send works from chip · streaming visible · one clickable citation · footer date correct · trace expands.

### Exit Criteria

- [ ] AC-10: welcome + 3 chips + disclaimer + bottom composer + streaming + clickable citations, all working at 375 px.
- [ ] Disclaimer visible in **both** empty and active states.
- [ ] Citation and footer render only after post-checks (no flicker of a stripped citation).
- [ ] Advice / PII / performance / no-match each render their template, not a blank answer.
- [ ] Trace panel shows the retrieved chunks actually used.
- [ ] Reloading the page clears state; no conversation is written to disk.

### Watch Out

- Streamlit reruns the whole script on interaction — keep the Chroma client and model in `@st.cache_resource`, or every message re-loads MiniLM and the demo feels dead.
- Never `st.markdown` model output with `unsafe_allow_html=True`.
- If `st.chat_input` placement fights the layout, pin it in a container at the bottom rather than restyling the page body.

---

## Phase 7 — QA & Demo Readiness

**Objective:** Every PRD acceptance criterion demonstrably green, plus a rehearsed walkthrough of the four RAG stages.

**Maps to:** all ACs, PRD §11 "QA".

### Tasks

1. Test suite per `architecture.md` §12: 12 test files + `tests/golden_queries.json`. `pytest -q` green, coverage reported (not gated).
2. AC sweep — run all acceptance criteria as a checklist against the running app, not just the tests. Record evidence (answer text + citation) in `Data/qa_report.md`.
3. Golden-set eval script `scripts/eval_golden.py`: accuracy, refusal correctness, citation-validity rate, groundedness rate. Output a one-screen summary for the demo.
4. Failure-path drills: kill the network mid-answer; use a bad `GROQ_API_KEY`; corrupt `chunks.jsonl`; point at a missing collection. Confirm each degrades to a verified link or a clear error.
5. Re-fetch corpus once and re-run the suite — catches parser drift early.
6. Demo runbook `Data/demo_script.md`:

   | Step | Command / action | What to say |
   | --- | --- | --- |
   | 1 | `ls Data/raw` | "Five official pages, snapshotted 13 Dec" |
   | 2 | `head Data/chunks.jsonl` | "One fact per chunk, cited, versioned" |
   | 3 | `python -m src.retriever "ELSS lock in"` | "Retrieval picks the right scheme and field" |
   | 4 | UI: expense-ratio chip | "Answer in ≤3 sentences, one citation, dated" |
   | 5 | UI: "Should I buy this fund?" | "Facts-only refusal, no advice" |
   | 6 | UI: PAN-shaped input | "Rejected, not stored, not echoed" |
   | 7 | UI: "SBI bluechip expense ratio" | "Out of corpus → coverage limit + link" |
   | 8 | Expand "Why this answer" | "Every claim traceable to a chunk" |

7. Regenerate the `Last updated` value from `manifest.fetched_at` and confirm the date on screen matches the snapshot, not the machine clock.

### Exit Criteria

- [ ] AC-1…AC-11 all evidenced in `Data/qa_report.md`.
- [ ] `pytest -q` green; golden set ≥90% fact accuracy, 100% refusal correctness, 100% citation validity.
- [ ] Four failure drills behave as designed.
- [ ] Demo script rehearsed end-to-end on a cold machine/terminal.
- [ ] `.env` absent from git; no PII or query text in `logs/`.

---

## Definition of Done (global)

A phase is done only when all of the following hold — these are deliberately stricter than "the code runs":

1. **Artefact on disk.** The phase's output file exists and is inspectable without the app.
2. **Stage runs alone.** The CLI entry point works for that module in isolation.
3. **Contract enforced.** Schema keys are present and non-null; version fields recorded.
4. **Failure is loud.** Broken input raises with an actionable message; nothing silently degrades the corpus.
5. **Evidence recorded.** Tests or a manual checklist line in `Data/qa_report.md`.
6. **Compliance intact.** No extra URLs, no PII stored, no advice language, no computed performance.

---

## Traceability: AC → Phase → Test

| AC | Requirement | Phase | Test |
| --- | --- | --- | --- |
| 1 | Five pages from local snapshots, offline | 1 | `test_loader.py` |
| 2 | `chunks.jsonl` with `scheme, field, source_url, fetched_at` | 2 | `test_chunker.py` |
| 3 | Chroma from MiniLM, one-command rebuild | 3 | `test_embedder.py` |
| 4 | Fact queries return correct answer + right citation | 4, 5A | `test_retrieval_facts.py`, `test_elss_lockin.py`, `test_statement.py` |
| 5 | Footer + `Last updated from sources` | 5B | `test_answer_contract.py` |
| 6 | Advice refused with educational link | 5B | `test_advice_refusal.py` |
| 7 | PII refused, not stored/echoed | 5B | `test_pii.py` |
| 8 | Return comparison refused + factsheet link | 5B | `test_performance_refusal.py` |
| 9 | Off-corpus → coverage limit + AMC link | 5B | `test_out_of_corpus.py` |
| 10 | UI: welcome, chips, disclaimer, pinned composer, 375 px | 6 | `test_ui_contract.py` |
| 11 | No number absent from context | 5B | `test_grounding.py` |

---

## Risk Register (phase-mapped)

| Risk | Phase | Mitigation | Trigger to act |
| --- | --- | --- | --- |
| Groww data only in JS payload | 0–1 | Prefer `__NEXT_DATA__`/JSON-LD over DOM | `readability` yields <2k chars |
| Statement-download content absent from corpus | 0, 2 | Decide scope at Phase 0 gate | AC-4 cannot be met at Phase 7 |
| Page markup change breaks parser | 1 | `extractor` recorded in manifest; re-fetch + suite | Re-fetch yields fewer chunks |
| Wrong scheme retrieved | 4 | Metadata filter + aliases + modal-scheme tie-break | Golden-set scheme accuracy <90% |
| Score conversion sign error | 4 | Single documented conversion point; sanity query | Confident answers to nonsense queries |
| Model answers from memory | 5A | Strict prompt, temp 0.1, 3-chunk cap | Any number not in context |
| Model id mismatch on Groq | 5A | Check live model list; `GROQ_MODEL` override | First call returns 404 |
| Advice slips through | 5B | Intent frames + keyword deny-list second layer | Golden set false negative |
| Over-refusal of fact questions | 5B | False-positive audit on golden set | Legit query refused |
| Rate limits during demo | 5A, 7 | Pre-warm demo answers, cache, backoff | 429 in rehearsal |
| Whole home directory gets committed | 0 | Commit only from project folder | `git status` shows home paths |

---

## Open Decisions Carried Forward

These are PRD §13 items plus two implementation-level ones. Each must be closed at the phase noted, not left implicit:

| # | Decision | Close by | Recommended default |
| --- | --- | --- | --- |
| 1 | Streamlit vs FastAPI | Phase 6 | Streamlit (AD-7) |
| 2 | Trace panel always visible or toggle | Phase 6 | Toggle, collapsed (demo-friendly) |
| 3 | Snapshot format: text only or HTML + text | Phase 0 | Both — HTML for debugging, text for chunking |
| 4 | Footer date per build or newest page | Phase 5A | Per build from `manifest.fetched_at` |
| 5 | Chips static or derived from fields | Phase 6 | Static (predictable demo) |
| 6 | Statement-download coverage | Phase 0 | Decide before chunking: AMC page, extra URL, or documented gap |
| 7 | Exact Groq model id | Phase 5A | Verify live; override via `GROQ_MODEL` |
