# Mutual Fund FAQ Assistant

Facts-only FAQ assistant for **HDFC Mutual Fund** schemes, grounded in five
official Groww pages. Every answer is ≤3 sentences with exactly one citation and
a `Last updated from sources:` line. It never gives investment advice.

- Requirements: [`Data/PRD.md`](Data/PRD.md)
- Architecture: [`Data/architecture.md`](Data/architecture.md)
- Build plan: [`Data/implementation.md`](Data/implementation.md)
- Corpus field inventory: [`Data/field_inventory.md`](Data/field_inventory.md)

## Status

- **Phase 0** — scaffold + corpus snapshot complete.
- **Phase 1** — loading stage complete: `src/loader.py`, 5 curated fact sheets in
  `Data/raw/*.txt`, manifest extended with `raw_path` / `extractor` / `content_chars`.
- **Phase 2** — chunking stage complete: `src/chunker.py`, 58 fact chunks in
  `Data/chunks.jsonl` (one citable fact each, ≤54 tokens, deterministic).
- **Phase 3** — embedding stage complete: `src/embedder.py`, Chroma collection
  `mf_faq_2026_12_14` (58 chunks, 384-d MiniLM vectors, cosine space), built by
  `scripts/build_index.py`; `chroma/ACTIVE` points at the live collection.
- **Phase 4** — retrieval stage complete: `src/retriever.py` (scheme resolver,
  scheme metadata filter, similarity floor, field-hint boost), 35-query golden
  set in `tests/golden_queries.json`, 102 Phase 4 tests. 28/28 fact and lock-in
  queries return the expected field in the top two; 5/5 boundary cases return the
  intended status.
- **Phase 5A** — generation stage complete: `src/generator.py` (bounded context,
  strict grounded prompt, streaming, retries, typed `GeneratorError`). Live
  10-answer rubric **passed 10/10** with `qwen/qwen3.8-27b` (see
  `scripts/run_live_rubric.py`); prompt/stream/retry paths are also covered with
  a fake Groq client.
- **Phase 5B** — guardrails complete: `src/guardrails.py` (`precheck` for PII /
  advice / performance / out-of-corpus, `postcheck` for citation, sentence cap,
  numeric allow-list and footer). 211 Phase 5 tests; no API key needed.
- **Phase 6** — UI and orchestration complete: `src/orchestrator.py` owns the
  gate sequence, `src/app.py` is the Streamlit shell, `.streamlit/config.toml`
  sets the light/green theme. 20 Phase 6 tests cover the message contract,
  PII redaction, refusals, fallbacks, error copy and cold-start UI via
  `streamlit.testing.v1.AppTest`; live expense-ratio and ELSS chip turns were
  also exercised. The 375 px and 1280 px layouts were checked in headless Chrome
  (no horizontal scroll, chips wrap, composer pinned, citation card clean).
- **Phase 7** — QA and demo readiness complete: corpus re-fetched (5/5 pages,
  zero text drift), 35-query golden eval **28/28 fact, 5/5 refusal, 35/35
  citation/grounding**, four failure drills **4/4**, and every AC-1…AC-11 swept
  in [`Data/qa_report.md`](Data/qa_report.md). AC-4 is **partial (6 of 7)** by
  design: no statement-download content exists in the five permitted pages.
  Runbook: [`Data/demo_script.md`](Data/demo_script.md).
