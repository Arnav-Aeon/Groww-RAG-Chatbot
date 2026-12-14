# Technical Architecture — Mutual Fund FAQ Assistant

**Companion to:** `PRD.md`
**Scope:** Demo / working prototype (single-machine, local-first)
**Stack:** Python 3.11 · sentence-transformers (all-MiniLM-L6-v2) · ChromaDB · Groq API (`qwen/qwen3.8-27b`) · Streamlit or FastAPI + static front end

---

## 1. Design Intent

The PRD makes one architectural demand that drives everything else: **each RAG stage must be explicit, separately implemented, and individually observable**. So this is not a framework-wrapped pipeline — it is five small, named modules with files on disk between them.

Three properties follow:

1. **Stage boundaries are file boundaries.** Loading writes raw snapshots, chunking writes `chunks.jsonl`, embedding writes a Chroma collection. You can inspect the artefact of any stage without running the app.
2. **The demo runs offline except for the LLM call.** Corpus is a local snapshot with a fetch date, so `Last updated from sources:` is a real, checkable value.
3. **Guardrails are a layer, not a prompt hope.** Advice / PII / performance refusals are enforced in code before and after the LLM, because the PRD's constraints are blocking acceptance criteria.

**Explicitly out of scope:** multi-tenant serving, auth, chat persistence, distributed indexing, caching infrastructure, model fine-tuning.

---

## 2. System Context

```
        ┌──────────────┐
        │   Browser    │  (chat UI)
        └──────┬───────┘
               │ HTTPS / localhost
        ┌──────▼───────────────────────────────┐
        │  App process (Python)                │
        │  UI · guardrails · retrieve · generate│
        └───┬──────────┬───────────┬───────────┘
            │          │           │
     local files   ChromaDB    Groq API
   (raw, chunks)  (on disk)   (generation only)
            ▲
            │ one-time, manual
   ┌────────┴─────────┐
   │ groww.in (5 URLs) │  official public pages
   └──────────────────┘
```

The only runtime network dependency is Groq. Ingestion is an explicit, manual build step (`--refresh`), never triggered by a user request — that keeps the demo deterministic and keeps us inside the PRD's "these five pages only" rule.

---

## 3. Container / Deployment View

Single process, single machine.

| Component | Process | Persistence |
| --- | --- | --- |
| UI | Same process (Streamlit) or separate static client (FastAPI mode) | none |
| Orchestrator (`app.py`) | Same | none |
| ChromaDB | Embedded (`PersistentClient`) | `chroma/` directory |
| Embedding model | In-process via sentence-transformers | weights cached in `~/.cache` |
| Corpus snapshots | Files | `Data/raw/` |
| Chunks | File | `Data/chunks.jsonl` |
| Manifest | File | `Data/manifest.json` |

No container required for the demo; a `Dockerfile` is optional and would just bake `Data/` + `chroma/` into the image and read `GROQ_API_KEY` from env at run time.

---

## 4. Component Architecture

```
                         ┌──────────────────────────┐
   user query ──────────►│  guardrails.py           │
                         │  §7 pre-checks           │
                         └────┬───────────────┬─────┘
                     refuse   │               │ pass
                    ┌─────────▼──┐            ▼
                    │ refusal    │   ┌────────────────────┐
                    │ templates  │   │  retriever.py      │◄── chroma/
                    └────────────┘   │  scheme resolve    │
                                     │  top-k + threshold │
                                     └────────┬───────────┘
                                              │ hits (or miss)
                                              ▼
                                     ┌────────────────────┐
                                     │  generator.py      │──► Groq API
                                     │  prompt + call     │
                                     └────────┬───────────┘
                                              ▼
                                     ┌────────────────────┐
                                     │  guardrails.py     │
                                     │  §7 post-checks    │
                                     └────────┬───────────┘
                                              ▼
                                        answer + 1 citation
                                        + Last updated
                                              │
                                     ┌────────▼───────────┐
                                     │  app.py render     │
                                     │  (§8 UI contract)  │
                                     └────────────────────┘
```

### 4.1 Module responsibilities

