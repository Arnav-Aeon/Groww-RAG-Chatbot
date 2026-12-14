# Field Inventory — Corpus Snapshot

**Phase:** 0/2 gate document; provenance refreshed in Phase 7
**Snapshot:** `Data/manifest.json`, `corpus_version 2026-12-14T10:52:40Z`
**Method:** read each saved page in `Data/raw/<doc_id>.html`; facts live in the
`__NEXT_DATA__` payload. For the four scheme pages the detail object is
`props.pageProps.mfServerSideData`; for the AMC page it is
`props.pageProps.amcMainPageData[*].content[*]`.
**Status:** all 5 pages HTTP 200, 250k–530k chars each.

---

## 1. Extraction verdict (resolves the Phase 0 "JS-rendered" risk)

Groww serves the scheme data in `__NEXT_DATA__` JSON. Measured on the snapshot
during Phase 1:

| Extractor | Result on a scheme page | Verdict |
| --- | --- | --- |
| `next_data` (`props.pageProps.mfServerSideData`) | 717–739 chars of typed label/value facts | **used** |
| `readability` | 139 chars — only the scheme objective | too thin, rejected |
| `body` | 19k–22k chars, but 121 `%` tokens incl. returns, "Similar funds", "SIP calculator", other scheme names | contaminated, rejected |

**Consequence:** the JSON path is not merely *preferred* — it is the only
acceptable source. `src/loader.py` therefore rejects a fallback extraction that
contains cross-sell chrome (`CONTAMINATION_MARKERS`), because a prose dump would
push out-of-scope schemes and performance numbers into the corpus (PRD §5, §9).
If the JSON path ever breaks, the loader fails loudly instead of degrading
quietly. The plan's "data only in JS payload" risk is **closed**.

---

## 2. Per-page field matrix

Values below are as stored in the snapshot; they are the numbers the assistant
will be expected to quote. `.` = field not present on that page.

| Field (chunk vocabulary) | JSON source key | large_cap | flexi_cap | elss | mid_cap |
| --- | --- | --- | --- | --- | --- |
| scheme name | `scheme_name` | HDFC Large Cap Fund Direct Growth | HDFC Flexi Cap Direct Plan Growth | HDFC ELSS Tax Saver Fund Direct Plan Growth | HDFC Mid Cap Fund Direct Growth |
| `expense_ratio` | `expense_ratio` | 1.0 | 0.74 | 1.18 | 0.73 |
| (base) | `base_expense_ratio` | 0.81 | 0.56 | 0.96 | 0.59 |
| `exit_load` | `exit_load` | Exit load of 1% if redeemed within 1 year | Exit load of 1% if redeemed within 1 year | **Nil** | Exit load of 1% if redeemed within 1 year. |
| `min_sip` | `min_sip_investment` | 100 | 100 | **500** | 100 |
| `min_investment` | `min_investment_amount` | 100 | 100 | **500** | 100 |
| `lock_in` | `additional_details.lock_in_yrs` | . | . | **3** | . |
| `riskometer` | `nfo_risk` | Moderately High Riskometer | Moderately High | Moderately High | Moderately High |
| `benchmark` | `benchmark` / `benchmark_name` | NIFTY 100 TRI | NIFTY 500 TRI | NIFTY 500 TRI | NIFTY Midcap 150 TRI |
| `fund_manager` | `fund_manager` | Prashant Jain | Prashant Jain | Vinay Kulkarni | Chirag Setalvad |
| `nav` | `nav` | 1300.145 | 2472.978 | 1605.834 | 233.351 |
| `aum` | `aum` | 41863.23 | 124983.04 | 16845.53 | 109847.79 |
| `launch_date` | `launch_date` | 01-Jan-2013 | 01-Jan-2013 | 01-Jan-2013 | 01-Jan-2013 |
| category | `category` / `sub_category` | Equity / Large Cap | Equity / Flexi Cap | Equity / ELSS | Equity / Mid Cap |
| `statement_download` | — | **absent** | **absent** | **absent** | **absent** |

### AMC overview page

`amcMainPageData` holds AMC-level facts, not a flat scheme record:

| Item | Path | Value |
| --- | --- | --- |
| AMC name | `amc_info.name` / `fund_house` | HDFC Mutual Fund |
| AMC AUM | `amc_info.aum` | 1001290.28480258 |
| AMC launch | `amc_info.launch_date` | 1999-12-09 |
| AMC description | `amc_info.description` | "HDFC Mutual Fund started their mutual fund on 30/06/2000…" |
| AMC contact | `amc_info.email`, `amc_info.phone` | corporate, not chunked (see §5.4) |
| Scheme cards | `amcMainPageData[2].content[*]` | ~15 **other** HDFC schemes (Pharma, Sectoral, etc.) |

---

## 3. Answers to AC-4, field by field

| AC-4 question | Answerable? | Notes |
| --- | --- | --- |
| Expense ratio, all 4 schemes | ✅ | two values exist per scheme (`expense_ratio`, `base_expense_ratio`) — see §5.1 |
| Exit load, all 4 schemes | ✅ | ELSS is `Nil`, phrased in one token |
| Minimum SIP, all 4 schemes | ✅ | ₹100 for three, ₹500 for ELSS; units are not in the JSON value |
| ELSS lock-in | ✅ | `additional_details.lock_in_yrs = 3` |
| Riskometer, all 4 schemes | ✅ | from `nfo_risk`; two phrasings (`… Riskometer` vs bare) |
| Benchmark, all 4 schemes | ✅ | short code (`NIFTY 100 TRI`) and long name both present |
| "How do I download my capital-gains statement?" | ❌ | **see §4 — the Phase 0 gate item** |