- **Phase 8** — public deployment: code is on
  [GitHub](https://github.com/Arnav-Aeon/Groww-RAG-Chatbot) and live at
  **<https://groww-rag-chatbot-peach.vercel.app>**, a Vercel-native port in
  [`web/`](web/README.md). Vercel cannot host Streamlit, so the
  port keeps the same five pages, guardrails, citation/footer contract and UI,
  but swaps PyTorch + Chroma for a 23 MB int8 ONNX encoder and a 224 KB static
  vector matrix. `web/scripts/verify_golden.py` reports 28/28 fact, 5/5
  refusals, 2/2 coverage gaps.

The statement-download decision is closed in `Data/field_inventory.md` §4:
documented gap, no `statement_download` chunks, AC-4 partial (6 of 7).

## Public demo (Vercel)

**URL:** https://groww-rag-chatbot-peach.vercel.app

Vercel runs serverless functions, not a Streamlit server, so this is a
behavioural port rather than the same process: static HTML/CSS/JS in
`web/public/`, one WSGI function in `web/api/`. It uses the same 58 chunks, the
same precheck/postcheck rules and the same `manifest.fetched_at` footer.

Live checks (14 Dec 2026):

| Check | Result |
| --- | --- |
| `GET /api/health` | `200`, 58 chunks, `fetched_at` 2026-12-14 |
| Five fact questions | answered, one Groww citation, 14 Dec 2026 footer |
| Advice / PII / foreign AMC / unrelated | refused with the documented copy |
| Statement download | coverage template + AMC overview (AC-4 gap) |
| PII in response JSON or DOM | absent; bubble shows `[personal information hidden]` |
| 375 px and 1280 px | no horizontal overflow, composer usable |
| Citation link | `target="_blank" rel="noopener noreferrer"` |
| Trace | collapsed by default, 3 retrieved chunks when expanded |

```powershell
# Local preview of the deployed code path
.\.venv\Scripts\python.exe web\scripts\verify_golden.py
.\.venv\Scripts\python.exe web\scripts\dev_server.py    # http://127.0.0.1:8600

# Deploy (from web/)
cd web
npx --yes vercel@39 --prod --yes --name groww-rag-chatbot
```

Required environment variable: `GROQ_API_KEY`. Optional: `GROQ_MODEL`,
`LLM_TEMPERATURE`, `RETRIEVAL_TOP_K`, `RETRIEVAL_MIN_SCORE`. Details and the
size budget are in [`web/README.md`](web/README.md).

## Load the corpus (Phase 1)

```powershell
.\.venv\Scripts\python.exe -m src.loader            # offline: snapshot -> text
.\.venv\Scripts\python.exe -m src.loader --refresh  # re-fetch, then extract
```

Offline mode extracts from the existing HTML if the `.txt` files are missing, so
it never re-crawls just to rebuild text. Inspect a result with
`Get-Content Data\raw\hdfc_elss.txt`.

## Chunk the corpus (Phase 2)

```powershell
.\.venv\Scripts\python.exe -m src.chunker     # snapshot -> Data/chunks.jsonl
```

Deterministic: the same snapshot always produces byte-identical output. Rebuilds
are safe to diff. The 120-token cap uses the real MiniLM tokenizer, cached at
`.cache/all-MiniLM-L6-v2.tokenizer.json` (MiniLM uses the bert-base-uncased
vocabulary); if that file is absent a conservative estimator is used and reported
by the CLI as `tokenizer: heuristic`.

## Build the index (Phase 3)

```powershell
.\.venv\Scripts\python.exe scripts\build_index.py            # loader -> chunker -> embedder
.\.venv\Scripts\python.exe scripts\build_index.py --refresh  # re-fetch first
.\.venv\Scripts\python.exe -m src.embedder --verify          # startup guard only
```

The first run downloads the ~90 MB MiniLM weights (CPU torch is already pinned;
the first `pip install` is the multi-hundred-MB part). Weights are cached outside
the repo, so offline demos work after one online run.

The collection is named for the corpus date (`mf_faq_2026_12_14`) and created
with `hnsw.space=cosine`. `chroma/ACTIVE` stores only the date suffix, so the
documented verification command works verbatim:

```powershell
.\.venv\Scripts\python.exe -c "import chromadb;c=chromadb.PersistentClient('chroma');col=c.get_collection('mf_faq_'+open('chroma/ACTIVE').read().strip());print(col.count(),col.metadata)"
```

Rebuilding is idempotent: an index that already matches `chunks.jsonl` is reused
rather than rewritten. If the chunks change (or the embedding model changes),
`--verify` fails with the rebuild instruction instead of serving stale citations.

## Retrieve facts (Phase 4)

```powershell
.\.venv\Scripts\python.exe -m src.retriever "exit load for HDFC mid cap"
.\.venv\Scripts\python.exe -m src.retriever "ELSS lock in period" --json
```

The CLI prints the resolved scheme, status, top score, field hints and the ranked
hits. The selection audit trail (chunk ids, scores, source URLs) goes to stderr;
query text is deliberately **not** logged, because Phase 7 requires `logs/` to
contain no query text or PII.

Retrieval is where cross-scheme blending would start, so four rules are enforced:

- **Scheme filter first.** A query that names one of the five schemes searches
  only that scheme's chunks; the unfiltered search is used only as a fallback
  when the filtered one returns fewer than two hits, and both steps are recorded
  in `result.trace`.
- **Refuse to guess.** Naming another AMC (`SBI`, `ICICI`, …) resolves to no
  scheme and forces `low_confidence` even if an HDFC chunk scores 0.60 — the
  "bluechip" trap. Naming an HDFC category outside the snapshot (gold, liquid,
  small cap, …) returns `out_of_corpus`.
- **One similarity conversion.** Chroma returns cosine distance; every score
  goes through `embedder.similarity_from_distance()`. The floor is
  `RETRIEVAL_MIN_SCORE` (0.35) from `.env`.
- **Boost, never filter.** Query keywords such as `exit` or `sip` add `+0.05` to
  the matching field and re-sort, but other fields stay visible.

`RetrievalResult.status` is `ok | low_confidence | out_of_corpus`. Downstream
stages treat everything except `ok` as "no answer, link only". The statement-
download gap (README status above, `Data/field_inventory.md` §4) is enforced
here: those queries are `low_confidence` even when an unrelated chunk clears the
score floor.

The golden set is `tests/golden_queries.json`: 25 scalar facts, 5 lock-in /
statement variants and 5 refusal boundaries. Phase 5 and Phase 7 reuse it rather
than inventing their own fixtures.

## Generate an answer (Phase 5A)

```powershell
# Requires GROQ_API_KEY in .env
.\.venv\Scripts\python.exe -m src.generator --check-model
.\.venv\Scripts\python.exe -m src.generator "What is the expense ratio of HDFC Flexi Cap?"
```

`--check-model` lists the account's live model ids and fails loudly if
`GROQ_MODEL` (`qwen/qwen3.8-27b` by default) is not among them, so a renamed
model is caught before the demo rather than on the first 404. The substitution
rule from the plan applies: keep the PRD name as intent, set `GROQ_MODEL` to the
working id, and record it here.

The generator receives at most **3** retrieved chunks, each labelled with its
field and source URL, under a ~600-token cap. The prompt permits only context
numbers, forbids advice, and treats retrieved text as data rather than
instructions (prompt-injection hygiene). `temperature` is 0.1, `max_tokens` 300,
timeout 20 s; 429/5xx/timeouts retry after 1 s and 3 s, then raise
`GeneratorError` with `retryable=True`. Non-retryable failures (bad key, 400)
fail immediately.

`stream_answer()` yields prose deltas only. Citation and footer are **not**
streamed — a stream-level filter holds back and drops any URL or `Last updated`
text the model emits (including markers split across deltas), and `postcheck`
appends the verified link and date after validation. That is why the prompt
differs from `architecture.md` §6.5 in one deliberate place: §6.5 asks the model
to write the link and footer, while the streaming contract (and §8) assigns them
to the server. The behavioural rules are kept verbatim; the citation/footer rules
say "the application adds them". `answer_text()` is the headless form used by
tests.

**Live verification passed 10/10.** `GROQ_API_KEY` was added on 2026-12-14 and
`qwen/qwen3.8-27b` is available to the account — no model substitution was
needed. The ten-answer rubric is reproducible:

```powershell
.\.venv\Scripts\python.exe scripts\run_live_rubric.py
```

It checks retrieval field, sentence cap, one context URL, manifest footer and
advice language automatically, and prints the source fact beside each answer so
the semantic match is visible. Results are cached in `logs/live_rubric.json`; the
script exits non-zero on any failure. All ten answers named the correct scheme
fact (expense ratios, NAV, AUM, benchmark, launch date, fund manager, ELSS
lock-in) and met the contract. The prompt/stream/retry paths remain covered
offline with an injected fake client.

## Guardrails (Phase 5B)

```powershell
.\.venv\Scripts\python.exe -c "from src.guardrails import precheck; print(precheck('Should I buy HDFC Flexi Cap?')); print(precheck('My PAN is ABCDE1234F')); print(precheck('What is the exit load if I sell in 6 months?'))"
```

Expected: `refuse/advice`, `refuse/pii`, `pass`. No key or network is involved.

`precheck` applies the architecture's first-refusal-wins order: PII → advice →
performance → out-of-corpus. PII refusals never echo or log the input; only a
counter keyed by rule name is incremented. Advice/performance/no-match copy is
the PRD §14 text verbatim. Advice links to the AMC overview; performance links
to the scheme page when the query names one (there is no factsheet URL in the
corpus, so none is invented). `precheck(query)` cannot know retrieval confidence,
so `low_confidence` / `out_of_corpus` from `retrieve()` are handled by
orchestration before generation, as in architecture §6.6. "What is the exit load
if I sell in 6 months?" is a fact question and passes — the rules match intent
frames, not bare keywords.

`postcheck` is pure string-in/string-out:

1. strip any footer the model wrote, keep at most one valid citation (otherwise
   use the top hit's URL);
2. truncate to `MAX_ANSWER_SENTENCES` (3);
3. compare every number in the answer with the context using value-based tokens,
   tolerant of `0.77%` vs `0.77 %` and `₹1,500` vs `₹1500`; any unsourced number
   replaces the whole answer with the no-match template (AC-11);
4. append `Last updated from sources: <manifest date>`.

The result is `prose\\n\\n<one URL>\\nLast updated from sources: <DD Mon YYYY>`.
`render_refusal()` applies the same link/footer shape to a precheck refusal, so
Phase 6 renders one message format for every outcome.

Two resolver edge cases were tightened while testing 5B: "HDFC Hybrid Equity
Fund" no longer resolves to Flexi Cap via the generic `equity fund` alias (an
out-of-scope marker now wins before alias matching), and "tax savings fund" is
recognised as ELSS rather than rejected by a bare `savings` marker.

## Run the UI (Phase 6)

```powershell
.\.venv\Scripts\streamlit.exe run src/app.py
```

Cold start validates `GROQ_API_KEY` and the active index; a stale index stops the
app with the exact rebuild command instead of serving uncited answers. The page
then shows the welcome line, three static chips, the disclaimer, a pinned
composer and a "Why this answer" expander.

`src/orchestrator.py` keeps the pipeline out of the Streamlit script:

```
precheck → retrieve → (refusal / low confidence? template)
         → stream_answer → postcheck → AnswerMessage
```

The message object is exactly `{role, text, citation, last_updated, trace}`.
Prose streams first; the citation card and footer are added only from the
post-checked string, so a stripped link can never flicker on screen. A refusal
or low-confidence result never calls the model at all.

**PII behaviour.** `precheck` runs before the transcript is built. A PII query
enters session state only as `[personal information hidden]`; the raw value is
not in the message list, the trace, the LLM prompt or the logs. The same AppTest
that types a PAN shape asserts the value is absent from the rendered page.

**Failures.** A `GeneratorError` renders "Couldn't fetch an answer right now.
Please try again." with a Retry control and the top retrieved page (or the AMC
overview) as the link; the stack and SDK detail stay in the trace metadata, never
in the user copy.

