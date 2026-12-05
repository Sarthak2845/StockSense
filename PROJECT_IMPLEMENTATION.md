# Project Explainer

StockSense keeps one inventory ledger for a small seller taking orders from Amazon, Flipkart, a website, and a shop counter. When channels compete for the last unit, the processor decides which order can keep it and records the compensating cancellation and its reason. The seller sees the stock ledger, decisions, and allocation suggestions in one dashboard. The four channels in this repository are local simulators. The [PRD](<StockSense — PRD & Implementation Plan.md>) covers the broader project and the [project report](docs/report.md) covers the literature and evaluation.

## Architecture

```mermaid
flowchart LR
  channels["Four simulated channels"]
  intake["Node.js / Express intake"]
  redis[("Redis duplicate keys")]
  rabbit[("RabbitMQ events + dead-letter queue")]
  workers["Two Python processors"]
  postgres[("PostgreSQL ledger, snapshot, and decisions")]
  notify["Channel stock notifier"]
  replay["Daily Python replay job"]
  index["RAG indexer and MiniLM CPU embedding service"]
  provider["Optional hosted chat or local Ollama"]
  api["FastAPI HTTP and WebSocket"]
  web["Seller dashboard"]
  channels -->|"Signed webhooks and staff JWT"| intake
  intake --> redis
  intake -->|"Publish with confirms"| rabbit
  rabbit --> workers
  workers -->|"Lock SKU, append events, commit"| postgres
  postgres -->|"Pending versions"| notify
  notify -->|"PUT channel-specific stock"| channels
  postgres -->|"Committed notifications"| api
  postgres <-->|"History and suggestions"| replay
  postgres <-->|"Event, conflict, drift and policy vectors"| index
  api <-->|"Queries and owner transactions"| postgres
  api -->|"Question embedding"| index
  api -->|"Selected evidence and question when configured"| provider
  web <-->|"Same-origin HTTP and authenticated WebSocket"| api
```

```mermaid
sequenceDiagram
  participant C as Channel
  participant I as Intake
  participant Q as RabbitMQ
  participant W as Processor
  participant P as PostgreSQL
  participant D as Dashboard API
  participant N as Notifier
  C->>I: Signed sale
  I->>Q: Publish normalized event and wait for confirm
  I-->>C: HTTP 202
  Q->>W: Deliver
  W->>P: Lock stock, deduplicate, append events, update projection
  Note over W,P: Conflicts and pending stock pushes join the transaction
  P-->>W: Commit
  W-->>Q: Acknowledge
  P-->>D: Notify WebSocket subscribers
  P-->>N: Make stock revision visible
  N->>C: PUT current sellable quantity
```

## Components and interfaces

| Area | Source | Responsibilities and entry points |
| --- | --- | --- |
| Intake | [intake](intake/), [event contract](docs/event-contract.md) | Normalizes signed `POST /webhooks/{amazon,flipkart,website}` and JWT-authenticated `POST /pos/sale`. Redis filters recent duplicates and RabbitMQ confirms publication. |
| Processor | [worker](processor/worker.py), [store](processor/store.py), [scoring](processor/conflicts.py) | Competing consumers apply events under a snapshot row lock. Uniqueness on channel and external event ID prevents repeated effects after redelivery. Scores use margin, customer value, channel penalty, and lateness. |
| Data | [migrations](db/migrations/), [seed](db/seed.sql), [checks](db/checks.sql) | `events` is append-only and authoritative. Snapshot on-hand equals the sum of signed quantities. Decisions live in `conflicts`, `drifts`, `suggestions`, and `allocation_rules`. The RAG schema uses pgvector. |
| API and auth | [API](api/main.py), [auth](api/auth.py), [products](api/routes/products.py) | `POST /auth/login` issues a one-hour HS256 token. Owners and staff can read products, event history, historical stock and conflicts. Owners can `POST /products/{id}/restock` with positive quantity and an optional note and idempotency key. |
| Dashboard | [dashboard](dashboard/), [socket](api/routes/live.py) | `/` serves the browser UI. `/ws` accepts `{"token":"<dashboard JWT>"}` as the first message, then relays `stock_changed`, `conflict`, `drift`, and `suggestion` notifications. The browser reloads the API views on reconnect. |
| Simulators | [channel service](simulators/channel.py), [sender](simulators/send.py) | `GET /{channel}/stock`, `PUT /{channel}/stock/{sku}`, and `POST /{channel}/chaos`. Scenarios cover duplicates, a last-unit race, delay, drift, and a website cancellation arriving before its sale. Channel state persists in a SQLite volume. |
| Channel delivery | [notifier](api/notifier.py), [triggers](db/migrations/003_live_inventory.sql) | Polls the latest pending revision per product every 250 ms and sends quantities in parallel. A successful delivery removes only the version that was sent. A stale version cannot roll a channel back. |
| Intelligence | [replay](api/intelligence/replay.py), [generator](api/intelligence/suggest.py), [routes](api/routes/suggestions.py) | Estimates changes from new rules on the last 30 days of demand, records evidence, and surfaces candidates that reduce lost margin. Owners use `GET /suggestions` and `POST /suggestions/{id}/{approve,reject}`. |
| What-if | [route](api/routes/whatif.py), [history loader](api/intelligence/history.py) | `POST /whatif` accepts a product, channel, reservation or daily cap, and inclusive UTC dates. Owner-only comparison reads the current rules and one history snapshot. |
| Sourced assistant | [assistant route](api/routes/ask.py), [indexer](api/intelligence/rag_index.py), [policy notes](docs/policies/) | The optional Compose profile embeds records into PostgreSQL and serves `POST /ask` and authenticated source detail links for staff and owners in English, Hindi, or Marathi. |