| Module | Responsibility | Depends on | Artefact |
| --- | --- | --- | --- |
| `src/loader.py` | Fetch the 5 URLs, strip chrome/boilerplate, persist text + metadata | `httpx`, `beautifulsoup4`, `readability` | `Data/raw/*.txt`, `Data/manifest.json` |
| `src/chunker.py` | Field-aware chunking, metadata attachment | `loader` output | `Data/chunks.jsonl` |
| `src/embedder.py` | Embed chunks, upsert into Chroma | `chunker` output, sentence-transformers | `chroma/` |
| `src/retriever.py` | Embed query, scheme resolution, top-k, threshold, trace | `embedder` model, Chroma | in-memory `RetrievalResult` |
| `src/guardrails.py` | Intent classification, PII, performance, out-of-corpus, post-validation | regex + rules (+ optional LLM classify) | `Decision` |
| `src/generator.py` | Prompt assembly, Groq call, streaming, retries | `GROQ_API_KEY` | text stream |
| `src/app.py` | UI, session state, stage orchestration, trace panel | all above | — |
| `scripts/build_index.py` | Runs stages 1→3 end-to-end | loader, chunker, embedder | all artefacts |

Rule of thumb used throughout: a module never reaches backwards (retriever does not call the chunker; it reads the index). This is what makes each stage runnable alone.

---

## 5. Data Contracts

### 5.1 `manifest.json` — corpus manifest

```json
{
  "corpus_version": "2026-12-13T10:05:00Z",
  "fetched_at": "2026-12-13",
  "pages": [
    {
      "doc_id": "hdfc_flexi_cap",
      "scheme": "HDFC Flexi Cap Direct Plan Growth",
      "amc": "HDFC Mutual Fund",
      "category": "Flexi Cap",
      "url": "https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
      "raw_path": "Data/raw/hdfc_flexi_cap.txt",
      "fetched_at": "2026-12-13T10:04:12Z",
      "http_status": 200,
      "content_chars": 18422
    }
  ]
}
```

`fetched_at` here is the single source of truth for the `Last updated from sources:` footer — the UI never invents a date.

### 5.2 `chunks.jsonl` — one JSON object per line

```json
{"chunk_id":"hdfc_flexi_cap::expense_ratio::0",
 "doc_id":"hdfc_flexi_cap",
 "amc":"HDFC Mutual Fund",
 "scheme":"HDFC Flexi Cap Direct Plan Growth",
 "field":"expense_ratio",
 "text":"Expense ratio: 0.77% for the Direct plan.",
 "source_url":"https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth",
 "fetched_at":"2026-12-13",
 "tokens":14,
 "chunker_version":"v1"}
```

`field` is drawn from a closed vocabulary so retrieval can filter and so QA can enumerate what is answerable:

`description`, `expense_ratio`, `exit_load`, `min_sip`, `min_investment`, `lock_in`, `riskometer`, `benchmark`, `fund_manager`, `nav`, `aum`, `launch_date`, `statement_download`, `amc_overview`, `other`.

### 5.3 Chroma record

| Chroma field | Value |
| --- | --- |
| `id` | `chunk_id` |
| `embedding` | 384-d vector from all-MiniLM-L6-v2 |
| `document` | `text` |
| `metadata` | `doc_id, scheme, field, source_url, fetched_at, category` |

Metadata is duplicated deliberately: filtering by `scheme` at query time avoids the classic failure where "ELSS lock-in" retrieves the Large Cap page because the sentence structure is similar. Collection name embeds the corpus version (`mf_faq_2026_12_13`) so rebuilds are atomic — build the new collection, then swap the alias.

### 5.4 Retrieval result

```json
{
  "query": "ELSS lock in period",
  "resolved_scheme": "HDFC ELSS Tax Saver Fund Direct Plan Growth",
  "hits": [
    {"chunk_id":"...","field":"lock_in","score":0.82,
     "source_url":"...","text":"..."}
  ],
  "top_score": 0.82,
  "status": "ok"
}
```

`status ∈ {ok, low_confidence, out_of_corpus}` drives the fallback path below.

---

## 6. Stage Specifications

### 6.1 Loading

- Input: the 5 URLs hard-coded from PRD §5 (a constant list, not a config users can edit — that is the compliance boundary).
- Fetch with a normal browser UA, 1 request per URL, no link following. `robots.txt` checked; on disallow or non-200, abort with a clear error rather than silently degrading the corpus.
- Extraction: strip nav/footer/ads, keep the scheme-detail block. Preserve the original number formatting (`0.77%`, `₹500`) — never normalise numbers, since PRD AC-11 requires every answer number to trace back to the source text.
- Output: `Data/raw/<doc_id>.txt` + `manifest.json`.
- Idempotent: re-running overwrites with a new `corpus_version`; old collection stays until the new index succeeds.

### 6.2 Chunking

Field-aware, deterministic, no LLM in the loop:

1. Parse the page's label/value pairs (`Expense ratio`, `Exit load`, `Min. SIP`, `Lock-in`, `Riskometer`, `Benchmark`, …).
2. Emit one chunk per field: `"<Label>: <value>"` verbatim, wrapped only with the scheme name for embeddability (`HDFC ELSS Tax Saver Fund Direct Plan Growth — Lock-in: 3 years`).
3. Emit one `description` chunk (first ~2 sentences of the fund blurb) and one `statement_download` chunk from the AMC/support page.
4. Cap at 120 tokens; overflow splits on field boundaries, never mid-number.
5. Anything unmatched → an `other` chunk, still chunked, still cited.

Why field-aware over fixed-window: the question space is a closed set of scalar facts. A 512-token window would bury "0.77%" inside prose and invite the retriever to return the whole page. One fact per chunk makes retrieval precise and makes citation unambiguous.

### 6.3 Embedding

- `all-MiniLM-L6-v2`, 384-d, `normalize_embeddings=True`, device auto (CUDA if present, else CPU).
- Batch of 32; full corpus is well under 100 chunks, so index build is seconds.
- Write `embedding_model`, `chunker_version`, `corpus_version` into the Chroma collection metadata; the app asserts these on startup and refuses to serve a mismatched index (cheap guard against the classic "rebuilt chunks, forgot to re-embed" bug).
- Deterministic: same chunks → same vectors, so index diffs are meaningful.

### 6.4 Retrieval

Order of operations:

1. **Scheme resolution** — normalise the query, match against aliases per scheme (`flexi` → flexi cap, `equity fund` → flexi cap, `elss`/`tax saver` → ELSS, `mid` → mid cap, `large` → large cap). Ambiguous or absent → no filter, retrieve across all, prefer the scheme that appears in top hits.
2. **Query embedding** with the same model instance (no second model, no query prefix tricks — symmetric corpus/query embedding keeps scores comparable).
3. **Search** `n_results=4`, `where={"scheme": resolved}` when resolved.
4. **Threshold** — cosine similarity floor `0.35` (`RETRIEVAL_MIN_SCORE`). Below floor → `low_confidence`.
5. **Field hints** — if the query contains `exit load`/`lock-in`/`expense`, boost chunks whose `field` matches (score +0.05) rather than filtering, so a correct answer buried in `other` still surfaces.
6. **Trace emission** — every hit, score, and URL goes to the UI trace panel.

`low_confidence` and `out_of_corpus` never reach the LLM. They render the PRD §14 no-match template with the AMC overview link — cheaper, and impossible to hallucinate from.

### 6.5 Generation

System prompt contract (verbatim intent, enforced again in post-checks):

```
You answer questions about HDFC Mutual Fund schemes using ONLY the provided context
from official Groww pages.

Rules:
- Maximum 3 sentences.
- Include exactly one source link, taken from the context. Do not invent URLs.
- End with a new line: "Last updated from sources: <DATE>" using the supplied date.
- Use only numbers that appear in the context. Do not calculate, compare, or predict returns.
- No advice, no recommendations, no suitability opinions.
- If the context does not answer the question, say so plainly and cite the page you were given.
```

Call parameters: `temperature=0.1`, `max_tokens=300`, streaming on, single retry on 429/5xx with backoff (1s, 3s), then a typed failure surfaced to the UI.

Context assembly: at most 3 chunks, each prefixed with `source_url` and `field`, separated by `---`, hard cap ~600 tokens. More chunks measurably increases the chance of the model blending two schemes' numbers — the exact failure mode this product exists to avoid.

### 6.6 Orchestration sequence

```
POST /chat (or Streamlit submit)
  ├─ guardrails.pre()      → refuse? → template answer, done
  ├─ retriever.retrieve()  → low_confidence? → no-match template, done
  ├─ generator.stream()    → tokens to UI
  ├─ guardrails.post()     → repair or downgrade
  └─ render(answer, citation, last_updated, trace)
```

---

## 7. Guardrail Design

Ordered cheapest-first; first refusal wins.

