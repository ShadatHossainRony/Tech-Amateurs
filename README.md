# Night Watch — Real-Time Fraud Rule Engine

**BYTE CITY AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (online preliminary)**

> **Live at https://tech-amateurs.shadathossainrony.dev**: deployed, audited and verified in production
> (10 Dec 2026). Test results: §7. Video walkthrough: [`demo/VIDEO_DEMO.md`](demo/VIDEO_DEMO.md).

---

## 1. What this is

Night Watch is the real-time rule engine of the (fictional) Byte City Bank. An automated grader streams the
events of many simulated banking **nights** to it, several nights at once. For every event the service must:

1. **Order**: put the event in its right place in the night (deliveries arrive late, twice, out of order, or never).
2. **Keep state**: track the bank's state for that night: balances, holds, freezes and the full event history.
3. **Compile and evaluate rules**: the risk desk writes its fraud rules **in plain English** and can replace the whole
   ruleset mid-night. We translate every rule into an exact, machine-checkable rule (with the official keyword
   table) and evaluate it.
4. **Answer**: return the one correct JSON response, synchronously, within 8 seconds.

The desk writes the rules. **We only enforce them exactly.** The service adds no fraud logic of its own, because the
spec says extra checks make answers wrong.

All data is synthetic. Byte City Bank is fictional.

---

## 2. How it works (one-minute version)

### System architecture

```mermaid
flowchart TB
    GR(["Grader"]) -- "HTTPS · POST /decide" --> CAD["Caddy<br/>TLS · Let's Encrypt"]
    CAD --> VAL["Validator<br/>exact 400 error codes"]
    VAL -- "invalid" --> R400[/"400 + error code<br/>no state change"/]
    VAL -- "valid" --> SM["Session manager<br/>one session per night"]

    subgraph NIGHT["Session · one per session_id"]
        direction TB
        DUP["Duplicate store<br/>same seq → same answer"]
        BUF["Reorder buffer<br/>+ one combined gap timer"]
        WRK["Single worker<br/>applies events in seq order"]
        DUP --> BUF --> WRK
    end

    SM --> DUP
    DUP -- "different payload · late copy" --> R409[/"409 PAYLOAD_MISMATCH · STALE_SEQ"/]
    WRK --> PIPE["Decision pipeline · 7 steps<br/>+ deadline guard"]

    PIPE <--> LED[("Ledger<br/>balances · holds · freezes<br/>analyst capacity")]
    PIPE <--> FEAT["Facts and features<br/>93 keywords over the night's history"]
    PIPE <--> ENG["Rule engine<br/>priority · stop · most severe wins"]
    COMP["Rule compiler<br/>English → condition tree"] -. "compiled rules" .-> ENG
    COMP -. "rule texts only" .-> LLM(["OpenAI gpt-5.4-mini<br/>Structured Outputs · voting"])
    COMP <-.-> CACHE[("Compile cache<br/>memory · fixtures · data/*.jsonl")]
    PIPE --> RESP[/"200 · decision · reason_codes · matched_rules<br/>actions · balance_after · facts"/]

    classDef ext fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b
    classDef store fill:#ecfdf5,stroke:#059669,color:#064e3b
    classDef out fill:#fff7ed,stroke:#ea580c,color:#7c2d12
    class GR,LLM ext
    class LED,CACHE store
    class R400,R409,RESP out
```

### The decision pipeline (every money event)

```mermaid
flowchart TD
    A["Valid money event,<br/>next in seq order"] --> B{"Money in?"}
    B -- "yes" --> B1["Credit the account<br/>APPROVE · NONE"]
    B -- "no" --> C{"Account frozen?"}
    C -- "yes" --> C1["DECLINE · ACCOUNT_FROZEN"]
    C -- "no" --> D{"Available ≥ amount?"}
    D -- "no" --> D1["DECLINE · INSUFFICIENT_FUNDS"]
    D -- "yes" --> R["Wait for the live ruleset<br/>bounded by the event's budget"]
    R --> T{"Budget<br/>still left?"}
    T -- "no" --> T1["Drop with no effect · 503<br/>(the grader ignores late answers)"]
    T -- "yes" --> E["Rule engine<br/>facts for every enabled rule<br/>priority order · stop · most severe wins"]
    E --> F{"HOLD, and this Dhaka hour's<br/>analyst capacity used up?"}
    F -- "yes" --> F1["APPROVE · HOLD_CAPACITY_EXCEEDED"]
    F -- "no" --> G{"DECLINE by a rule<br/>that freezes?"}
    G -- "yes" --> G1["Add FREEZE action"]
    G -- "no" --> H
    F1 --> H["Build the answer, then apply money last<br/>APPROVE debits · HOLD reserves · DECLINE nothing"]
    G1 --> H
    B1 --> Z[("Store the answer under its seq<br/>duplicates replay it")]
    C1 --> Z
    D1 --> Z
    H --> Z
```

