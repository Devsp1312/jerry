# Jerry

Jerry is Dev Patel's private personal data assistant. This repository holds the **Mac-side
service**: a small Python FastAPI app backed by SQLite (WAL + FTS5) that talks to a **local**
Ollama model. The SwiftUI iPhone app (Chat, Inbox, Search) will call it over Tailscale.

This is the first slice: the service core, with tests that run on Linux. The iPhone app,
SQLCipher encryption, and PDF parsing come later. The warranty lookup backend is a private SearXNG instance (see
[Warranty lookup](#warranty-lookup-searxng)).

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
  Lookups are off until `JERRY_SEARXNG_URL` points at a private SearXNG instance; only GET
  requests to its JSON API are made.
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
| `jerry/searxng.py`, `jerry/warranty_text.py` | SearXNG `WarrantyLookup` backend and warranty-length parsing |
| `deploy/searxng/` | Docker Compose and settings for the private SearXNG instance |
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

## Run at login (launchd)

`deploy/macos/install.sh` installs a user LaunchAgent (`com.devpatel.jerry`) that starts Jerry
at login and restarts it if it crashes. It needs no sudo.

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e .
deploy/macos/install.sh
```

- The bearer token and other settings live in
  `~/Library/Application Support/Jerry/jerry.env` (mode 600, generated on first install, never
  committed). The database is `~/Library/Application Support/Jerry/jerry.db`.
- Logs: `~/Library/Logs/Jerry/jerry.log`.
- The service stays bound to `127.0.0.1`; use `tailscale serve --bg 8787` to reach it.
- SearXNG: keep its secret in a mode-600 file outside the repo, for example
  `~/Library/Application Support/Jerry/searxng.env` containing `SEARXNG_SECRET=<openssl rand -hex 32>`,
  start it with `docker compose --env-file "$HOME/Library/Application Support/Jerry/searxng.env" up -d`
  (the container has `restart: unless-stopped`; Docker Desktop must start at login), then add
  `JERRY_SEARXNG_URL=http://127.0.0.1:8888` to `jerry.env` and re-run `deploy/macos/install.sh`.
- Stop/remove: `deploy/macos/install.sh uninstall` (keeps data and the env file).
- Keeping a lid-closed MacBook awake needs sudo (`sudo pmset -a disablesleep 1`, plus
  `sudo pmset -a sleep 0` on power). The installer never runs sudo; run `pmset -g` to inspect.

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
| `JERRY_SEARXNG_URL` | none | Base URL of SearXNG. Setting it turns warranty lookups on; loopback, `100.64.0.0/10` or `*.ts.net` only |
| `JERRY_SEARXNG_TIMEOUT_S` | `10` | Per-lookup HTTP timeout |
| `JERRY_WEB_LOOKUP_ENABLED` | on if `JERRY_SEARXNG_URL` is set | Set `0` to switch lookups off while keeping the URL |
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
| `GET /v1/activity?limit=&offset=` | Read-only log of every submission, newest first: status (`stored`, `nothing_to_record`, `question`, `skipped_excluded`, `error`), source, and the stored record's facts. Holds no submitted text; `preview` is set only for greetings and questions |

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

## Mac app (live view of submissions)

`mac/JerryMac` is a native SwiftUI window plus menu bar item that polls the local service and
shows each submission newest first with status, extracted facts, inbox questions and calendar
events, plus search. It reads the bearer token from `jerry.env` (Keychain fallback) and shares
its API models and client with the iPhone app. Build and install:

```bash
cd mac/JerryMac && xcodegen generate
xcodebuild -project JerryMac.xcodeproj -scheme JerryMac -configuration Release \
  -derivedDataPath build build
cp -R build/Build/Products/Release/Jerry.app ~/Applications/
```

`Jerry --self-check` prints what the app would show (never the token) and exits.

## Warranty lookup (SearXNG)

For durable purchases with a brand, Jerry can look up the manufacturer warranty length through
a SearXNG instance you run yourself. It is off unless `JERRY_SEARXNG_URL` is set.

```bash
cd deploy/searxng
export SEARXNG_SECRET="$(openssl rand -hex 32)"
docker compose up -d                       # listens on 127.0.0.1:8888 only
curl -s 'http://127.0.0.1:8888/search?q=sony+warranty&format=json' | head -c 200

export JERRY_SEARXNG_URL=http://127.0.0.1:8888   # then restart jerry-api / the email worker
```

`deploy/searxng/settings.yml` enables the JSON format and turns off the bot limiter, metrics,
autocomplete and favicon lookups. SearXNG still queries public search engines on Jerry's
behalf; Jerry only ever sends it the query below. To run SearXNG on another tailnet machine, set
`JERRY_SEARXNG_URL` to its `100.x.y.z` address or `*.ts.net` name (for example behind
`tailscale serve`). Any other host, including LAN and public addresses, is refused at startup.

What goes out, and what comes back:

- One `GET /search?q=...&format=json` per item, never a POST, login, form or click. Redirects
  and proxy environment variables are ignored, so the request only reaches the configured host.
- The query is the allowlisted `"{brand} {model} {product} warranty length"`, built from the
  item's brand, model and name only. The backend re-checks the shape before sending and refuses
  anything with an `@`, long digit runs, card or account data, or other characters.
- Every attempt is recorded in `egress_log` with outcome `found`, `not_found` or `error`.
- Result titles and snippets are scanned for a warranty length ("1 year limited warranty",
  "24 months"). Only results that mention the brand count; ranges, extended plans, return windows
  and lifetime warranties are ignored. The best match yields a length in months, the source URL
  and a confidence:
  - `high`: two sites agree, or a matching first-party page, with nothing contradicting it.
  - `medium`: one matching page, or a clear majority. Stored as an unverified `web_lookup`
    warranty with its source URL.
  - `low`: a weak match, a tie or conflicting results. Not stored.
- If nothing is found, or the match is `low`, Jerry creates an Inbox question
  (`warranty_months`) asking how long the warranty is, with the low-confidence hint offered as a
  suggestion. Answering with "2 years", "18 months" or "24" stores a verified warranty and its
  expiry event. If SearXNG is unreachable the lookup is logged as `error` and no question is
  created.

## Email ingestion

`jerry/email_worker.py` polls one mailbox folder over IMAP (SSL, read-only) and sends each new
message through the same pipeline as typed text. It runs as its own launchd job,
`com.devpatel.jerry.email`, next to the API job.

Setup on the Mac (no sudo; the API keeps running):

1. Make a dedicated mailbox and forward order emails to it (Gmail, iCloud and Outlook all work).
   Turn on two-step verification and create an **app password** (Gmail: Google Account >
   Security > App passwords). The normal account password will not work.
2. Optional: create a folder or label such as `Receipts` and filter forwarded mail into it.
   Otherwise use `INBOX`.
3. In `~/Code/jerry` run `deploy/macos/setup-email.sh`. It asks for the IMAP host, the mailbox
   address, the folder and the app password (typing is hidden), writes them to `jerry.env`
   (mode 600), tests the login, and only then installs and starts the worker. A failed test
   restores the old file and installs nothing.
4. Check it: open the Email page in the Jerry Mac app, or `GET /v1/email/status`.

Other commands: `setup-email.sh --check` (test the saved login), `--install-only` (start the
idle worker without credentials, status shows `not_configured`), `--remove` (stop it and delete
the mailbox settings). Logs: `~/Library/Logs/Jerry/email-worker.log`.

The worker opens the folder read-only, fetches headers first, and skips any message whose
`Message-ID` hash is already in `ingested_dedup` (stored as a salted SHA-256, never the ID).
New messages are converted to text in memory and sent through the pipeline; the raw message is
discarded. Each message appears in `GET /v1/activity` with source `email`. If the local model is
down, the poll stops and retries next interval. The worker records only counts and a state word
(`not_configured`, `ok`, `error`) in the database, never message content or the account password.

Limits: PDF and other attachments are ignored, the password lives in `jerry.env` rather than
Keychain, and a crash between storing a record and writing its dedup row could ingest that one
email twice.

## Currency

Jerry handles USD and INR only. Order of precedence: markers in the submitted text (`$`, `US$`,
`USD` mean USD; `₹`, `Rs`, `Rs.`, `INR`, "rupees" mean INR), then the model's currency if it is
USD or INR, then `JERRY_DEFAULT_CURRENCY` (USD unless set to INR). Anything else (euros,
pounds, CAD, a mix of $ and ₹, or an amount with no currency at all) is stored with the default
and creates an Inbox question "USD or INR?"; answers other than USD/INR are refused. The apps
show `$1,234.50` and `₹1,23,456.00` (Indian digit grouping).

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The suite uses a mock LLM, a fake mailbox and an in-process fake SearXNG HTTP server, so it
needs no Ollama, Docker, network or Mac.