Offered stock for each channel is on-hand minus reservations for other channels, with a minimum of zero. Unreserved stock subtracts all active reservations. Replay reconstructs sale attempts from historical events, uses the original requested quantity where stored, and recomputes availability-driven cancellations. It uses chronological first-fit and can differ from the live worker's score-based replacements. It assumes the same demand under each policy.

## Setup and operations

The local stack uses Docker Compose v2, Node.js for intake, Python 3.12 for application containers, PostgreSQL 16 with pgvector, Redis 7.4, RabbitMQ 3.13, and static HTML, CSS, and JavaScript. Host-side simulator scripts require Python 3.11 or later. Set passwords and signing keys in `.env` using the [template](.env.example).

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose ps
```

Open `http://127.0.0.1:8000/`. At startup, the API seeds or rotates the two bcrypt hashes from `DASHBOARD_OWNER_PASSWORD` and `DASHBOARD_STAFF_PASSWORD`. Leaving a variable empty preserves an existing hash. The POS and API share `JWT_SECRET`. Simulator operations are for an isolated local network and bind to loopback on the host. Production deployment needs TLS, scoped credentials, rate limiting, real marketplace credentials, and tenant boundaries.

Postgres initializes a fresh volume with migrations and optional seed data. For a Phase 1 database, apply the idempotent upgrades on the running database before replacing app containers. Replace the database and role if configured differently.

```sh
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/migrations/002_users.sql
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/migrations/003_live_inventory.sql
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/migrations/004_rag.sql
```

The suggestions service runs on startup and every 24 hours. For a disposable demo database, install the five-day sample and generate suggestions immediately.

```sh
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/demo_suggestions.sql
docker compose exec -T suggestions python -m intelligence.suggest --once
docker compose logs -f processor notifier suggestions
```

### Assistant profile

Set a distinct `RAG_READER_PASSWORD` in `.env`. On an existing volume, recreate the Postgres container so it receives the new environment, then run `docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/configure_rag_reader.sql`. This updates the password of the dedicated account without changing inventory. First startup on a fresh volume does this automatically.

```sh
docker compose --profile rag up -d --build --wait
docker compose --profile rag logs -f rag-embedder rag-index
```

The embedder downloads the pinned CPU model at first startup and caches it in the `ragmodels` volume. The writer processes history and policy paragraphs in batches, reusing vectors for unchanged fingerprints. It scans every minute, so recently committed records can take about one cycle to appear. The reader filters by explicit SKU and order references before ranking up to eight results by cosine distance. A stock total, cancellation count, conflict count, or lost-margin query uses fixed parameterized SQL. The reader can select only the relevant tables and columns, and the model has no database connection or tools. [MiniLM model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)