* **Single process, in memory, asyncio.** Every night has exactly one worker that applies its events strictly in `seq`
  order. That makes bursts of concurrent requests on one account safe by construction: no locks to get wrong.
* **Rules are compiled once per distinct text.** Results are cached and concurrent identical requests share one
  in-flight LLM call. `SESSION_START` / `RULES_UPDATE` are acknowledged immediately and compiled in the background.
  Money events wait for the compiled rules, under a deadline.

Full design: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Spec digest: [`docs/SPEC.md`](docs/SPEC.md).

---

## 3. API

The grader calls only these two endpoints.

### `GET /health`

```http
HTTP/1.1 200 OK
{"status":"ok"}
```

### `POST /decide`

One event in, one response out. Every event type uses this route, and its `type` field says which one it is.

**Request (example: a money-out event)**

```json
{ "session_id": "S-014", "seq": 6, "type": "TRANSFER",
  "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
  "customer": { "id": "C-113", "segment": "SALARIED", "age_band": "26-35",
                "account_age_days": 1460, "last_active_days": 1,
                "avg_monthly_out": 30000, "home_geo": "Rajshahi" },
  "account_id": "A-113", "amount": 15000, "rail": "NPSB",
  "device_id": "D-ff02", "geo": "Dhaka",
  "counterparty": { "account_id": "X-771", "bank": "Eastern Bank",
                    "name": "Rakib Traders", "first_seen": null },
  "memo": "invest bonus" }
```

**Response (200)**

```json
{ "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": { "f.mins_since_sim_swap": 15, "counterparty.is_new": true,
             "f.out_count_10m": 0, "f.failed_logins_45m": 2 },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ..." }
```

**Non-money events** (logins, SIM swaps, rules updates, verdicts, session start and end):

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

**Errors**

| Status | `error` | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | Body is not valid JSON, or not a JSON object |
| 400 | `MISSING_FIELD` | A required field is absent or `null` |
| 400 | `INVALID_FIELD` | Wrong type or impossible value (non-positive amount, unknown rail, bad timestamp, …) |
| 400 | `UNKNOWN_TYPE` | `type` is not a known event type |
| 400 | `UNKNOWN_SESSION` | No `SESSION_START` was received for this `session_id` |
| 400 | `UNKNOWN_ACCOUNT` | Money event's `account_id` (or an INTERNAL transfer's payee) is not an account of the night |
| 409 | `PAYLOAD_MISMATCH` | A `seq` we already have arrives with a different payload |
| 409 | `STALE_SEQ` | The night already moved past this `seq` without it |

Body: `{"error": "<CODE>"}`. A 400 changes no state and does not use up the event's `seq`.

---

## 4. Rule compilation (the AI part)

Each rule arrives as one English sentence, for example:

> *"If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was
> swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."*

It compiles to:

```json
{ "id": "R-ATO-03",
  "when": { "all": [ { "fact": "f.failed_logins_45m", "op": "gte", "value": 2 },
                     { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 } ] },
  "then": { "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false },
  "stop": false }
```

```mermaid
flowchart LR
    T["Rule text<br/>(English)"] --> M{"Already compiled?<br/>memory · fixtures · disk"}
    M -- "hit" --> OK(["Compiled rule"])
    M -- "miss" --> IF{"Same text already<br/>being compiled?"}
    IF -- "yes" --> SH["Share that task"] --> OK
    IF -- "no" --> V1["Vote 1 · LLM"] & V2["Vote 2 · LLM"]
    V1 --> G1["Schema + guards<br/>outcome words · numbers · quotes"]
    V2 --> G2["Schema + guards"]
    G1 & G2 --> CMP{"Same meaning?"}
    CMP -- "yes" --> ACC["Accept<br/>persist to disk"] --> OK
    CMP -- "no" --> V3["Vote 3 · tie-break"] --> MAJ["Majority wins<br/>persisted only if ≥ 2 agree"] --> OK
```

