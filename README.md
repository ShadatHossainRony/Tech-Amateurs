<div align="center">

# Night Watch

### The real-time fraud rule engine of Byte City Bank

**Rules arrive in plain English. Balances stay exact to the last Taka. Answers stay right even when the network lies.**

[![Live](https://img.shields.io/badge/live-tech--amateurs.shadathossainrony.dev-ec4899)](https://tech-amateurs.shadathossainrony.dev)
![Tests](https://img.shields.io/badge/tests-810%20passing-2ea44f)
![Night 0](https://img.shields.io/badge/Night%200-40%2F40-7c3aed)
![Independent checks](https://img.shields.io/badge/hand--derived%20checks-1%2C322%20pass-0ea5e9)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-asyncio-009688?logo=fastapi&logoColor=white)
![OpenAI](https://img.shields.io/badge/LLM-gpt--5.4--mini%20%C2%B7%20voting-412991)

**Team Tech-Amateurs** · BYTE CITY AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (online preliminary)

</div>

---

> *It is 10 PM in Byte City. Salaries have just landed, the wedding season is at its peak, and a crew that has been
> probing Byte City Bank for weeks picks tonight to strike. Every time the crew changes tactics, the risk desk
> rewrites its fraud rules in plain English and pushes them live, mid-night. The mobile network is congested, so
> events arrive late, twice, out of order, or not at all.*
>
> **Night Watch is the engine that has to get every single answer right anyway.**

## Night Watch in numbers

| | |
|---|---|
| **810** automated tests passing (unit + 6 independent adversarial audits) | **1,322** checks whose expected answers were derived by hand from the spec, without looking at our code |
| **40/40** on the organizers' Night 0, locally and in production | **146/146** checks on live nights compiled by the real LLM |
| **57/57 + 16/16 + 45/45** English rules translated correctly (corpus · hard cases · new wordings) | **2.4 ms** median server time per money event in production |
| **10 nights × 30** simultaneous events: no overspend, no error | **2.0 s** to give up a lost event, one combined wait, never stacked |

---

## One night, as Night Watch saw it

These are real answers from the deployed service (production rehearsal, 10 Dec, 26/26 checks):

| | What happens | Night Watch answers | Why it matters |
|---|---|---|---|
| 🟢 | Rahim pays rent (5,000) to a payee he knows | `APPROVE` · balance **95,000** · every fact the rules read | Facts reported even when no rule fires |
| 🟠 | Two failed logins and a SIM swap, **delivered in reverse order** | `ACK` ×3, re-sequenced before being applied | Out-of-order delivery |
| 🔴 | 15,000 to a **brand-new payee**, 10 minutes after the SIM swap | `HOLD` · `ACCOUNT_TAKEOVER` · `R-ATO-03` · balance **80,000** (reserved) · `f.mins_since_sim_swap: 10`, `f.failed_logins_45m: 2` | The English rule, compiled and enforced, from history that arrived scrambled |
| 🔁 | The same transfer again (network retry) | **Byte-identical** answer, nothing reserved twice | Idempotency |
| 🕵️ | Analyst says **FRAUD** | `ACK`: the 15,000 is released, and the payee becomes a confirmed fraudster | Settlement plus shared intelligence |
| ⛔ | A *different* customer tries to pay that payee | `DECLINE` · `MULE_ACTIVITY` · `counterparty.confirmed_fraud: true` | One verdict protects every customer |
| 🧊 | The attacker returns with 60,000 | `DECLINE` · `ACCOUNT_TAKEOVER` · `actions: [FREEZE A-101]` · balance **95,000** | Freeze, and the released hold is visible |
| 💸 | The frozen account tries to pay; then his salary lands | `DECLINE ACCOUNT_FROZEN` before any rule runs; salary still **credited → 120,000** | Pipeline order, exactly as specified |
| 📜 | The desk **replaces the ruleset mid-night** with a new English rule | Next payment: `HOLD` · `SOCIAL_ENGINEERING_SCAM` · `txn.amount_pct_of_monthly_avg: 350` | Live rule swaps; facts follow the new rules |
| ⚡ | Rush hour: **ten 10,000 cash-outs at once** from a 50,000 account, random order | Exactly **seq 2–6 approved**, 7–11 `INSUFFICIENT_FUNDS`, final balance **0** | No overspend under concurrency |
| 📡 | Event 12 is lost; 13 arrives | 13 processed after **2.0 s**; the late 12 gets `409 STALE_SEQ` | Lost events never stall a night |

---

## Six things we did differently

1. **We proved correctness against an oracle that never saw our code.** A separate AI agent wrote four synthetic
   nights (1,322 checks) and an independent spec simulator, working only from the official documents. A second
   independent reference ledger re-derives every balance. Our code had to match them, not the other way round.
2. **The answer always equals the money.** Every response is built *before* any money moves. An event that would
   miss the grader's 8-second limit is dropped with no effect, exactly as the grader treats it. Our ledger can never
   drift from the grader's.
3. **AI where it helps, determinism everywhere else.** Only the English → rule translation uses an LLM. Its output
   is schema-constrained, then checked by deterministic guards (the outcome words, numbers and quoted strings must
   all match the text), **voted on** by two independent compiles, and cached by exact text. The engine that applies
   the rules has no randomness at all.
4. **Correct by construction, not by locking.** Each night has exactly one worker that applies events in `seq`
   order, so bursts can't race and there are no locks to get wrong. Lost events cost one combined 2-second wait,
   never one per missing event.
5. **The model was chosen by measurement, not by taste.** We benchmarked six OpenAI models on exactness and
   latency, then stress-tested the finalists with hand-written hard cases. `gpt-4.1` was faster but mapped an
   undefined concept to a near-miss keyword, a silent scoring bug. `gpt-5.4-mini` was perfect with the shortest
   worst case.
6. **Immune to prompt injection by design.** Customer-written text (memos, names) never reaches the LLM. Only the
   desk's rule texts do, and quoted strings inside them are treated as literal data.

---

## Every scored dimension, and how we earn it

| Dimension | Marks | How Night Watch earns it | Proof |
|---|---:|---|---|
| Facts & features | 18 | All 93 keywords as a declarative table; facts reported for every enabled rule, even after a stop | 152 keyword tests incl. window edges and missing values |
| Rule engine | 14 | Strict JSON typing, null semantics, priority and id ties, stop, most-severe-wins; LLM compiler with voting | 16 Boolean combinations; 57 + 16 + 45 translated rules |
| Concurrency | 12 | One worker per night; decisions in seq order whatever the arrival order | 30-event bursts; 10 nights × 30 in production |
| Out-of-order | 12 | Reorder buffer, one combined gap timer, `STALE_SEQ` for late copies | 1, 7 and 20 missing seqs all given up at 2.00 s |
| Consequences (Taka) | 12 | Rules applied exactly: holds, freezes, confirmed fraudsters | Fraud-story nights, Night 0 |
| Ledger | 10 | Available balance after holds; release and capture exactly once; INTERNAL credits; answer built before money moves | Independent reference ledger, 37 scenarios |
| Idempotency | 9 | Fingerprinted slots: duplicates (in flight or done) replay the stored answer byte for byte | Duplicates of every event type, plus 30 simultaneous copies |
| Validation | 7 | Exact 400 codes; a 400 never uses up its seq; never 422 (RL §1.8) | 377 validation tests |
| Isolation | 6 | Nothing shared between nights except an immutable compile cache | Identical ids across concurrent nights |

---

## Architecture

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

Deep dive, with nine diagrams (request lifecycle, gap handling, hold lifecycle, compile timing, deployment):
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## The AI part: plain English → exact rules

> *"If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was
> swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."*

```json
{ "when": { "all": [ { "fact": "f.failed_logins_45m",   "op": "gte", "value": 2 },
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

| Layer | What it does |
|---|---|
| **Constrained output** | OpenAI Structured Outputs with a strict JSON schema: fact names can only be one of the 93 official keywords, or an explicit `UNDEFINED`, which always reads as *missing*, as the spec requires |
| **Deterministic guards** | Outcome words are fixed by the spec, so a regex double-checks decision, reason, freeze and stop. Every number and quoted string in the text must appear in the rule |
| **Voting** | Two compiles in parallel, compared by meaning (equivalent forms normalised); a third breaks a tie. Only agreed results are cached for good |
| **Resilience** | Rules compile in the background right after the ACK. A failed API call is retried with a pause, and again by later events after a 3 s backoff. Never a 422 |
| **Determinism** | One compile per distinct text, cached in memory and on disk: the same text means the same rule, every night |

---

## Built by humans and AI agents

An AI hackathon deserved an AI-native process. Everything below is in this repository's history:

```mermaid
flowchart LR
    A["Spec analysis<br/>+ plan + decisions"] --> B["Two Claude agents,<br/>two branches,<br/>one written contract"]
    B --> C["Independent oracle agent<br/>1,322 checks from<br/>the spec alone"]
    C --> D["Model chosen<br/>by measurement<br/>6 models benchmarked"]
    D --> E["Six parallel<br/>adversarial auditors<br/>671 audit tests"]
    E --> F["9 fixes, each with<br/>a regression test"]
    F --> G["Verified live<br/>in production"]
```

* **The contract:** the core-engine agent and the compiler agent worked on separate branches against a written interface (`RuleCompiler` / `RulesetHandle`), checked by a shared keyword-table test.
* **Every judgement call** where the spec was silent: [Design decisions](#design-decisions-where-the-spec-is-silent).
* **The audit:** what it found and how each issue was fixed: [`audit/HIDDEN_TEST_AUDIT.md`](audit/HIDDEN_TEST_AUDIT.md). For example, it found that a single
  rate-limited API call could disable a rule for a whole night. It was fixed with a regression test before
  submission.

---

## Try it live

```bash
curl -s https://tech-amateurs.shadathossainrony.dev/health          # {"status":"ok"}

# Replay the organizers' practice night against production, exactly as the grader delivers it
pip install -r requirements-dev.txt
python -m tests.replay.replay --base-url https://tech-amateurs.shadathossainrony.dev \
       --night tests/fixtures/night_0.json                           # checks passed: 40/40
```

<details>
<summary><b>API reference</b>: <code>GET /health</code>, <code>POST /decide</code>, error codes</summary>

**`GET /health`** → `200 {"status":"ok"}`

**`POST /decide`**: one event in, one answer out. Every event type uses this route; its `type` says which.

```json
{ "session_id": "S-014", "seq": 6, "type": "TRANSFER",
  "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
  "customer": { "id": "C-113", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1460,
                "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi" },
  "account_id": "A-113", "amount": 15000, "rail": "NPSB", "device_id": "D-ff02", "geo": "Dhaka",
  "counterparty": { "account_id": "X-771", "bank": "Eastern Bank", "name": "Rakib Traders", "first_seen": null },
  "memo": "invest bonus" }
```

```json
{ "decision": "HOLD", "reason_codes": ["ACCOUNT_TAKEOVER"], "matched_rules": ["R-ATO-03"], "actions": [],
  "balance_after": 65000,
  "facts": { "f.mins_since_sim_swap": 15, "counterparty.is_new": true, "f.out_count_10m": 0, "f.failed_logins_45m": 2 },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, ..." }
```

Non-money events answer `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.

| Status | `error` | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | Not valid JSON, not an object, or not valid Unicode text |
| 400 | `MISSING_FIELD` | A required field is absent or `null` |
| 400 | `INVALID_FIELD` | Wrong type or impossible value (non-positive amount, unknown rail, bad timestamp, …) |
| 400 | `UNKNOWN_TYPE` / `UNKNOWN_SESSION` / `UNKNOWN_ACCOUNT` | Unknown event type, night or account |
| 409 | `PAYLOAD_MISMATCH` | A seq we already have, with a different payload |
| 409 | `STALE_SEQ` | The night already moved past this seq |

A 400 changes no state and never uses up its seq.
</details>

<details>
<summary><b>Run it yourself</b>: local setup, Docker, configuration</summary>

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                 # set OPENAI_API_KEY (never commit .env)
uvicorn app.main:app --port 8000 --workers 1      # ALWAYS one worker: night state lives in memory
pytest -q                                          # 810 passing
```

Offline, without an LLM (rules from `tests/fixtures/compiled_rules.json` only):
`NW_COMPILER_MODE=fixtures uvicorn app.main:app --port 8000 --workers 1`

Production runs as Docker Compose on a VPS (`app` + `caddy` with automatic HTTPS): `docker compose up -d --build`.
Runbook: [`deploy/DEPLOY.md`](deploy/DEPLOY.md).

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | — | Required for compiling new rule texts |
| `NW_MODEL` / `NW_REASONING_EFFORT` | `gpt-5.4-mini` / `low` | Rule-compiler model (chosen by measurement) |
| `NW_COMPILE_VOTES` | `2` | Independent compiles per new rule text (1 = no voting) |
| `NW_COMPILE_FAIL_BACKOFF_S` / `NW_COMPILE_RETRY_PAUSE_S` | `3` / `0.4` | Retry throttle / pause after an API error |
| `NW_REQUEST_BUDGET_S` | `6.0` | Per-event budget; past it an event is dropped with no effect (2 s clear of the 8 s limit) |
| `NW_GAP_GRACE_MS` / `NW_GAP_QUIET_MS` / `NW_GAP_MAX_MS` | `500` / `1000` / `4000` | Gap wait margin, extension while busy, cap |
| `NW_REASON_POLICY` | `all_matched` | `reason_codes` policy (D3) |
| `NW_COMPILER_MODE` | `llm` | `llm` or `fixtures` |
| `NW_CACHE_PATH` / `NW_RULE_FIXTURES` | `data/compile_cache.jsonl` / `tests/fixtures/compiled_rules.json` | Compile cache and fixtures |
| `NW_SESSION_TTL_S` / `LOG_LEVEL` / `PORT` | `7200` / `INFO` / `8000` | Eviction, logging, port |
</details>

<details>
<summary><b>Repository map</b></summary>

```
app/                 the service: HTTP, validation, sessions, pipeline, ledger, facts, features
app/rules/           keyword table, rule engine, LLM compiler (prompt, schema, guards, voting)
tests/unit/          unit and end-to-end tests (incl. the organizers' Night 0)
tests/nights/        four nights with expected answers derived by hand from the spec
tests/audit/         the six independent adversarial audit suites
tests/live/          live-LLM nights and hard compiler cases
tests/compiler_eval/ 57-case translation corpus + runner      scripts/   load test, model benchmark
docs/                SPEC (spec digest), ARCHITECTURE, COMPILER
audit/               findings & fixes, keyword coverage matrix, performance and deployment reports
deploy/              Caddyfile, runbook       Dockerfile · docker-compose.yml
```
</details>

## Design decisions where the spec is silent

The official documents leave a few behaviours open. Our readings (referenced in code and docs by their ID):

| ID | Decision |
|---|---|
| D2 | Several rules match → the **most severe decision wins** (DECLINE > HOLD > APPROVE) |
| D3 | `reason_codes` = reasons of all matched rules in evaluation order, duplicates removed, `NONE` only if nothing else; no match → `[default.reason]` |
| D5 | Never answer 422 (RL §1.8: it is never the expected answer). Rulesets are ACKed and compiled in the background |
| D6 | A re-delivery that differs only in `received_at` is a duplicate, not a `PAYLOAD_MISMATCH` |
| D7 | Gap wait: `gap_timeout_ms` + 0.5 s from the first waiting event, extended while new events arrive (1 s quiet), capped at 4 s; the whole gap is given up at once |
| D8 | Validation order: JSON → envelope → type → session → fields → account → seq checks |
| D9 | A rule that cannot be compiled counts as never matching; the rest of the ruleset (and its default) applies |
| D10 | A default decision of HOLD also uses analyst capacity |
| D11 | A verdict on a seq we never processed has no effect |
| D12 | A concept the keyword table doesn't define compiles to `UNDEFINED` (always missing) and is left out of `facts` |
| D13 | Rule compiler: OpenAI `gpt-5.4-mini`, low effort, chosen by measuring six models |
| D17 | After an unexpected internal error, the answer matches the ledger: money-out → DECLINE with no effect |
| D21 | Deadline guard: per-event budget 6 s; an event past it has no effect, as the grader treats late answers |
| D22 | Compiler voting: two compiles compared by meaning, a third on disagreement |

## Known limitations

* Rule translation uses an LLM. It is validated, voted on and cached, but wording far outside the desk's published
  conventions could still be mistranslated. An uncompilable rule counts as never matching (D9).
* Where the spec is silent we made documented choices: most severe decision wins (D2), the `reason_codes` policy
  (D3), duplicates compared without `received_at` (D6).
* State is in memory: a restart loses only the nights running at that moment (compiled rules persist).

## Acknowledgments

Built for the **BYTE CITY AI Hackathon** of **RUET CSE Fest 2K27**, organized by the Department of CSE, RUET.
Presented by **Pubali Bank PLC** · technical partners **Poridhi.io** and **GOTMYHOST** · silver sponsor
**Dynamic Solution Innovators Ltd.** · club partner **RUET Computing Society**. Byte City Bank is fictional, and all
data is synthetic.
