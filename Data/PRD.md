# PRD — Mutual Fund FAQ Assistant (Groww, HDFC Mutual Fund)

**Status:** Draft for build
**Source:** `problemstatement.txt` (same folder; all other paths in this doc are relative to the project root)
**Owner:** Arnav Pandita
**Type:** Demo project (working prototype, not production)

---

## 1. Overview

Build a small, facts-only FAQ assistant that answers questions about **HDFC Mutual Fund** schemes using **only official public pages from Groww**. The assistant covers factual scheme details such as expense ratio, exit load, minimum SIP, ELSS lock-in, riskometer, benchmark, and how to download statements.

Every answer must include **exactly one source link**. The assistant never gives investment advice.

This is a showcase project: the goal is also to demonstrate a **RAG pipeline where each stage is explicit and separately implemented** — Loading, Chunking, Embedding, Retrieval — visible in both the code structure and the demo.

The reference app is Groww (https://groww.in/).

---

## 2. Problem Statement

Retail investors comparing mutual fund schemes, and support/content teams answering the same repetitive mutual-fund questions, need fast, trustworthy, citation-backed answers. Today those answers are scattered across scheme pages, factsheets and help articles, and generic LLMs either hallucinate numbers or mix in advice.

The product solves this by restricting the corpus to a small set of official pages, retrieving grounded snippets, and answering in ≤3 sentences with a single, verifiable citation.

---

## 3. Target Users

| User | Need |
| --- | --- |
| Retail user comparing schemes | Quick, factual answers ("What's the exit load on this fund?") without reading a long page |
| Support / content team | A reliable draft answer to repetitive MF queries, with the source to verify against |
| Project reviewer / demo audience | A clear, inspectable RAG architecture and a polished UI |

---

## 4. Goals & Non-Goals

### Goals
1. Answer factual queries about the 4 in-scope schemes plus the HDFC AMC overview page, grounded strictly in those pages.
2. Attach exactly one citation link to every answer.
3. Politely refuse opinionated / portfolio questions with a facts-only message plus a relevant educational link.
4. Ship a styled, professional chat UI that Groww could plausibly use (welcome line, 3 example questions, bottom-anchored input, visible disclaimer).
5. Expose the four RAG stages as discrete, separately implemented components.

### Non-Goals
- No investment advice, recommendations, rankings, or suitability judgements.
- No return calculation, comparison, or performance claims.
- No user accounts, login, chat history persistence, or personalisation.
- No PII collection or storage of any kind.
- No crawling beyond the five listed URLs (no internal links, no recursive crawl).
- No third-party blogs, aggregators, or screenshots as sources.

---

## 5. Corpus Scope

One AMC — **HDFC Mutual Fund** — with 3–5 schemes:

| # | Page | URL |
| --- | --- | --- |
| 1 | AMC overview — HDFC Mutual Fund | https://groww.in/mutual-funds/amc/hdfc-mutual-funds |
| 2 | Large Cap — HDFC Large Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth |
| 3 | Flexi Cap — HDFC Flexi Cap Direct Plan Growth | https://groww.in/mutual-funds/hdfc-equity-fund-direct-growth |
| 4 | ELSS — HDFC ELSS Tax Saver Fund Direct Plan Growth | https://groww.in/mutual-funds/hdfc-elss-tax-saver-fund-direct-plan-growth |
| 5 | Mid Cap — HDFC Mid Cap Fund Direct Growth | https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth |

**Hard rule:** these five pages only. Do not follow or scrape internal links from them.

### Question categories in scope
- Expense ratio (per scheme)
- Exit load
- Minimum SIP / minimum investment
- ELSS lock-in period
- Riskometer level
- Benchmark index
- How to download a capital-gains / account statement
- Fund basics: category, fund manager, NAV, AUM, launch date (only where stated on the page)

### Out of scope (must be refused)
- "Should I buy/sell/switch this fund?"
- "Which fund is better / best for me?"
- Portfolio allocation, tax planning advice, retirement planning advice
- Return comparisons ("X vs Y returns"), predictions, or any computed performance metric
- Questions about schemes/AMCs outside the corpus (answer: not covered, with link to the AMC overview page)

---

## 6. Functional Requirements

### FR-1 Ingestion (Loading stage)
- Load the five URLs once into a local snapshot (`Data/raw/`), stored with fetch timestamp.
- The app must run fully offline from that snapshot; a `--refresh` path re-fetches.
- Record `source_url` and `fetched_at` in metadata for every document, so answers can be attributed.

### FR-2 Chunking stage
- Strategy is at implementer's discretion (recommended: field-aware chunking — one chunk per fact, e.g. `expense_ratio`, `exit_load`, `min_sip`, `lock_in`, `riskometer`, `benchmark`, `statement_download`, plus a general scheme-description chunk).
- Every chunk carries metadata: `amc`, `scheme`, `field`, `source_url`, `fetched_at`, `chunk_id`.
- Chunks must be small enough that a retrieved snippet answers one question (target ≤120 tokens).
- Chunking must be a standalone, inspectable step with its own output file/table.

### FR-3 Embedding stage
- Model: **all-MiniLM-L6-v2** (local, sentence-transformers).
- Embeddings persisted via **ChromaDB** collection, one collection per corpus build, with a manifest recording embedding model, chunker version and build date.
- Rebuild is deterministic and one command.

### FR-4 Retrieval stage
- Top-k semantic retrieval (default k=4) with optional metadata filter by scheme name.
- Scheme-name resolution: user writes "flexi cap" / "equity fund" / "ELSS" → map to the right scheme.
- If the best match's relevance score falls below threshold, respond with: no reliable match in the official pages, plus the AMC overview link.
- Retrieval must log which chunks and URLs were selected (for the demo's trace panel).

### FR-5 Generation
- LLM: **qwen/qwen3.8-27b** via Groq API (key from https://console.groq.com/keys).
- Prompt contract:
  - Answer using only the retrieved context.
  - Maximum **3 sentences**.
  - Exactly **one** citation link, rendered as a clickable link.
  - End with `Last updated from sources: <DD Mon YYYY>` using the snapshot's fetch date.
  - If the context does not contain the answer, say so plainly and link to the relevant official page.
- No numbers may be produced that are absent from the retrieved context.

### FR-6 Guardrails
- **Advice filter:** classify intent before retrieval. Opinion/advice/portfolio intent → templated refusal: "I can only share facts from official scheme pages — not investment advice." plus one educational link.
- **PII filter:** reject/quarantine input containing PAN, Aadhaar, account numbers, OTPs, email addresses, or phone numbers. Do not log the raw text; nothing is stored.
- **Performance filter:** refuse return computation/comparison; point to the official factsheet.
- **Out-of-corpus filter:** state the limit and link to the AMC overview page.

### FR-7 Answer rendering
- Citation as a compact source card or inline link (single link, visually distinct, opens in a new tab).
- Optional collapsible "Why this answer" trace showing retrieved chunk previews and the source URL — useful for the demo, hidden by default.

---

## 7. UI / UX Requirements

Layout modelled on Claude/ChatGPT:

- **Assistant messages stack top-down; input box is pinned to the bottom** of the viewport.
- **Empty state:** welcome line, one-line description, and **3 example question chips**, e.g.:
  - "What is the expense ratio of HDFC Flexi Cap Direct Growth?"
  - "What is the lock-in period for HDFC ELSS Tax Saver?"
  - "How do I download my capital-gains statement?"
  - Clicking a chip sends that question.
- **Disclaimer:** persistent snippet — **"Facts-only. No investment advice."** — near the input and repeated in the footer. Disclaimer text must be visible in both empty and active chat states.
- **Streaming** responses with a typing indicator; input disabled while generating; stop/regenerate controls.
- **Visual direction:** Groww-like professional fintech feel — clean light theme, one brand accent (green), generous whitespace, system/ui sans, rounded cards, subtle borders, no gradients-as-decoration, responsive on mobile widths.
- **Accessibility:** keyboard-first (Enter to send, Shift+Enter for newline), focus rings, aria labels, contrast ≥4.5:1, disclaimer readable at default zoom.
- **Error states:** API failure → "Couldn't fetch an answer right now" with retry; both refusal and failure states must still show a relevant link where one applies.

---

## 8. Architecture

Single-service app with a clean stage boundary per requirement. Recommended shape:

```
Data/raw/            # 5 fetched page snapshots (HTML/text) + manifest
Data/chunks.jsonl    # chunker output (inspectable)
chroma/              # persisted vector store
src/
  loader.py          # Stage 1 — Loading
  chunker.py         # Stage 2 — Chunking
  embedder.py        # Stage 3 — Embedding (all-MiniLM-L6-v2 → ChromaDB)
  retriever.py       # Stage 4 — Retrieval
  guardrails.py      # advice / PII / performance / out-of-corpus
  generator.py       # Stage 5 — Generation (Groq, qwen/qwen3.8-27b)
  app.py             # UI + orchestration
scripts/build_index.py   # runs stages 1→3 end-to-end
```

Flow: `query → guardrails → retrieve → generate → render (answer + 1 citation + Last updated)`

Each stage must be runnable and observable on its own (e.g., `python -m src.loader`, `python -m src.chunker`, …) so the demo can walk through Loading → Chunking → Embedding → Retrieval explicitly.

**Stack:** Python, sentence-transformers (all-MiniLM-L6-v2), ChromaDB, Groq API (`qwen/qwen3.8-27b`), Streamlit or FastAPI + minimal front end, `.env` for `GROQ_API_KEY`.

---

## 9. Constraints & Compliance

| Constraint | Requirement |
| --- | --- |
| Sources | Official Groww pages only — the five URLs listed; no third-party blogs, no app-backend screenshots |
| Crawl scope | No internal-link or recursive scraping |
| PII | Never accept, echo, or store PAN, Aadhaar, account numbers, OTPs, emails, phone numbers |
| Advice | No buy/sell/hold, no recommendations, no suitability language |
| Performance | No return computation, comparison, or claims; link to official factsheet instead |
| Transparency | Answers ≤3 sentences + one citation + `Last updated from sources: <date>` |
| Storage | No user data persisted; session-only conversation state |

Treat these as blocking acceptance criteria, not guidelines.

---

## 10. Acceptance Criteria

1. All five pages are loaded from local snapshots; the app runs with no network beyond the LLM call.
2. `chunks.jsonl` exists and each chunk has `scheme`, `field`, `source_url`, `fetched_at`.
3. ChromaDB persists embeddings from all-MiniLM-L6-v2 and can be rebuilt by one command.
4. These queries each return a correct ≤3-sentence answer with the right single citation:
   - expense ratio of each of the 4 schemes
   - exit load of each of the 4 schemes
   - minimum SIP of each of the 4 schemes
   - ELSS lock-in period
   - riskometer of each of the 4 schemes
   - benchmark of each of the 4 schemes
   - "How do I download my capital-gains statement?"
5. Every answer ends with `Last updated from sources: <date>` matching the snapshot date.
6. Advice questions ("Should I buy HDFC Flexi Cap?") return the refusal template + one educational link, and no recommendation.
7. PII patterns (PAN/Aadhaar/account/OTP/email/phone) are refused without being stored or echoed back.
8. Return-comparison questions are refused and linked to the factsheet.
9. An off-corpus scheme question states the coverage limit and links to the AMC overview page.
10. UI shows welcome + 3 chips + disclaimer, bottom input, streaming answers, clickable citations, and is usable on a 375px-wide viewport.
11. No answer contains a number absent from the retrieved context (verified by spot-check of the acceptance queries).

---

## 11. Delivery Plan (staged, per problem statement)

| Phase | Output | Done when |
| --- | --- | --- |
| 0 — Corpus | Snapshots of 5 URLs + manifest | Pages saved with `fetched_at` |
| 1 — Loading | `loader.py`, raw text per page | Text extracted per URL, no internal pages |
| 2 — Chunking | `chunker.py`, `chunks.jsonl` | Field-aware chunks with metadata, spot-checked |
| 3 — Embedding | `embedder.py`, `chroma/` | Index built, rebuildable in one command |
| 4 — Retrieval | `retriever.py` | Top-k with scheme filter + score threshold, logged |
| 5 — Generation + Guardrails | `generator.py`, `guardrails.py` | Acceptable answers with 1 citation; refusals correct |
| 6 — UI | `app.py` | Layout, chips, disclaimer, streaming, citations |
| 7 — QA | Test list from §10 | All acceptance criteria pass |

---

## 12. Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| Page markup changes break the parser | Store raw HTML; parser normalises selectors; refresh path re-fetches and diff-checks |
| Stale facts (expense ratio changes) | `Last updated from sources: <date>` on every answer; re-ingest before demo |
| Model answers from memory | Strict prompt + low temperature + "no numbers outside context" check in QA |
| Guardrail false negatives (advice slip-through) | Intent classifier plus a keyword deny-list as second layer |
| Retrieval picks the wrong scheme | Scheme-name resolver + metadata filter + "not enough info" fallback |
| Groq rate limits during demo | Pre-warm demo questions, cache last good answers, retry/backoff |

---

## 13. Open Questions

1. Framework for UI: Streamlit (fastest) vs FastAPI + minimal HTML/JS (more "Groww-like" polish)?
2. Should the retrieval trace panel be visible in the demo build or hidden behind a toggle?
3. Snapshot storage format: cleaned text only, or raw HTML + cleaned text?
4. Is a fixed "Last updated from sources" date per build acceptable, or must it reflect the newest fetched page?
5. Should the example chips be static or generated from the indexed field list?

---

## 14. Reference Copy

- Disclaimer: **Facts-only. No investment advice.**
- Refusal (advice): "I can only share facts from official scheme pages — not investment advice. You can read the scheme's official page on Groww for details."
- Refusal (performance): "I can't compare or predict returns. The official factsheet has the published numbers."
- No-match: "I couldn't find that in the official Groww pages I cover. Here's the HDFC Mutual Fund overview."
- Answer footer: `Last updated from sources: <DD Mon YYYY>`