How we make the translation reliable:

| Layer | What it does |
|---|---|
| **Constrained LLM output** | An OpenAI model returns JSON through Structured Outputs (a strict JSON schema). Fact names come only from the official keyword table (93 keywords). A concept the table does not define becomes an explicit `UNDEFINED` leaf, which always reads as *missing* (as the spec requires). |
| **Validator** | Checks every node: known keyword, valid operator, value type matches the operator, valid decision and reason. |
| **Deterministic cross-checks** | Outcome words are fixed by the spec ("hold", "as an account takeover", "freeze the account", "don't check any further rules"), so a regex double-checks decision, reason, freeze and stop. Every number and every quoted string in the text must appear in the compiled rule, and a mismatch triggers a retry. |
| **Voting** | Each new rule text is compiled twice in parallel; if the two mean the same (equivalent forms are normalised), it's accepted, otherwise a third compile decides by majority. Only agreed results go into the permanent cache |
| **Retries** | A compile that fails on a transient API error (429, 5xx, timeout) is retried with a short random pause, and again by later money events after a 3 s backoff, so one bad moment never disables a rule for the night |
| **Cache + in-flight dedup** | Same text, same compiled rule, every time (determinism). Many nights starting at once trigger a single LLM call. The cache is persisted to disk. |
| **Background compile** | Rules events are acknowledged at once. Money events wait for their ruleset with a deadline, so no response breaks the 8 s limit. We never answer `422`, because the spec says it is never the expected answer. |

Customer `memo` text **never** reaches the LLM. Only the desk's rule texts do, so customer-written text cannot inject
instructions into the model.

---

## 5. Quick start (local)

Requirements: Python 3.12, an OpenAI API key.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env        # then set OPENAI_API_KEY and NW_MODEL (.env is git-ignored; never commit it)

# Run: ALWAYS exactly one worker (state lives in memory)
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1

curl -s localhost:8000/health          # {"status":"ok"}
```

Offline mode (no LLM; uses pre-compiled rules from `tests/fixtures/compiled_rules.json`):

```bash
NW_COMPILER_MODE=fixtures uvicorn app.main:app --port 8000 --workers 1
```

---

## 6. Configuration

All configuration comes from environment variables. Secrets never go in the repository.

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | — | Required. In `.env` locally and on the VPS; never committed |
| `NW_MODEL` | `gpt-5.4-mini` | OpenAI model used to compile rules (chosen by measurement, see DECISIONS D13) |
| `NW_REASONING_EFFORT` | `low` | Used only with reasoning models (latency vs. care; tuned in the spike) |
| `NW_TEMPERATURE` | `0` | Used only with non-reasoning models |
| `NW_COMPILER_MODE` | `llm` | `llm` or `fixtures` (offline, pre-compiled rules only) |
| `NW_RULE_FIXTURES` | `tests/fixtures/compiled_rules.json` | Pre-compiled rules, checked before calling the LLM |
| `NW_CACHE_PATH` | `data/compile_cache.jsonl` | Persistent compile cache |
| `NW_COMPILE_TIMEOUT_S` | `6.0` | Timeout of one LLM compile call |
| `NW_REQUEST_BUDGET_S` | `7.0` | Per-event budget. Past it, an event is dropped with no effect (deadline guard; the grader ignores events answered after 8 s) |
| `NW_GAP_GRACE_MS` | `500` | Margin added to `config.gap_timeout_ms` before a missing seq is given up |
| `NW_GAP_QUIET_MS` / `NW_GAP_MAX_MS` | `1000` / `4000` | While NEW events of the night keep arriving the wait extends, until 1 s of quiet; never longer than 4 s |
| `NW_COMPILE_VOTES` | `2` | Independent compiles per new rule text (1 disables voting) |
| `NW_COMPILE_FAIL_BACKOFF_S` / `NW_COMPILE_RETRY_PAUSE_S` | `3` / `0.4` | Retry throttle after a failed compile / pause before an attempt after an API error |
| `NW_REASON_POLICY` | `all_matched` | How `reason_codes` is built when several rules match (see `docs/DECISIONS.md` D3) |
| `NW_SESSION_TTL_S` | `7200` | Idle nights are evicted from memory after this |
| `LOG_LEVEL` | `INFO` | Logging level |
| `PORT` | `8000` | HTTP port |

---

## 7. Testing

```bash
pytest -q                                   # unit tests: validation, ordering, ledger, features, rule engine
python -m tests.replay.replay \
    --base-url http://localhost:8000 \
    --night tests/fixtures/night_0.json     # replays a night the way the grader does and diffs every field