The default localized answer path uses indexed text and structured fields and keeps data local. To enable generated text, provide `RAG_CHAT_URL` and `RAG_CHAT_MODEL` and an API key if required. `RAG_OLLAMA_URL` and `RAG_OLLAMA_MODEL` configure a local fallback. The endpoints use the `/v1` base URL. Configured hosted inference receives the question and selected short evidence excerpts. Index records exclude raw event payloads and customer data, but include SKUs and order references. [Ollama compatibility documentation](https://docs.ollama.com/api/openai-compatibility)

## Decisions and fixes

- **Owner restock.** The API writes the internal event and the stock projection in one transaction using the worker's SKU row lock. It records the actor. A repeated `Idempotency-Key` returns the existing event and a changed payload for the same key returns 409. [Restock](api/routes/products.py)
- **After-commit updates.** PostgreSQL persists a stock delivery revision in the same transaction as the inventory change. This closes the gap between ledger commit and external publication without adding a broker or an HTTP request to the worker transaction. The latest revision per SKU supersedes intermediate revisions. Dashboard notifications are transient and the browser reloads from HTTP on reconnect. [Migration](db/migrations/003_live_inventory.sql) · [PostgreSQL NOTIFY](https://www.postgresql.org/docs/current/sql-notify.html)
- **Isolating consecutive races.** The existing two-second lookback allowed a previous winner to compete after a restock added a new unit. The worker limits candidates to sales since the latest positive restock. The regression places two rounds inside one conflict window and checks that only a sale in the second round is replaced. [Candidate query](processor/store.py) · [Regression](processor/tests/test_store_db.py)
- **Owner-reviewed allocation.** Daily generation serializes concurrent executions, retains one pending candidate per product and channel, and skips identical evidence after review. Owner approval locks the suggestion and stock, records the actor, and replaces the active reservation for that channel. [Job](api/intelligence/suggest.py) · [Approval](api/routes/suggestions.py)
- **Reservation enforcement.** When a challenger tries to take stock from recent sales, reclaimed units must cover reservations for other channels before the challenger can use any of them. Conflicts caused by that limit record the reservation as the reason. [Worker](processor/store.py) · [Scoring](processor/conflicts.py)
- **Shared replay inputs.** Suggestions and custom rules both reconstruct opening stock and held orders from committed history. A reservation replaces the existing reservation for that product and channel in the trial. A cap limits accepted units per UTC day, with the whole order declined when it exceeds the remaining allowance. Caps are simulation-only. [History](api/intelligence/history.py) · [Replay](api/intelligence/replay.py)
- **Assistant fallback and evidence.** The hosted provider is optional. Source IDs come from a validated set of retrieved records, and known order IDs and SKUs narrow the search. Translated answers use the same evidence IDs. MiniLM indexes English text, so free-form Hindi and Marathi retrieval is strongest for recognized inventory intents and explicit order or SKU references. [Assistant](api/intelligence/rag_answer.py)
- **Windows evaluator output.** The scorer reached the Hindi case but could not print its question to a Windows-1252 console. The scorer now escapes characters the output stream cannot represent, while UTF-8 consoles and JSON responses preserve the original text. A Windows-1252 output smoke check passed. [Evaluator](api/intelligence/rag_eval.py)

## Verification and open work

```sh
# From the repository root after installing the API and processor requirements.
python -m pytest api/tests
python -m pytest processor/tests
python simulators/phase1_gate.py --crash --count 1000 --duplicates 0.2 --rate 60
python simulators/race_gate.py
python simulators/live_gate.py
python simulators/suggestion_gate.py
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U stocksense -d stocksense -f /db/rag_eval.sql
docker compose exec -T api python -m intelligence.rag_index --once
docker compose exec -T api python -m intelligence.rag_eval
```

Run the gates on a dedicated seeded Compose stack without concurrent traffic or active reservations on TIN-8IN. The crash gate kills both workers during accepted traffic, compares unique sales against the ledger, and checks the snapshot invariant. The race gate verifies four sale attempts, one kept sale, three explained cancellations, and zero remaining units per round. The live gate measures a signed sale reaching the WebSocket and all four channel simulators. The suggestion gate runs the same three orders before and after approving a two-unit reservation for Amazon. The [CI workflow](.github/workflows/ci.yml) records gate output.

The [report](docs/report.md) records local service and browser results. The 41 intake, 18 API, and 31 processor tests passed locally. The database suites used native PostgreSQL with a test-only stand-in for the vector field. The Docker RAG gate passed 10 of 10 questions with actual MiniLM and pgvector, checked source lookups, and found zero changed rows on the second indexing pass. Run the synthetic evaluation on a dedicated stack with the default localization path. The [CI workflow](.github/workflows/ci.yml) runs these gates, and [PR #44](https://github.com/Sarthak2845/StockSense/pull/44) links the latest Compose results. [Recorded CI run](https://github.com/Sarthak2845/StockSense/actions/runs/47530993979)

The full Docker inventory run stored all 1,000 unique sales through a processor interruption, recognized all 200 resends, and found zero stock discrepancies. Two worker replicas completed 200 rounds with zero oversells and 600 explained conflicts. One signed sale reached the dashboard WebSocket in 7 ms and all four simulator stock views in 232 ms on that run. The same live order sequence produced two cancellations before approval and one afterward. These are fixture and CI measurements. The separate load benchmark remains open. [Inventory gate logs](https://github.com/Sarthak2845/StockSense/actions/runs/47530993979/job/145707912260)

The [browser slides](docs/slides.html) and [five-minute narrated backup](docs/demo-backup.mp4) cover the observed local workflow. The [demo script](docs/demo-script.md) covers the full-stack run. [Issue #42](https://github.com/Sarthak2845/StockSense/issues/42) still needs a full-stack recording and two complete team rehearsals. Counted retries, reconciliation, load testing, and monitoring remain in the backlog. Drift injection and committed drift signals are implemented. Automated drift detection and correction are tracked in [#28](https://github.com/Sarthak2845/StockSense/issues/28).

Update this Project Explainer in the same change when implementation, architecture, configuration, deployment, or verified results change.
