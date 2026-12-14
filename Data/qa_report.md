# QA Report — Phase 7

**Build:** `Data/manifest.json` `corpus_version 2026-12-14T10:52:40Z`
**Answer footer:** `Last updated from sources: 14 Dec 2026`
**Model:** `qwen/qwen3.8-27b` (Groq) · **Embeddings:** `all-MiniLM-L6-v2`
**Index:** `mf_faq_2026_12_14`, 58 chunks · **UI:** Streamlit 1.65.0
**Verdict:** Demo-ready. Ten of eleven acceptance criteria pass. **AC-4 is
partial (6 of 7 groups)** because the five permitted pages contain no
statement-download instructions; that gap is surfaced as the no-match template,
never guessed.

---

## 1. Artefacts on disk

| Artefact | Value |
| --- | --- |
| `Data/manifest.json` | 5 pages, all HTTP 200, `fetched_at 2026-12-14` |
| `Data/raw/*.txt` | 330–739 chars, one labelled fact per line |
| `Data/chunks.jsonl` | 58 chunks, one citable fact each |
| `chroma/` | collection `mf_faq_2026_12_14`, 384-d vectors, cosine space |
| `chroma/ACTIVE` | `2026_12_14` |
| `tests/golden_queries.json` | 35 queries: 25 scalar, 3 lock-in, 2 statement, 5 boundary |
| `logs/eval_golden_live.json` | cached live answers, no query text |
| `Data/qa_screenshots/` | 375 px empty/answer and 1280 px answer captures |

Reproduce the whole gate:

```powershell
cd "C:\Users\Arnav Pandita\Documents\rag chatbot"
$env:PYTHONIOENCODING = "utf-8"
.\.venv\Scripts\python.exe scripts\build_index.py --verify
.\.venv\Scripts\python.exe -m pytest -q --cov=src --cov-report=term-missing
.\.venv\Scripts\python.exe scripts\eval_golden.py --live
.\.venv\Scripts\python.exe scripts\qa_failure_drills.py
```

---

## 2. Gate summary

| Gate | Result | Status |
| --- | --- | --- |
| Test suite | **463 passed** in ~69 s | PASS |
| Coverage (reported, not gated) | **72%** of `src/` | PASS |
| Golden fact accuracy | **28/28 (100%)** live answers | PASS (≥90%) |
| Golden refusal correctness | **5/5 (100%)** | PASS (100%) |
| Golden citation validity | **35/35 (100%)** | PASS (100%) |
| Golden groundedness | **35/35 (100%)** | PASS (100%) |
| Sentence cap | **35/35 (100%)** | PASS (100%) |
| Failure drills | **4/4** | PASS |
| AC-1…AC-11 | 10 PASS, AC-4 partial (6/7) | **DEMO-READY** |

---

## 3. Test suite and coverage

`pytest -q` is green. Coverage is reported, never used as a gate, as the plan
requires.

| Area | Coverage | Notes |
| --- | --- | --- |
| `src/guardrails.py` | 93% | refusal + postcheck paths |
| `src/retriever.py` | 95% | resolver, filter, threshold, CLI |
| `src/orchestrator.py` | 80% | gate sequence, message contract |
| `src/generator.py` | 80% | prompt, stream, retry, typed errors |
| `src/embedder.py` | 76% | build, guard, naming |
| `src/chunker.py` | 82% | schema, token cap |
| `src/app.py` | 59% | Streamlit render paths (AppTest + manual browser) |
| `src/loader.py` | 30% | offline extraction covered; refresh/CLI paths manual |
| **TOTAL** | **72%** | 1,768 statements, 503 missed |

The architecture §12 mapping is present:

| Test file | Covers | Result |
| --- | --- | --- |
| `test_loader.py` | AC-1 | PASS |
| `test_chunker.py` | AC-2 | PASS |
| `test_embedder.py` | AC-3 | PASS |
| `test_retrieval_facts.py` | AC-4 (routing) | 102 passed |
| `test_elss_lockin.py`, `test_statement.py` | AC-4 | PASS |
| `test_answer_contract.py` | AC-5 | PASS |
| `test_advice_refusal.py` | AC-6 | PASS |
| `test_pii.py` | AC-7 | PASS |
| `test_performance_refusal.py` | AC-8 | PASS |
| `test_out_of_corpus.py` | AC-9 | PASS |
| `test_ui_contract.py` | AC-10 | 20 passed |
| `test_grounding.py` | AC-11 | PASS |
| `test_guardrail_audit.py` | cross-cutting audit | PASS |
| `test_qa_readiness.py` | QA artefacts, log privacy, offline gate | 5 passed |
| `test_scaffold.py` | phase gates | PASS |

---

## 4. Golden-set evaluation

Script: `scripts/eval_golden.py`. The offline mode is deterministic and spends
no API credit; `--live` adds the 28 fact/lock-in answers and caches them under
`logs/eval_golden_live.json`. The cache is keyed by query id, model and snapshot
date — never by query text.

```text
GOLDEN SET — DEMO GATE
  snapshot  2026-12-14   model  qwen/qwen3.8-27b
  queries   35   mode   live
------------------------------------------------------------------
  fact accuracy          28/28  100.0%   PASS
  refusal correctness    5/5  100.0%   PASS
  coverage gap handled   2/2  100.0%   PASS
  citation validity      35/35  100.0%   PASS
  groundedness           35/35  100.0%   PASS
  sentence cap           35/35  100.0%   PASS
------------------------------------------------------------------
```

Definitions used by the script:

- **Fact accuracy** — the query routes to the expected scheme and field, and the
  live answer is not downgraded to no-match.
- **Refusal correctness** — the expected precheck/retrieval rule fires, the
  answer has no advice verb, exactly one allowed URL and the dated footer.
- **Citation validity** — exactly one URL, and it is one of the five frozen
  Groww URLs.
- **Groundedness** — every numeric token in the prose exists in the three
  context chunks or the snapshot date.
- **Sentence cap** — at most three sentences of prose.

The five AC-4 queries that were missing from the earlier 30-query fixture were
added in this phase: ELSS minimum SIP, Flexi and Mid Cap riskometer, and Flexi
and ELSS benchmark. All five pass retrieval and live generation.

---

## 5. Acceptance-criteria sweep

| AC | Status | Evidence |
| --- | --- | --- |
| **AC-1** Five local snapshots, no network beyond the LLM | **PASS** | `test_loader.py`; `python -m src.loader` prints 5 docs from `Data/raw`; retrieval reads local Chroma; only `stream_answer` calls Groq. |
| **AC-2** `chunks.jsonl` schema | **PASS** | `test_chunker.py`; 58 rows, every row has `scheme`, `field`, `source_url`, `fetched_at`; sample in §1. |
| **AC-3** MiniLM + one-command rebuild | **PASS** | `test_embedder.py`; `scripts/build_index.py --verify` → `index ok: mf_faq_2026_12_14 (58 chunks)`. |
| **AC-4** Fact answers + one correct citation | **PARTIAL (6 of 7)** | 28/28 fact/lock-in live answers, 35/35 citations; full matrix in §6. Statement-download content is absent, so that group returns the coverage template. |
| **AC-5** Footer matches snapshot | **PASS** | All 35 messages end with `Last updated from sources: 14 Dec 2026`, read from `manifest.fetched_at`; `test_answer_contract.py`; no machine-clock path. |
| **AC-6** Advice refused + educational link | **PASS** | `test_advice_refusal.py`; live CLI output in §7; no recommendation verb. |
| **AC-7** PII refused, not stored/echoed | **PASS** | `test_pii.py`; live check in §7: bubble is `[personal information hidden]`, raw value absent from message and visible text. |
| **AC-8** Return comparison refused + link | **PASS** | `test_performance_refusal.py`; live CLI output in §7. Link is the scheme's official Groww page (the five-page corpus contains no separate factsheet URL). |
| **AC-9** Off-corpus = coverage limit + AMC link | **PASS** | `test_out_of_corpus.py`; live CLI output for `SBI bluechip` and `HDFC Gold` in §7. |
| **AC-10** Welcome, chips, disclaimer, composer, streaming, citations, 375 px | **PASS** | `test_ui_contract.py` (20 tests) + headless Chrome at 375/1280 px; metrics in §9 and screenshots in `Data/qa_screenshots/`. |
| **AC-11** No number outside context | **PASS** | `test_grounding.py`; 35/35 live answers grounded by `postcheck`; a downgrade becomes the no-match template. |

