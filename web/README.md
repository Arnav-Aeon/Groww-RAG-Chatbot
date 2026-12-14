# Vercel deployment

Vercel cannot run Streamlit: it has no long-lived server or WebSocket, and its
250 MB function limit is far below this project's ~1.5 GB PyTorch +
sentence-transformers + Chroma runtime. This folder is a **behavioural port** of
the Streamlit app for Vercel's serverless runtime.

The local Streamlit app in `src/` remains the canonical implementation.

## What is the same

- The same five frozen Groww pages, 58 chunks and 14 Dec 2026 snapshot.
- The same `precheck` rules (PII, advice, performance, out-of-corpus), with the
  same refusal copy and the same "no input echo" guarantee.
- The same retrieval contract: scheme aliases, scheme filter, similarity floor,
  4 hits, field-hint boost, `ok | low_confidence | out_of_corpus`.
- The same `postcheck`: exactly one allowed citation, at most three sentences,
  every number grounded in the context, footer from `manifest.fetched_at`.
- The same three chips, welcome copy, double disclaimer, citation card,
  collapsed "Why this answer" trace and 375 px layout.

## What is different

| Local app | Vercel port |
| --- | --- |
| Streamlit | Static HTML/CSS/JS + one WSGI function |
| PyTorch `sentence-transformers` | ONNX Runtime, int8 MiniLM (23 MB) |
| ChromaDB vector store | 58 × 384 matrix in `api/data/chunks.json` |
| Groq Python SDK | Groq REST endpoint via `urllib` |
| True token streaming | Server returns the validated answer, the client reveals it word by word |

The last row is a deliberate trade-off: Vercel's Python runtime buffers WSGI
responses, so the citation and footer are rendered after `postcheck` and the
client animates the prose. Nothing can flicker a link that validation removed.

AC-4 remains **partial (6 of 7)**: the five permitted pages contain no
statement-download instructions, so those queries return the coverage template
and the AMC overview link, exactly as they do locally.

## Layout

```
web/
  api/
    index.py              WSGI app: GET /api/health, POST /api/chat
    rag.py                port of constants + retriever + guardrails
    encoder.py            ONNX MiniLM (mean pool + L2 normalise)
    data/chunks.json      chunk metadata + 384-d vectors (224 KB)
    data/manifest.json    snapshot date / corpus version
    model/                int8 ONNX model + tokenizer (23 MB)
  public/
    index.html, styles.css, app.js
  scripts/
    prepare_assets.py     rebuild chunks.json from Data/chunks.jsonl
    verify_golden.py      35-query offline gate for this code path
    dev_server.py         local static + API server on :8600
  requirements.txt        numpy, onnxruntime, tokenizers
  vercel.json             routes, function limits, CSP
```

## Run locally

```powershell
cd "C:\Users\Arnav Pandita\Documents\rag chatbot"
.\.venv\Scripts\python.exe web\scripts\prepare_assets.py   # only after a corpus refresh
.\.venv\Scripts\python.exe web\scripts\verify_golden.py
.\.venv\Scripts\python.exe web\scripts\dev_server.py       # http://127.0.0.1:8600
```

`dev_server.py` loads the project `.env`, so `GROQ_API_KEY` works without
exporting it.

## Environment variables (Vercel project settings)

| Name | Required | Default |
| --- | --- | --- |
| `GROQ_API_KEY` | yes | — |
| `GROQ_MODEL` | no | `qwen/qwen3.8-27b` |
| `LLM_TEMPERATURE` | no | `0.1` |
| `RETRIEVAL_TOP_K` | no | `4` |
| `RETRIEVAL_MIN_SCORE` | no | `0.35` |

Set them for Production, Preview and Development. Never commit `.env`.

## Deploy

The Vercel API now rejects CLI versions below 47, and the current CLI needs
Node ≥ 22. On this machine Node 18.16.1 is installed, so the deploy ran with a
portable Node 22:

```powershell
# from web/
$node = "$env:TEMP\node22\node-v22.14.0-win-x64"
$env:PATH = "$node;$env:PATH"
npx --yes vercel@latest --prod --yes --token $env:VERCEL_TOKEN
```

`vercel.json` is validated strictly: `functions.api/index.py.includeFiles` must
be a **string**, not an array — hence the single `api/**` value.

Environment variables are created through the REST API with
`POST /v10/projects/{id}/env` (`type: "encrypted"`, every target), which is more
repeatable than the interactive `vercel env add`.

Production URL: <https://groww-rag-chatbot-peach.vercel.app>. The function is
capped at 60 s and 1 GB in `vercel.json`; the cold start loads the 23 MB model
once per instance (~0.9 s warm on the golden set).

## Checks

- `python web\scripts\verify_golden.py` — 28/28 fact routing, 5/5 refusals,
  2/2 coverage gaps, 28/28 citations, 28/28 grounded, 28/28 sentence cap.
- `pytest tests\test_web_port.py -q` — parity against `src.guardrails` and
  `src.retriever`, asset integrity, WSGI health/refusal contract.
- `curl https://<deployment>/api/health` — should report 58 chunks and
  `fetched_at: 2026-12-14`.

## Security

- The API key is read from the environment and never returned by any endpoint.
- `precheck` refuses PII before retrieval; the response's `user_text` is
  `[personal information hidden]` and the raw value is absent from the JSON.
- No query text is logged. Function logs contain only status, rule, scheme,
  top score and latency.
- CSP, `nosniff`, `DENY` framing and a strict referrer policy are set in
  `vercel.json`.