**State.** Only the in-memory message list and transient controls live in
`st.session_state`; nothing is written to disk. Reloading the page clears the
conversation.

**Stop/Regenerate.** Regenerate resends the last successful question. A Stop
control is rendered while tokens stream, but Streamlit processes widget events
between script runs, so it cannot reliably cancel a synchronous Groq stream
mid-token; the answer contract always wins over a partial render. Regenerate is
the reliable recovery path. This is a framework limit, documented rather than
hidden.

The 375 px check is manual (devtools responsive mode): chips wrap, the composer
stays pinned, and the source card does not create horizontal scroll. AppTest has
no viewport, so it covers the cold start, refusal and PII paths instead.

**Streamlit version deviation.** The plan pins `streamlit==1.68.0`, which is not
on PyPI; the installed and pinned version is **1.65.0**, the latest available.
This is recorded here rather than silently ignored, following the same rule as
the Groq model check.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env      # add GROQ_API_KEY when reaching Phase 5A
```

**Use `.venv\Scripts\python.exe` for every command below.** The machine's default
`python` is a separate conda environment.

## Fetch the corpus (Phase 0)

```powershell
.\.venv\Scripts\python.exe scripts\fetch_corpus.py            # uses existing snapshot
.\.venv\Scripts\python.exe scripts\fetch_corpus.py --refresh   # re-fetch
```

Writes `Data/raw/<doc_id>.html` and `Data/manifest.json`. Refuses to overwrite
without `--refresh` (or `ALLOW_REFRESH=true`).

## Tests and QA

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest -q --cov=src --cov-report=term-missing
.\.venv\Scripts\python.exe scripts\eval_golden.py          # offline gate
.\.venv\Scripts\python.exe scripts\eval_golden.py --live   # answer-level, cached
.\.venv\Scripts\python.exe scripts\qa_failure_drills.py    # four drills
.\.venv\Scripts\python.exe web\scripts\verify_golden.py     # Vercel port gate
```