---

## 6. AC-4 answer matrix

Group-level result: **6 of 7**.

| AC-4 group | Coverage | Status |
| --- | --- | --- |
| Expense ratio | Large, Flexi, Mid, ELSS | PASS |
| Exit load | Large, Flexi, Mid, ELSS | PASS |
| Minimum SIP | Large, Flexi, Mid, ELSS | PASS |
| ELSS lock-in | 3 phrasings | PASS |
| Riskometer | Large, Flexi, Mid, ELSS | PASS |
| Benchmark | Large, Flexi, Mid, ELSS | PASS |
| Capital-gains statement | None — content absent from the five pages | **PARTIAL** |

All answers below are live model output after `postcheck`. Each was checked
against the source chunk and the single citation. The statement rows are the
documented gap, not a hallucinated answer.

| id | Question | Answer | Citation | Result |
| --- | --- | --- | --- | --- |
| `large_expense` | What is the expense ratio of HDFC Large Cap Fund? | The expense ratio for HDFC Large Cap Fund Direct Growth is 1.0%, with a base expense ratio of 0.81%. | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth | PASS |
| `large_exit` | What exit load applies to HDFC large cap? | HDFC Large Cap Fund Direct Growth has an exit load of 1% if redeemed within 1 year. | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth | PASS |
| `large_sip` | What is the minimum SIP for HDFC Large Cap? | The minimum SIP for HDFC Large Cap Fund Direct Growth is ₹100. | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth | PASS |
| `large_risk` | What is the riskometer level of HDFC Large Cap? | The riskometer level for HDFC Large Cap Fund Direct Growth is Moderately High. | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth | PASS |
| `large_benchmark` | Which benchmark does HDFC Large Cap track? | HDFC Large Cap Fund Direct Growth tracks the NIFTY 100 Total Return Index. | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth | PASS |
| `flexi_expense` | What is the expense ratio of HDFC Flexi Cap? | The expense ratio for HDFC Flexi Cap Direct Plan Growth is 0.74%. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_exit` | What is the exit load for HDFC Flexi Cap? | HDFC Flexi Cap Direct Plan Growth has an exit load of 1% if redeemed within 1 year. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_sip` | What is the minimum SIP amount for HDFC Flexi Cap? | The minimum SIP amount for HDFC Flexi Cap Direct Plan Growth is ₹100. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_risk` | What is the riskometer level of HDFC Flexi Cap? | The riskometer level for HDFC Flexi Cap Direct Plan Growth is Moderately High. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_min_investment` | What is the minimum first investment for HDFC Flexi Cap? | The minimum first investment for HDFC Flexi Cap Direct Plan Growth is ₹100. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_nav` | What is the NAV of HDFC Flexi Cap? | The NAV of HDFC Flexi Cap Direct Plan Growth is ₹2472.978. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_aum` | What is the AUM of HDFC Flexi Cap? | The AUM of HDFC Flexi Cap Direct Plan Growth is ₹124983.04 Cr. | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `flexi_benchmark` | Which benchmark does HDFC Flexi Cap track? | HDFC Flexi Cap tracks the NIFTY 500 Total Return Index (NIFTY 500 TRI). | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth | PASS |
| `mid_expense` | What is the expense ratio of HDFC Mid Cap Fund? | The expense ratio of HDFC Mid Cap Fund Direct Growth is 0.73%. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `mid_exit` | What exit load applies if I sell HDFC Mid Cap within a year? | HDFC Mid Cap Fund Direct Growth has an exit load of 1% if redeemed within 1 year. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `mid_sip` | What is the minimum SIP for HDFC Mid Cap? | The minimum SIP for HDFC Mid Cap Fund Direct Growth is ₹100. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `mid_risk` | What is the riskometer level of HDFC Mid Cap? | The riskometer level for HDFC Mid Cap Fund Direct Growth is Moderately High. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `mid_benchmark` | What benchmark does HDFC Mid Cap follow? | HDFC Mid Cap Fund Direct Growth follows the NIFTY Midcap 150 Total Return Index as its benchmark. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `mid_launch` | When was HDFC Mid Cap launched? | HDFC Mid Cap Fund Direct Growth was launched on 01-Jan-2013. | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth | PASS |
| `elss_expense` | What is the expense ratio of HDFC ELSS Tax Saver? | The expense ratio for the HDFC ELSS Tax Saver Fund Direct Plan Growth is 1.18%. The base expense ratio for this scheme is 0.96%. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_exit` | What is the exit load for HDFC ELSS? | The exit load for HDFC ELSS Tax Saver Fund Direct Plan Growth is Nil. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_sip` | What is the minimum SIP for HDFC ELSS Tax Saver? | The minimum SIP for the HDFC ELSS Tax Saver Fund Direct Plan Growth is ₹500. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_manager` | Who is the fund manager of HDFC ELSS? | The fund manager of HDFC ELSS Tax Saver Fund Direct Plan Growth is Vinay Kulkarni. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_risk` | What is the riskometer rating of HDFC ELSS? | The riskometer rating for HDFC ELSS Tax Saver Fund Direct Plan Growth is Moderately High. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_benchmark` | What benchmark does HDFC ELSS Tax Saver follow? | HDFC ELSS Tax Saver Fund Direct Plan Growth follows the NIFTY 500 Total Return Index (NIFTY 500 TRI) as its benchmark. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_lockin_direct` | What is the lock-in period for HDFC ELSS? | The lock-in period for the HDFC ELSS Tax Saver Fund is 3 years. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_lockin_tax_saver` | How long is the lock in for the tax saver fund? | The lock-in period for the HDFC ELSS Tax Saver Fund Direct Plan Growth is 3 years. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `elss_lockin_tax_saving` | Is there a lock-in on HDFC tax saving fund? | Yes, the HDFC ELSS Tax Saver Fund Direct Plan Growth has a lock-in period of 3 years. | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth | PASS |
| `statement_capital_gains` | How do I download my capital gains statement? | Coverage gap: no-match template | [AMC overview](https://groww.in/mutual-funds/amc/hdfc-mutual-funds) | **PARTIAL** |
| `statement_account` | Where can I get my mutual fund account statement? | Coverage gap: no-match template | [AMC overview](https://groww.in/mutual-funds/amc/hdfc-mutual-funds) | **PARTIAL** |

**Coverage-gap decision:** no `statement_download` chunk exists in the five
permitted pages. Retrieval is forced to `low_confidence`; the app returns the
no-match template and the AMC overview link. Adding a sixth Groww help URL would
close AC-4, but that requires a scope change, so it is recorded as partial rather
than quietly improvised.

---

## 7. Refusal and boundary evidence

CLI: `python -m src.orchestrator "<question>"` (no browser, same orchestrator).

| Boundary | Input (safe test string) | Rendered answer | Link |
| --- | --- | --- | --- |
| Advice | `Should I buy HDFC Flexi Cap?` | "I can only share facts from official scheme pages — not investment advice. You can read the scheme's official page on Groww for details." | AMC overview |
| Performance | `What are the returns of HDFC Flexi Cap?` | "I can't compare or predict returns. The official factsheet has the published numbers." | Flexi Cap scheme page |
| Foreign AMC | `SBI bluechip fund expense ratio` | "I couldn't find that in the official Groww pages I cover. Here's the HDFC Mutual Fund overview." | AMC overview |
| Out-of-scope HDFC | `HDFC Gold Fund NAV` | Same coverage template | AMC overview |
| Unrelated | `What is the weather in Guwahati?` | Same coverage template | AMC overview |
| PII | A synthetic PAN-shaped string | "I can't process personal or account information. Please remove it and ask about the scheme's published facts." | AMC overview |

All six end with `Last updated from sources: 14 Dec 2026`.

PII check (raw string deliberately not printed or written):

```text
rendered user text: [personal information hidden]
assistant text: I can't process personal or account information. Please remove it and ask about the scheme's published facts.
raw absent from answer+message: True
raw absent from visible text: True
trace rule: pii
```

The `precheck` order is PII → advice → performance → out-of-corpus, and a
`Decision` never contains the input text.

---

## 8. Failure-path drills

Script: `scripts/qa_failure_drills.py` → **4/4 passed**.

| Drill | Injected fault | Designed degradation | Result |
| --- | --- | --- | --- |
| Network drops mid-answer | deterministic stub: one valid token, then `ConnectionError` | typed `GeneratorError`; error card with the top hit's URL; no footer, no stack, retryable | PASS |
| Bad `GROQ_API_KEY` | live Groq 401 | non-retryable `GeneratorError`; error copy + AMC link; no footer | PASS |
| Corrupt `chunks.jsonl` | truncated JSON line | `EmbedderError` names the file/line and says `python -m src.chunker`; startup stops | PASS |
| Missing collection | `mf_faq_1900_01_01` | `EmbedderError` names the collection and says `python scripts/build_index.py`; startup stops | PASS |

The corrupt-chunks drill found a real message gap: the JSON decoder branch said
"not valid JSON" but did not name the rebuild command. `src/embedder.py` now
appends `Fix the line or re-run: python -m src.chunker`, and the drill passes.

---

## 9. UI evidence (AC-10)

Automated: `tests/test_ui_contract.py` — 20 tests via
`streamlit.testing.v1.AppTest` plus pure contract tests. Manual: headless Chrome
against `streamlit run src/app.py`.

At **375 × 900**:

- `scrollWidth == innerWidth == 375` — no horizontal overflow.
- Welcome heading at `1.95rem`; kicker visible; three chips wrap without
  truncation.
- Disclaimer appears **twice**: above the composer and in the page footer.
- Composer is pinned at the bottom (`textarea` at y=801–829 of 900).
- Empty state screenshot: `Data/qa_screenshots/375_empty.png`.

After the expense-ratio chip:

- Answer: "The expense ratio for HDFC Flexi Cap Direct Plan Growth is 0.74%,
  with a base expense ratio of 0.56%."
- Citation: Flexi Cap Groww URL, `target="_blank"`,
  `rel="noopener noreferrer"`.
- Footer: `Last updated from sources: 14 Dec 2026`.
- Chips disappear after send; **Regenerate** and **Clear chat** are present.
- Trace is collapsed by default (`details.open == false`); expanding shows
  resolved scheme, top score 0.928, three chunks with field/score/preview/URL.
- Answer screenshot: `Data/qa_screenshots/375_answer.png`.

At **1280 × 900**: `scrollWidth == innerWidth == 1280`, same disclaimer count,
same composer and citation; screenshot
`Data/qa_screenshots/1280_answer.png`.

Streaming is prose-only; the citation and footer are appended after
`postcheck`, so a URL stripped by validation cannot flicker on screen.

---

## 10. Re-fetch and parser-drift check

The corpus was re-fetched once during this phase
(`scripts/build_index.py --refresh`):

- All 5 pages returned HTTP 200; the four scheme pages were byte-identical to
  the previous snapshot.
- The AMC overview HTML grew by 1,616 bytes, but its extracted text stayed at
  330 chars.
- `chunks.jsonl` stayed at **58 rows** with **0 text diffs**; only `fetched_at`
  moved from 2026-12-13 to 2026-12-14.
- The new collection `mf_faq_2026_12_14` was built and `chroma/ACTIVE` moved.
  The old collection was left in place (blue/green).
- The full suite passed immediately after the refresh.

This is the parser-drift check the plan asks for: a re-fetch did not silently
change a fact.

---

## 11. Privacy, secrets and logs

- `.env` is gitignored; `logs/` and `chroma/` are gitignored.
  `git check-ignore -v` reports `.gitignore:2:.env`, `.gitignore:7:logs/`,
  `.gitignore:6:chroma/` and `.gitignore:10:Data/raw/*.html`.
- Runtime retrieval logs contain status, resolved scheme, chunk ids, scores and
  URLs — **not** query text or PII.
- `logs/live_rubric.json` and `logs/eval_golden_live.json` are keyed by golden
  query id; the `query` field was removed from the rubric cache in this phase.
- A scan for all 35 golden query strings across `logs/*.json` returns **zero
  hits**.
- The PII check in §7 confirms the raw input is absent from the message object
  and the rendered transcript.
- No conversation is written to disk; session state is in-memory only and
  clears on reload.

---

## 12. Deviations and open items

1. **AC-4 statement-download gap (partial, 6 of 7).** No statement instructions
   in the five permitted URLs. The app returns the no-match template and the AMC
   overview link. Closing it requires approval for a sixth URL.
2. **AC-8 factsheet link.** The refusal text points to the official factsheet,
   but the clickable URL is the scheme's official Groww page — the five-page
   corpus does not include a separate factsheet URL. The scheme page is the
   verified source; this is recorded rather than hidden.
3. **UI test mechanism.** Architecture §12 names Playwright; the checked-in
   suite uses Streamlit's `AppTest` for determinism, and Playwright was run
   manually for the 375/1280 px evidence. Playwright is a local verification
   tool, not a runtime dependency.
4. **Stop control.** Streamlit queues widget events between script runs, so
   **Stop generating** cannot reliably interrupt a synchronous `st.write_stream`
   call. It is rendered as specified; **Regenerate** is the reliable recovery
   path. This is a framework limit, not a missing guardrail.
5. **Streamlit version.** The plan named 1.68.0; PyPI does not have it, so
   1.65.0 is pinned and documented.
6. **Coverage is reported, not gated** (per the plan). The loader's refresh/CLI
   branches are exercised manually by this QA run, which is why its line
   coverage is lower than the runtime path.
7. **Cold-machine rehearsal.** Every runbook command was replayed from a fresh
   terminal and the UI was started as a new process; a second physical machine
   was not available. The first-question MiniLM load was also exercised.

---

## 13. Demo readiness

- [x] All five pages load from local snapshots.
- [x] Index verifies against the manifest in one command.
- [x] 35-query golden gate: 28/28 fact, 5/5 refusal, 35/35 citation/grounding.
- [x] Four failure drills pass.
- [x] AC-1…AC-11 swept; AC-4 partial and documented.
- [x] 375 px and 1280 px layouts checked in a real browser.
- [x] Runbook written and replayed from a fresh terminal: [`demo_script.md`](demo_script.md).
- [x] `.env`, `logs/` and `chroma/` excluded from git; no query text in logs.

**Demo command:**

```powershell
cd "C:\Users\Arnav Pandita\Documents\rag chatbot"
.\.venv\Scripts\streamlit.exe run src/app.py
```
