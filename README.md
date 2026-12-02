# Jerry

Jerry is Dev Patel's private personal data assistant. This repository holds the **Mac-side
service**: a small Python FastAPI app backed by SQLite (WAL + FTS5) that talks to a **local**
Ollama model. The SwiftUI iPhone app (Chat, Inbox, Search) will call it over Tailscale.

This is the first slice: the service core, with tests that run on Linux. The iPhone app,
SQLCipher encryption, the real web-search backend and PDF parsing come later.

## Principles

- **Local AI only.** Extraction and Q&A run on Ollama on this machine. Settings reject a
  non-local `JERRY_OLLAMA_URL` unless you opt in explicitly.
- **Facts only.** Raw emails, files and images are never stored. Text is held in memory during
  extraction and only extracted fields are written.
- **Exclusion gate.** Before anything is stored (and again on model output), card numbers
  (Luhn-valid, 13-19 digits) are masked down to the last four digits, CVVs are masked, and
  bank/brokerage statements, account/routing numbers, SSNs and government IDs, passwords and
  2FA codes, and medical records are rejected with "Skipped excluded document".
- **Read-only web lookups.** The only thing that may leave the machine is a query built from
  an allowlist: `"{brand} {model} {product} warranty length"`. No merchant, price, date,
  order number or personal detail. Every outbound query is logged in the `egress_log` table.
  Lookups are off by default (`JERRY_WEB_LOOKUP_ENABLED`) and no search backend is wired in yet.
- **No proactive messages.** Jerry only responds to requests and creates inbox questions
  that Dev opens himself.
- **Loopback only.** The API binds to `127.0.0.1`; expose it with `tailscale serve`.

## Layout

| Path | Purpose |
| --- | --- |
| `jerry/config.py` | `JERRY_*` environment configuration |
| `jerry/db.py`, `jerry/migrations/` | SQLite connection (WAL, foreign keys) and SQL migrations |
| `jerry/privacy.py` | Exclusion gate (Luhn, CVV, document classifier) |
| `jerry/dates.py` | Relative date resolution from the submission time |
| `jerry/llm.py` | `LLMClient` protocol, `OllamaClient`, `MockLLMClient` |
| `jerry/extraction.py` | Extraction prompt, strict validation, normalization |
| `jerry/enrichment.py` | Scrubbed warranty query, `WarrantyLookup` interface, egress log |
| `jerry/questions.py`, `jerry/inbox.py` | Inbox question generation and answering |
| `jerry/pipeline.py` | gate -> extract -> persist -> enrich -> questions |
| `jerry/search.py` | FTS5 search and grounded Q&A |
| `jerry/api.py`, `jerry/main.py` | HTTP API and entry point |
| `jerry/email_worker.py` | IMAP ingestion worker with Message-ID dedup |

## Setup (macOS)