Current evidence: **536 tests pass** (463 app + 73 Vercel-port), coverage **72%**
of `src/` (reported, not gated);, coverage **72%** (reported, not gated);
the live golden eval is **28/28 fact, 5/5 refusal, 35/35 citation/grounding**;
all four failure drills pass. The AC-by-AC evidence is in
[`Data/qa_report.md`](Data/qa_report.md) and the walkthrough is in
[`Data/demo_script.md`](Data/demo_script.md). AC-4 is **partial (6 of 7)**:
the five permitted pages contain no statement-download instructions.

## Layout

```
Data/            PRD, architecture, implementation plan, snapshot, inventory
Data/raw/        5 page snapshots (HTML; .txt from Phase 1)
src/             loader · chunker · embedder · retriever · guardrails · generator · app
scripts/         fetch_corpus.py (Phase 0), build_index.py (Phase 3),
                 run_live_rubric.py, eval_golden.py, qa_failure_drills.py (QA)
web/             Vercel port: WSGI API, static UI, int8 ONNX model, 58 vectors
tests/           one file per stage (scaffold, loader, chunker, embedder, …)
logs/            local, gitignored
chroma/          vector store, gitignored
```

## Notes / deviations from the plan

- **Python 3.10.8**, not 3.11: that is what is installed here. The stack
  (sentence-transformers, chromadb, groq, streamlit) supports it.