python -m tests.compiler_eval.run_eval      # rule-translation accuracy + latency over our test set
python -m scripts.load_test --base-url ...  # concurrent nights + 30-request bursts
```

| Test layer | What it proves |
|---|---|
| Unit tests | Every error code; every operator incl. strict types and missing semantics; all 49 features; ledger flows (hold, release, capture, freeze, capacity, INTERNAL) |
| Replay harness | End-to-end equality with the organizers' Night 0 (incl. its out-of-order wave), plus our synthetic nights |
| Compiler eval | % of rule texts compiled exactly right, p50/p95 latency |
| Load test | No overspend under bursts; all responses < 8 s; nights don't interfere |

**Results (10 Dec 2026, 21:00 BST):**

| What | Result |
|---|---|
| Full suite (`pytest -q`): unit tests + 6 independent audits | **808 passed**, 9 skipped (spec-ambiguous inputs), 1 expected failure (accepted limitation: integers over 4300 digits) |
| Organizers' Night 0 | 40/40 checks, locally and on production |
| Four nights with expected answers derived by hand from the spec | 1,322 checks, all pass |
| Independent reference ledger (holds, verdicts, capacity across midnight, INTERNAL, freeze) | 37/37 scenarios |
| All 93 keywords: window edges, current-event inclusion, missing values, all 16 combinations of A∧B∧(C∨D) | 152/152 |
| LLM compiler (`gpt-5.4-mini`, voting) | 57/57 corpus; 16/16 hard cases by meaning; 45/45 new official-style wordings that got an answer |
| Live nights with real LLM compiles (production) | 146/146 checks |
| Gap handling | One combined wait: 1, 7, 20 or non-consecutive missing seqs given up after 2.0 s |
| Production latency (20 sequential money events) | client p50 239 ms; server p50 2.4 ms, max 43 ms |
| Production bursts (HTTP/2) | up to 10 nights × 30 simultaneous events: no errors, no overspend, slowest 2.0 s end to end |
| Video demo rehearsal (`demo/rehearse.sh`) on production | 26/26 checks |

Audit reports, findings and fixes: [`audit/`](audit/).

---

## 8. Deployment

```mermaid
flowchart LR
    GR(["Grader"]) -- "HTTPS :443" --> CAD
    subgraph VPS["Team VPS · Docker Compose · restart: unless-stopped · docker enabled at boot"]
        direction LR
        CAD["caddy<br/>Let's Encrypt TLS<br/>HTTP → HTTPS"] -- "HTTP :8000<br/>keep-alive 300 s" --> APP["app<br/>uvicorn · 1 worker · asyncio<br/>all night state in memory"]
        APP --- DATA[("./data<br/>compile cache")]
    end
    APP -- "rule texts only,<br/>never customer memos" --> OAI(["OpenAI API"])
```

* **Always-on host with HTTPS** (a host that sleeps when idle would lose nights in the middle).
* **One process, one worker.** Never run several workers: each one would hold a different part of a night.
* **Host: the team's VPS.** `docker compose up -d --build` starts two containers, both `restart: unless-stopped`:
  * `app`: uvicorn with one worker, configured from `.env`; the compile cache is kept in `./data` (a volume)
  * `caddy`: HTTPS on port 443 with an automatic Let's Encrypt certificate for `$DOMAIN`, proxying to `app:8000`
* VPS setup: Docker + Compose installed, ports 80 and 443 open, `DOMAIN` pointing at the VPS IP, `.env` created on
  the server (never in git).
* Must stay up for the 48-hour evaluation window: **10 Dec 22:00 → 12 Dec 22:00 BST**.

**Production:** `https://tech-amateurs.shadathossainrony.dev` (team VPS, Docker Compose, Caddy with a Let's Encrypt
certificate valid until 10 Mar 2027). Runbook: [`deploy/DEPLOY.md`](deploy/DEPLOY.md). Readiness review:
[`audit/DEPLOYMENT_READINESS.md`](audit/DEPLOYMENT_READINESS.md).

