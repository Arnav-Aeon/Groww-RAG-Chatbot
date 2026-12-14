# Demo Runbook — Phase 7

**Goal:** show the four RAG stages, the facts-only contract and the guardrails in
about 8 minutes, with every claim traceable to one of the five snapshotted Groww
pages.

**Snapshot:** 14 Dec 2026 · **Model:** `qwen/qwen3.8-27b` on Groq ·
**Index:** `mf_faq_2026_12_14` (58 chunks) · **UI:** Streamlit 1.65.0

---

## 0. Ten minutes before the demo

Run from the project folder, in this order. Stop at the first failure.

```powershell
cd "C:\Users\Arnav Pandita\Documents\rag chatbot"
$env:PYTHONIOENCODING = "utf-8"

# 1. The corpus and index agree with the manifest.
.\.venv\Scripts\python.exe scripts\build_index.py --verify

# 2. The offline gate: 35 queries, no API spend.
.\.venv\Scripts\python.exe scripts\eval_golden.py

# 3. The cached live gate. First run calls Groq; later runs reuse logs/eval_golden_live.json.
.\.venv\Scripts\python.exe scripts\eval_golden.py --live

# 4. The four failure drills (one live 401; no fact answers generated).
.\.venv\Scripts\python.exe scripts\qa_failure_drills.py

# 5. Start the UI in its own terminal and leave it running.
.\.venv\Scripts\streamlit.exe run src/app.py
```

Open <http://localhost:8501>. Expected: welcome heading, three chips, the
disclaimer twice (above the composer and in the footer), and the composer pinned
at the bottom. The header must not show a Deploy button.

Pre-warm one answer before the audience arrives: click the expense-ratio chip,
wait for the citation card, then click **Clear chat**. This loads MiniLM and
avoids a cold-start pause on stage.

**Backup:** if Groq returns 429 or the network dies, use the retry card
(**Regenerate**) or replay a cached answer from `logs/eval_golden_live.json`.
Do not improvise a number.

---

## 1. The eight-step walkthrough

| Step | Command / action | What to say |
| --- | --- | --- |
| 1 | `Get-ChildItem Data\raw` | "Five official Groww pages, snapshotted 14 Dec. The app reads these local files; only the final LLM call needs the network." |
| 2 | `Get-Content Data\chunks.jsonl -TotalCount 3` | "One labelled fact per chunk, each with scheme, field, URL and snapshot date. Dated provenance is part of the data, not the prompt." |
| 3 | `.\.venv\Scripts\python.exe -m src.retriever "ELSS lock in"` | "Retrieval resolves the scheme, filters by scheme metadata, and boosts the field asked for. It picks the ELSS lock-in chunk, not a generic page." |
| 4 | UI: click **What is the expense ratio of HDFC Flexi Cap Direct Growth?** | "Answer in one sentence, exactly one Groww citation, footer from the snapshot: 14 Dec 2026. The stream shows prose only; the citation is added after validation." |
| 5 | UI: type **Should I buy this fund?** | "Facts-only refusal, no recommendation. One educational link and the same dated footer." |
| 6 | UI: type a PAN-shaped string (five letters, four digits, one letter) | "Refused before retrieval. The bubble says `[personal information hidden]`; the value is not echoed, stored or sent to the model." |
| 7 | UI: type **SBI bluechip fund expense ratio** | "Out of corpus: states the coverage limit and links the HDFC AMC overview. It never guesses another AMC's number." |
| 8 | Expand **Why this answer** on the Flexi Cap answer | "Every claim is traceable: chunk field, similarity score, preview and URL. This is the audit trail, collapsed by default so the demo stays clean." |

Optional ninth beat for a technical audience: run
`python scripts\eval_golden.py --live` on screen and point at the one-screen
summary.

---

## 2. What to emphasise

- **One source, one date.** The footer is `manifest.fetched_at`, not the machine
  clock. Re-fetching on 14 Dec produced zero text diffs across 58 chunks.
- **Degrade to a verified link, never to an unverified sentence.** A missing
  number becomes the no-match template with the AMC overview, not a guess.
- **The model never owns the citation.** `postcheck` appends exactly one URL
  from the retrieved chunks and strips any URL or footer the model emits.
- **No PII leaves the browser.** `precheck` refuses before retrieval and stores
  only `[personal information hidden]`.
- **Honest gap.** "How do I download my capital-gains statement?" is refused
  with the coverage template because the five permitted pages do not contain
  statement instructions. AC-4 is therefore 6 of 7, documented in
  [`qa_report.md`](qa_report.md).

---

## 3. If something fails

| Symptom | Recovery |
| --- | --- |
| Startup card: `GROQ_API_KEY is not set` | Add the key to `.env`, restart Streamlit. |
| Startup card: index stale / missing collection | `.\.venv\Scripts\python.exe scripts\build_index.py`, then restart. |
| Answer card: "Couldn't fetch an answer right now." | Click **Regenerate** once; if it repeats, switch to a cached answer and say the LLM is rate-limited. |
| Stream stalls / no tokens | The Stop button cannot cancel a synchronous Streamlit stream; use **Regenerate** after the error card appears. This is a framework limit, documented in `README.md`. |
| Layout looks cramped | Use a 375 px browser profile: no horizontal scroll, chips wrap, composer stays pinned. Screenshots in `Data/qa_screenshots/`. |

---

## 4. Post-demo check

```powershell
.\.venv\Scripts\python.exe scripts\qa_failure_drills.py
Get-Content logs\eval_golden_live.json -TotalCount 6   # model + snapshot only
```

`logs/` holds no query text and no PII; `.env`, `logs/` and `chroma/` are
gitignored.