---

## 4. Gate item: the statement-download gap is real

Hard evidence, not a guess:

| Page | `statement` hits | `capital gain` hits |
| --- | --- | --- |
| amc_overview | 0 | 0 |
| large_cap | 0 | 2 (only the tax-help definition: "A percentage of your capital gains payable to the government…") |
| flexi_cap | 0 | 2 (same tax-help text) |
| elss | 0 | 2 (same) |
| mid_cap | 0 | 2 (same) |

No page in the permitted corpus explains how to download a capital-gains or
account statement. The `capital gain` hits are a generic tax glossary, not
process instructions.

**Therefore PRD AC-4 cannot be satisfied for that one query from these five
pages.** Per the Phase 0 gate, choosing an option:

- **(a)** not possible — the content is not on the AMC overview page;
- **(b)** requires your approval to add Groww's statement/help URL as a sixth
  permitted page (a scope change to PRD §5);
- **(c)** documented gap: the query returns the coverage/no-match template with
  the AMC overview link, and AC-4 is recorded as **partially met (6 of 7
  questions)**.

**Status: closed at Phase 7 (14 Dec 2026) — option (c), documented gap.** Adding
a sixth Groww URL is a scope change to PRD §5 and was not taken. AC-4 is recorded
as **partially met (6 of 7)** in [`qa_report.md`](qa_report.md).

Working state: `src/chunker.py` emits **no** `statement_download` chunk, so no
statement facts exist and the query falls through to the coverage/no-match
template with the AMC overview link. Nothing may improvise a process answer.

If option (b) is taken later, the only change needed is one entry in
`src/constants.py` plus a re-fetch — nothing downstream assumes five pages.

---

## 5. Gotchas for Phase 2 (chunking)

### 5.1 Two expense ratios per scheme
`expense_ratio` (e.g. 1.0) and `base_expense_ratio` (0.81) differ on every
scheme. Emit **both**, labelled distinctly (`Expense ratio` and
`Base expense ratio`). Do not pick one silently — a user asking "expense ratio"
should get the page's headline figure, and the two labels must stay citable.

### 5.2 Units live outside the values
`aum: 124983.04` means ₹1,24,983 crore; `min_sip_investment: 100` means ₹100;
`expense_ratio: 0.74` means 0.74%. The chunk text must therefore be built with
Groww's own displayed phrasing (`₹`, `Cr`, `%`), and those formatted strings are
the ones the AC-11 numeric check must allow. This is the single most likely
source of AC-11 false failures — settle the formatting in Phase 2, not Phase 5B.

### 5.3 Lock-in exists only for ELSS
`additional_details.lock_in_yrs = 3`. No other scheme has a `lock_in` key.
Absent means absent — emit nothing for the other three (implementation.md
Phase 2 watch-out). The `blocked_reason` key on each page is `None` and is
**not** a lock-in field; do not map it.

### 5.4 AMC page contains other schemes' cards
`amcMainPageData[2].content[*]` lists ~15 HDFC schemes (Pharma, Sectoral,
Thematic, …) with their own expense ratios and exit loads. Chunking these as
per-scheme facts would put out-of-scope schemes (not in PRD §5) into the
retrievable corpus and cause cross-scheme blending. **Treat the AMC page as one
`amc_overview` chunk** (name, AUM, launch, description) and drop the scheme
cards.

### 5.5 AMC contact details
`amc_info.email` / `amc_info.phone` are corporate public data, not user PII, but
they are out of scope as answers. Exclude them from chunks so the model is never
tempted to emit contact strings.

### 5.6 `launch_date` is identical on all four schemes
All four read `01-Jan-2013`. That is what the page states, so it is citable, but
it looks like a Groww template default rather than four coincidences — do not
build any demo narrative on it, and do not "fix" it.

### 5.7 Riskometer phrasing is inconsistent
`nfo_risk` = `Moderately High Riskometer` on large cap, `Moderately High` on the
others. Normalise the trailing word out of the value, keep the level string
verbatim.

---

## 6. Snapshot provenance

| doc_id | HTTP | HTML chars | text chars | fetched_at (UTC) |
| --- | --- | --- | --- | --- |
| hdfc_amc_overview | 200 | 252,237 | 330 | 2026-12-14T10:52:39Z |
| hdfc_large_cap | 200 | 480,660 | 717 | 2026-12-14T10:52:39Z |
| hdfc_flexi_cap | 200 | 529,617 | 739 | 2026-12-14T10:52:39Z |
| hdfc_elss | 200 | 463,552 | 733 | 2026-12-14T10:52:39Z |
| hdfc_mid_cap | 200 | 512,661 | 725 | 2026-12-14T10:52:39Z |

Corpus re-fetched during Phase 7 (2026-12-14); all five pages returned HTTP 200.
The four scheme pages are byte-identical to the Phase 6 snapshot; the AMC
overview grew by 1,616 HTML characters but its extracted text is unchanged.
`chunks.jsonl` stayed at 58 rows with **zero text diffs**, so every fact in §2
still holds. `corpus_version 2026-12-14T10:52:40Z`.

`Last updated from sources:` for this build is **14 Dec 2026**, from
`manifest.fetched_at`. Phase 5A/5B must read this value, never the machine clock.