Requires Python 3.11+ and [Ollama](https://ollama.com).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

ollama pull qwen3.5:9b          # ~6 GB; fits a 16 GB MacBook Air with headroom
export OLLAMA_KEEP_ALIVE=10m    # set for the Ollama server so the model unloads when idle

export JERRY_API_TOKEN="$(openssl rand -hex 32)"   # keep this; the iPhone app sends it
python -m jerry.main            # or: jerry-api
```

The API listens on `http://127.0.0.1:8787` (interactive docs at `/docs`). To reach it from the
iPhone over the tailnet:

```bash
tailscale serve --bg 8787
```

Keep one model loaded and the context at 8K (`JERRY_OLLAMA_NUM_CTX`) on a 16 GB machine.
A lid-closed MacBook Air sleeps unless configured otherwise; see the plan's risk notes.

## Configuration

All settings are environment variables.

| Variable | Default | Notes |
| --- | --- | --- |
| `JERRY_API_TOKEN` | none | Bearer token. Required unless `JERRY_DISABLE_AUTH=1` |
| `JERRY_DISABLE_AUTH` | `0` | Development only |
| `JERRY_DB_PATH` | `data/jerry.db` | Created with `chmod 600` |
| `JERRY_HOST` / `JERRY_PORT` | `127.0.0.1` / `8787` | Host must be loopback |
| `JERRY_TIMEZONE` | `America/New_York` | Used for "yesterday" and naive timestamps |
| `JERRY_DEFAULT_CURRENCY` | `USD` | |
| `JERRY_CONFIDENCE_THRESHOLD` | `0.6` | Below this, Jerry asks Dev to confirm fields |
| `JERRY_OLLAMA_URL` | `http://127.0.0.1:11434` | Must be local unless `JERRY_OLLAMA_ALLOW_NONLOCAL=1` |
| `JERRY_OLLAMA_MODEL` | `qwen3.5:9b` | `qwen2.5:7b-instruct` is a lighter fallback |
| `JERRY_OLLAMA_NUM_CTX` | `8192` | |
| `JERRY_OLLAMA_KEEP_ALIVE` | `10m` | Sent with each request |
| `JERRY_OLLAMA_TIMEOUT_S` | `120` | |
| `JERRY_WEB_LOOKUP_ENABLED` | `0` | Enables scrubbed warranty lookups (needs a backend) |
| `JERRY_IMAP_HOST`, `JERRY_IMAP_PORT` | none / `993` | Dedicated mailbox |
| `JERRY_IMAP_USER`, `JERRY_IMAP_PASSWORD` | none | Use an app-specific password |
| `JERRY_IMAP_FOLDER` | `Receipts` | Single folder polled read-only |
| `JERRY_IMAP_LOOKBACK_DAYS` | `30` | |
| `JERRY_IMAP_POLL_INTERVAL_S` | `300` | |
| `JERRY_MAX_INPUT_CHARS` | `50000` | Input is truncated beyond this |

## API

Every route except `/healthz` needs `Authorization: Bearer $JERRY_API_TOKEN`.

| Method and path | Purpose |
| --- | --- |
| `POST /v1/submit` | `{"text": "...", "submitted_at": "<ISO, optional>", "source_type": "text"}`. Returns the stored record and any inbox questions, or `skipped_excluded` |
| `GET /v1/records/{id}` | Record with items, warranties, calendar events and questions |
| `GET /v1/inbox?status=open` | List inbox questions (`open`, `answered`, `dismissed`) |
| `POST /v1/inbox/{id}/answer` | `{"value": "..."}`; updates the record and recomputes dependent dates |
| `POST /v1/inbox/{id}/dismiss` | Close a question without answering |
| `GET /v1/search?q=&category=&date_from=&date_to=&limit=` | FTS5 search; a blank `q` lists recent records |
| `POST /v1/ask` | `{"question": "..."}`; answers from matching stored facts using the local model |

```bash
curl -s -H "Authorization: Bearer $JERRY_API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"text": "oil change yesterday at Jiffy Lube $89"}' http://127.0.0.1:8787/v1/submit

curl -s -H "Authorization: Bearer $JERRY_API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"question": "when was my oil change"}' http://127.0.0.1:8787/v1/ask
```

Relative dates ("yesterday", "last Friday", "3 days ago") are resolved in Python from
`submitted_at` in Dev's timezone; the model only copies the phrase. Delivery ETAs, return
deadlines and warranty expiries produce `events` rows in `pending_write` state for the iPhone
to confirm and write with EventKit.

## Email ingestion

Forward order emails to a dedicated mailbox with a `Receipts` folder, then run:

```bash
export JERRY_IMAP_HOST=imap.example.com JERRY_IMAP_USER=jerry@example.com
export JERRY_IMAP_PASSWORD='app-specific-password'
python -m jerry.email_worker     # or: jerry-email-worker
```

The worker opens the folder read-only, fetches headers first, and skips any message whose
`Message-ID` hash is already in `ingested_dedup` (stored as a salted SHA-256, never the ID).
New messages are converted to text in memory and sent through the same pipeline; the raw
message is discarded. If the local model is down, the poll stops and retries next interval.

Skeleton limits: PDF and other attachments are ignored, the password comes from the
environment rather than Keychain, and a crash between storing a record and writing its
dedup row could ingest that one email twice.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite uses a mock LLM and fake mailbox, so it needs no Ollama, network or Mac.