| # | Check | Method | Action |
| --- | --- | --- | --- |
| 1 | PII | Regex for PAN (`[A-Z]{5}\d{4}[A-Z]`), Aadhaar (12-digit + Verhoeff-plausible), account-number patterns, OTP phrases, email, phone (`+91`/10-digit) | Refuse, do **not** log or echo the input; increment a local counter only |
| 2 | Advice | Intent rules over a verb/entity lexicon (`should i buy/sell/switch/hold`, `worth it`, `best fund for me`, `recommend`) + optional zero-shot classify | Refusal template + educational link |
| 3 | Performance | `returns`, `cagr`, `xirr`, `compare`, `vs`, `beat`, `outperform` in a comparative frame | Performance refusal + factsheet link (no factsheet in corpus → AMC overview link) |
| 4 | Out-of-corpus | Scheme/AMC resolver returns nothing and named entity isn't HDFC in-scope | Coverage-limit message + AMC overview link |
| 5 | Post: citation | Count URLs in output; must be exactly 1 and must be in the retrieved context's URL set | If 0 → append top hit URL; if >1 or foreign → strip all, append top hit URL |
| 6 | Post: length | Sentence split; >3 → truncate at sentence 3 | Truncate, keep citation |
| 7 | Post: numbers | Extract numerics from output; each must appear in retrieved context text | On miss → replace answer with no-match template (never ship an unsourced number) |
| 8 | Post: footer | Ensure `Last updated from sources: <date>` present and equals `manifest.fetched_at` | Rewrite footer |

Check 7 is the load-bearing one for PRD AC-11. It is a strict allow-list, deliberately tolerant of formatting (`0.77%` vs `0.77 %`) but intolerant of computed values, which is exactly what the PRD forbids.

False-positive management: checks 2 and 3 use rules over *intent frames*, not bare keywords, so "What is the exit load if I sell in 6 months?" is a fact question, not advice.

---

## 8. UI Contract

Layout per PRD §7 — assistant messages top-down, composer pinned bottom.

| Element | Data source | Notes |
| --- | --- | --- |
| Welcome line | static | one line + subline |
| 3 example chips | static list (or derived from `field` vocabulary) | click = send |
| Disclaimer | static | "Facts-only. No investment advice." near composer **and** footer |
| Message stream | session state only | no persistence |
| Citation | `answer.citation` single URL | source card, `target=_blank`, `rel="noopener"` |
| "Why this answer" | retrieval trace | collapsed by default |
| Loading state | stream events | typing indicator, input disabled, stop button |

Client-side rules mirroring server rules (defence in depth, not a substitute): disable send on empty input, soft-warn on email/phone-looking input before it leaves the browser, and never render raw HTML from the model.

Streaming: tokens stream; citation and footer are appended by the server **after** post-checks, so the user can never see a citation that later gets stripped.

---

## 9. Configuration

`.env` (never committed; `.env.example` checked in):