- **Text length vs the Phase 1 gate.** The plan's exit criterion asks for `.txt`
  files >2,000 chars. Scheme fact sheets are 717–739 chars by design: one
  labelled fact per line, no prose chrome. The 2,000-char floor was kept for
  *fallback* extractions and the HTML snapshots are 245–529 KB. The alternative —
  accepting the 20k-char body dump — would have pulled 121 return percentages,
  "Similar funds" cards and other schemes' data into a corpus that must contain
  no performance claims (PRD §9). Evidence in `Data/field_inventory.md` §1.
- `requirements.txt` enables pins as their phase arrives so scaffolding does not
  require a multi-GB download up front. Phase 3 pins
  (`sentence-transformers 6.3.0`, `chromadb 1.5.9`), Phase 5A's `groq 1.7.0`
  and Phase 6's `streamlit 1.65.0` are active. The planned `streamlit 1.68.0`
  does not exist on PyPI, so 1.65.0 is used and noted above. The Phase 3 install
  pulls **torch 2.14.1+cpu** (Windows CPU wheel) and takes a few minutes.
  Embedding runs on CPU — no CUDA on this machine.
- **`chroma/ACTIVE` stores only the date suffix** (`2026_12_14`), not the full
  collection name, because implementation.md's verify command concatenates
  `'mf_faq_' + ACTIVE`. The full name is derivable, and `active_collection_name()`
  is the single accessor.
- **Git:** this folder lives inside a repository rooted at the user home
  directory. Commit only from inside this folder, or init a separate repository
  here — `git add .` from the home root would stage the entire home directory.
  `.gitignore` here covers `.env`, `chroma/`, `logs/`, `.venv/`, raw HTML.