---

## 9. Repository layout

```
app/
  main.py           FastAPI app: /health, /decide; maps results to HTTP responses
  config.py         environment settings
  constants.py      event types, enums, reason/error codes, money-in/out sets
  timeutil.py       strict timestamp parsing, Dhaka hour, whole minutes, calendar days
  validation.py     request validation → exact 400 error codes
  session.py        per-night state, reorder buffer, gap timer, duplicate store, single worker
  ledger.py         balances, holds (reserve/release/capture), freeze, hold capacity
  pipeline.py       7-step decision pipeline, analyst verdicts, non-money events
  features.py       declarative table of the 49 features + aggregation engine
  facts.py          keyword resolver: event.* fields, 8 built-in facts, features
  explain.py        human-readable explanation string
  rules/
    keywords.py     the official keyword table (single source of truth)
    engine.py       condition evaluation + ruleset evaluation (priority, stop, most-severe-wins)
    schema.py       compiled-rule JSON schema + validator
    prompt.py       compiler system prompt (keyword table, conventions, examples)
    compiler.py     LLM compile, guards, cache, in-flight dedup, deadlines
tests/
  fixtures/         night_0.json, compiled_rules.json
  unit/             pytest suites
  replay/           grader-style replay harness
  nights/           synthetic nights with expected responses
  compiler_eval/    rule-text corpus + accuracy runner
scripts/            load test, helpers
docs/               SPEC, ARCHITECTURE, PLAN, DECISIONS, BRIEF_RULE_COMPILER, COMPILER
audit/              audit tracker, findings, rule coverage matrix, performance and deployment reports
demo/               video demo guide, cheat sheet, setup.sh, rehearse.sh, payloads
tests/audit/        the six independent audit suites
tests/live/         live-LLM end-to-end nights and hard compiler cases
tests/nights/       synthetic nights with hand-derived expected answers
deploy/Caddyfile · docker-compose.yml · Dockerfile · requirements.txt · requirements-dev.txt · .env.example · .gitignore
```

---

## 10. Documentation

| Document | Contents |
|---|---|
| [`docs/SPEC.md`](docs/SPEC.md) | Everything the organizers specified, condensed, with source references, plus the requirement → component traceability matrix |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Components, data model, ordering algorithm, concurrency model, compiler design, failure handling |
| [`docs/PLAN.md`](docs/PLAN.md) | Step-by-step build plan, timeline, checkpoints, live task tracker |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | Every decision and assumption, its status and the alternatives considered |

---

## 11. Submission (due 10 Dec 2026, 22:00 BST)

| Item | Value |
|---|---|
| Base URL | `https://tech-amateurs.shadathossainrony.dev` |
| GitHub repository | `https://github.com/ShadatHossainRony/Tech-Amateurs`, public or shared with the organizer account |
| Explanation video | *(link added at submission)* |

No commits or redeploys after 22:00.

## 12. Known limitations

* **Rule translation uses an LLM.** It is validated, cross-checked, voted on and cached, but a wording far outside
  the desk's published conventions could still be mistranslated. A rule that cannot be compiled counts as never
  matching (DECISIONS D9); we never answer 422 (D5).
* **Interpretations where the spec is silent** are listed in `docs/DECISIONS.md`. The main ones: most severe
  decision wins when several rules match (D2), `reason_codes` policy (D3), duplicates compared without
  `received_at` (D6).
* **In-memory state:** a restart loses only the nights running at that moment; compiled rules persist in `./data`.
* **Very large bursts of brand-new TLS connections** (about 190 at once from one client) were slow once in testing,
  while the app itself stayed fast. HTTP/2 or keep-alive clients are unaffected.
* **Integers longer than 4300 digits** are rejected as `MALFORMED_JSON` (a Python limit).