| Key | Default | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | — | required |
| `GROQ_MODEL` | `qwen/qwen3.8-27b` | generation model |
| `EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | fixed per PRD |
| `CHROMA_PATH` | `chroma/` | index location |
| `RETRIEVAL_TOP_K` | `4` | search width |
| `RETRIEVAL_MIN_SCORE` | `0.35` | confidence floor |
| `MAX_ANSWER_SENTENCES` | `3` | post-check limit |
| `LLM_TEMPERATURE` | `0.1` | grounding |
| `ALLOW_REFRESH` | `false` | gate on re-fetching corpus |

Startup validation: key present, `chroma/` exists with matching `corpus_version` + `embedding_model`, `chunks.jsonl` parseable. Any failure → fail fast with a message telling the operator to run `python scripts/build_index.py`; never boot into an empty index and answer nothing.

---

## 10. Failure Handling

| Failure | Detection | Behaviour |
| --- | --- | --- |
| Corpus URL 403/404 or robots disallow | loader | abort build, keep previous index, print offending URL |
| Markup change → low chunk yield | chunker (chunks/page < 3) | fail build with a warning; stale-but-good corpus beats a broken one |
| Index/manifest mismatch | startup assert | refuse to serve, instruct rebuild |
| Groq 429 / 5xx | generator | 2 retries with backoff, then typed error → UI retry affordance |
| Groq timeout | generator (20s) | same as above |
| Empty retrieval | retriever | no-match template + AMC link |
| Post-check number mismatch | guardrails | no-match template (silent downgrade, logged locally) |
| Model returns a foreign URL | post-check 5 | strip, substitute top-hit URL |

Principle: **degrade to a verified link, never to an unverified sentence.**

---

## 11. Observability (demo-grade)

- Structured log line per request: `query_hash`, resolved scheme, hit chunk ids + scores, guardrail decisions, latency per stage, token usage. Query text is hashed, not stored, to honour the no-PII/ no-user-data rule.
- In-UI trace panel: retrieved chunks, scores, URLs, which guardrail fired.
- No external telemetry. Local JSONL log under `logs/` (gitignored).

---

## 12. Test Strategy → PRD Acceptance Criteria

| Test | Type | Covers |
| --- | --- | --- |
| `test_loader.py` — 5 docs, metadata present, no extra URLs | unit | AC-1 |
| `test_chunker.py` — schema, ≤120 tokens, every page yields ≥3 chunks, numbers preserved verbatim | unit | AC-2 |
| `test_embedder.py` — dim 384, collection metadata, rebuild idempotent | unit | AC-3 |
| `test_retrieval_facts.py` — 4 schemes × {expense, exit load, min SIP, riskometer, benchmark} returns the right `field` in top-2 | integration (golden set of 20) | AC-4 |
| `test_elss_lockin.py`, `test_statement.py` | integration | AC-4 |
| `test_answer_contract.py` — ≤3 sentences, exactly 1 URL, footer equals manifest date | integration | AC-5 |
| `test_advice_refusal.py` — 10 phrasings → refusal, no recommendation verbs | unit + LLM | AC-6 |
| `test_pii.py` — PAN/Aadhaar/account/OTP/email/phone → refused, input absent from logs | unit | AC-7 |
| `test_performance_refusal.py` — returns/comparison phrasing → refusal + factsheet/AMC link | unit | AC-8 |
| `test_out_of_corpus.py` — other AMC/scheme → coverage message + AMC link | unit | AC-9 |
| `test_ui_contract.py` (Playwright) — chips, disclaimer both states, composer pinned, 375px viewport | e2e | AC-10 |
| `test_grounding.py` — every numeric in output ⊆ numerics in context, over full golden set | integration | AC-11 |

Golden set of ~30 queries is a checked-in fixture, so the demo can be re-run and regressions are visible. Retrieval tests assert on `field` and `scheme` rather than exact text, to survive page copy edits.

---

## 13. Build & Run

```bash
python -m venv .venv && .venv\Scripts\activate      # Windows
pip install -r requirements.txt
cp .env.example .env                                # add GROQ_API_KEY

python -m src.loader        --refresh                # stage 1 → Data/raw/ + manifest
python -m src.chunker                                # stage 2 → Data/chunks.jsonl
python -m src.embedder                               # stage 3 → chroma/
# or: python scripts/build_index.py --refresh

python -c "import src.retriever as r; print(r.retrieve('ELSS lock-in'))"   # stage 4, inspectable
streamlit run src/app.py                             # UI  (or: uvicorn src.api:app)
```

Each stage is following the PRD's demo requirement: run it, look at the file, move on.

---

## 14. Architecture Decisions

| # | Decision | Why | Trade-off |
| --- | --- | --- | --- |
| AD-1 | Field-aware chunking, one fact per chunk | Closed question space; precise citation; prevents prose-blended numbers | Needs per-page label parsing; parser is the fragile part |
| AD-2 | Corpus snapshot committed to disk, refresh manual | Deterministic demos, honest "Last updated", no crawl-on-request risk | Facts can go stale — mitigated by footer + refresh step |
| AD-3 | Single embedding model for corpus and query | Comparable cosine scores, one model load | Weaker on rare phrasing than a pair of specialised models |
| AD-4 | Retrieval confidence floor with no LLM fallback | A miss must become a link, not a guess | Some genuinely answerable edge questions get the no-match template |
| AD-5 | Guardrails in code, not only in prompt | PRD constraints are blocking acceptance criteria | Rules need maintenance as phrasings drift |
| AD-6 | Post-generation numeric allow-list | Only reliable way to guarantee AC-11 | Occasional over-refusal when the model reformats a number |
| AD-7 | Streamlit first, FastAPI optional | Fastest path to a polished demo | Less control over the exact Groww-like chrome |
| AD-8 | Versioned Chroma collection, blue/green swap | Never serve a half-built index | Slight disk duplication |

---

## 15. Known Limitations & Next Steps

**Limitations (accepted for demo):** five-page corpus with no freshness automation; English-only; rule-based intent detection will miss creative advice phrasings; single process, no concurrency tuning; numeric check is textual, so `0.77` vs `0.770` needs the formatter to agree.

**Natural next steps, in order of value:** golden-set-driven threshold tuning; a factsheet PDF loader as a second source type; per-field answer templates (deterministic) for the scalar facts, with the LLM only for phrasing; a small eval harness to score groundedness automatically; then multi-AMC scale-out (which would need per-AMC collection partitioning).
