# Architecture

How Night Watch is built and why. The *what* is in [`SPEC.md`](SPEC.md); the open choices are the
[design decisions in the README](../README.md#design-decisions-where-the-spec-is-silent). This describes the system as deployed (10 Dec 2026, 21:00 BST).

---

## 1. Design principles

1. **Exactness over cleverness.** Every event has exactly one correct answer, so the code follows the spec
   literally: one module per spec section, named with the spec's words.
2. **One night, one worker.** Each night's events are applied by a single worker in strict `seq` order. Ordering,
   concurrency and the ledger are correct by construction, with no locks to get wrong.
3. **Deterministic core, AI only at the edge.** Only the English → rule translation uses an LLM. Its output is
   validated, cross-checked, voted on and cached, then treated as plain data by a deterministic engine.
4. **The answer always matches the money.** The full answer is built before any money moves. An event that runs out
   of time is dropped with no effect, exactly as the grader treats it.
5. **Declarative where the spec is a table.** The 49 features are rows interpreted by six aggregators, not 49
   hand-written functions.

## 2. Stack

| Concern | Choice | Why |
|---|---|---|
| Language | Python 3.12 | Arbitrary-precision integers; fastest to write the dynamic fact and rule logic |
| HTTP | FastAPI + uvicorn, **one worker**, keep-alive 300 s | Async; two routes; in-memory state needs one process; keep-alive longer than Caddy's reuse window avoids 502s |
| Concurrency | asyncio, one event loop | State changes happen between `await`s, so there are no data races; one worker task per night |
| JSON | stdlib `json` | Exact big integers; `NaN`/`Infinity` and lone surrogates rejected as `MALFORMED_JSON` |
| LLM | OpenAI `gpt-5.4-mini`, low reasoning effort, Structured Outputs | Chosen by measurement (design decision D13): perfect accuracy with the shortest worst-case latency |
| Storage | In memory; compile cache appended to `data/compile_cache.jsonl` | Nights are short and isolated; only compiled rules are worth keeping |
| Edge | Caddy 2 (automatic Let's Encrypt), Docker Compose | Always-on VPS; HTTPS with no manual certificates |
| Tests | pytest + pytest-asyncio + httpx; a grader-style replay harness | 818 tests (§15) |

## 3. System overview

```mermaid
flowchart TB
    GR(["Grader"]) -- "HTTPS · POST /decide" --> CAD["Caddy · TLS"]
    CAD --> MAIN["main.py<br/>raw body · Server-Timing header"]
    MAIN --> VAL["validation.py<br/>400 codes, check order D8"]
    VAL -- "valid event" --> SM["SessionManager<br/>session_id → Session"]

    subgraph SESSION["Session · one per night"]
        direction TB
        SLOTS["Slots by seq<br/>fingerprint · future · deadline"]
        GAP["Gap logic<br/>base 2.0 s · quiet 1 s · cap 4 s"]
        WORKER["Single worker task"]
        SLOTS --> WORKER
        GAP -. "give up missing seqs" .-> WORKER
    end

    SM --> SLOTS
    WORKER --> PIPE["pipeline.py<br/>7 steps + deadline guard"]
    PIPE --> LEDGER[("ledger.py<br/>accounts · holds · freeze · capacity")]
    PIPE --> FACTS["facts.py + features.py<br/>36 event fields · 8 built-ins · 49 features"]
    PIPE --> ENGINE["rules/engine.py<br/>operators · priority · stop · severity"]
    PIPE -- "await rules, bounded by the budget" --> HANDLE["RulesetHandle<br/>partial result at the deadline"]
    HANDLE --> COMP["rules/compiler.py<br/>cache · dedup · voting · retries"]
    COMP -- "rule text" --> OAI(["OpenAI gpt-5.4-mini"])
    COMP --- DISK[("data/compile_cache.jsonl")]

    classDef ext fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b
    classDef store fill:#ecfdf5,stroke:#059669,color:#064e3b
    class GR,OAI ext
    class LEDGER,DISK store
```

### Module dependencies

```mermaid
flowchart LR
    main["main.py"] --> validation["validation.py"]
    main --> session["session.py"]
    session --> pipeline["pipeline.py"]
    session --> compiler["rules/compiler.py"]
    pipeline --> ledger["ledger.py"]
    pipeline --> facts["facts.py"]
    facts --> features["features.py"]
    pipeline --> engine["rules/engine.py"]
    pipeline --> explain["explain.py"]
    compiler --> prompt["rules/prompt.py"]
    compiler --> schema["rules/schema.py"]
    compiler --> guards["rules/guards.py"]
    prompt --> keywords["rules/keywords.py"]
    schema --> keywords
```

Nothing depends on `main.py`. `compiler_standin.py` is a fixtures-only drop-in with the same interface, used in tests
and as a fallback when no LLM is configured.

## 4. Data model

```python
Event   = dict                     # validated request JSON (kept as sent) + "_t": epoch seconds of ts

Account     id, customer_id, available, frozen
Hold        seq, account_id, amount, internal_to, open
Ledger      accounts, holds, holds_per_hour["YYYY-MM-DDTHH" Dhaka], capacity
Stored      status, body               # the exact answer, replayed for duplicates
Slot        seq, fingerprint, event, arrived, deadline (arrived + 7 s), future, done
Session     ledger, history (processed events in seq order, with decisions), slots, pending, next_seq,
            ruleset_handle, confirmed_fraud (payee ids), last_arrival (gap), last_activity (eviction)
```

The **fingerprint** is a SHA-256 of the canonical JSON (`sort_keys`) of the payload **without `received_at`**
(D6). The same seq with a different fingerprint gets `409 PAYLOAD_MISMATCH`.

## 5. Request lifecycle

The out-of-order case, as in Night 0's wave `[4, 3]`, followed by a network retry:

```mermaid
sequenceDiagram
    autonumber
    participant G as Grader
    participant H as HTTP handler
    participant S as Session
    participant W as Worker
    participant P as Pipeline
    G->>H: POST seq 4 (arrives first)
    H->>S: validate, then submit(seq 4)
    Note over S: slot 4 waits, one gap timer for seq 3
    G->>H: POST seq 3 (within 100 ms)
    H->>S: submit(seq 3)
    S->>W: seq 3 is next, run
    W->>P: process seq 3
    P-->>W: answer 3, history updated
    W->>P: process seq 4
    P-->>W: answer 4
    W-->>H: resolve the futures of 3 and 4
    H-->>G: 200 for seq 3
    H-->>G: 200 for seq 4
    G->>H: POST seq 4 again (network retry)
    H->>S: same fingerprint, slot already done
    S-->>H: stored answer, nothing recomputed
    H-->>G: 200, byte-identical
```

* **Validation** runs first and never touches state: a 400 never takes its seq's turn.
* **Duplicates** of a pending or completed seq wait on, or return, the same stored answer. A different payload gets
  `409 PAYLOAD_MISMATCH`. A seq the night has moved past gets `409 STALE_SEQ`.
* **`SESSION_START`** is processed on arrival. Its ruleset starts compiling at once, and the ACK doesn't wait for it.

## 6. Ordering and gaps

```mermaid
flowchart TD
    A["Worker: is next_seq here?"] -- "yes" --> P["Process it, next_seq + 1"] --> A
    A -- "no, and nothing later is waiting" --> IDLE["Worker sleeps"]
    A -- "no, but later events wait" --> D["deadline = first waiting arrival + gap_timeout + 0.5 s"]
    D --> Q{"NEW events of this night<br/>still arriving?"}
    Q -- "yes" --> X["Extend until 1 s of quiet<br/>never beyond first arrival + 4 s"]
    Q -- "no" --> T["Wait for the deadline"]
    X --> T
    T -- "missing seq arrives in time" --> A
    T -- "deadline passes" --> GIVE["Give up the WHOLE gap at once<br/>next_seq = lowest waiting seq"]
    GIVE --> A
    GIVE -. "a late copy arrives later" .-> STALE["409 STALE_SEQ, no effect"]
```

* **One timer per gap, never stacked.** A gap of 1, 7 or 20 seqs, or several separate gaps, is given up after
  2.0 s, all at once (measured; see §15).
* **The extension absorbs slow intake** during a burst. Only *new* events extend the wait; duplicates do not
  (ORD-01). During a real loss the night is silent, so the wait ends at the base 2.0 s, long before a late copy can
  arrive (at least 4 s after the reference gives up).

## 7. Concurrency model

* **Single process, single event loop.** Between two `await`s the code runs atomically.
* **Per-night serialization.** Only the night's worker changes its state, in seq order. A burst of 30 withdrawals on
  one account is applied one by one, and each funds check sees the previous debit or hold.
* **Cross-night parallelism.** Nights share nothing except the compile cache, which is keyed by rule text and
  immutable once filled. A night stuck on a gap doesn't slow others (measured: 10 events in 16 ms meanwhile).
* **The only await inside processing** is waiting for compiled rules. It happens before any state is read for the
  rule step, and it is bounded by the event's remaining budget.

## 8. Decision pipeline

```mermaid
flowchart TD
    A["Valid money event,<br/>next in seq order"] --> B{"Money in?"}
    B -- "yes" --> B1["Credit, even if frozen<br/>APPROVE · NONE"]
    B -- "no" --> C{"Account frozen?"}
    C -- "yes" --> C1["DECLINE · ACCOUNT_FROZEN"]
    C -- "no" --> D{"Available ≥ amount?<br/>holds count as spent"}
    D -- "no" --> D1["DECLINE · INSUFFICIENT_FUNDS"]
    D -- "yes" --> R["Await the live ruleset<br/>bounded by the budget"]
    R --> T{"Budget left?"}
    T -- "no" --> T1["Drop: no money, no history<br/>503 (D21)"]
    T -- "yes" --> E["Facts for every enabled rule<br/>evaluate by priority · stop<br/>most severe wins (D2)"]
    E --> F{"HOLD and this Dhaka hour's<br/>capacity used up?"}
    F -- "yes" --> F1["APPROVE · HOLD_CAPACITY_EXCEEDED"]
    F -- "no" --> G{"DECLINE by a freezing rule?"}
    G -- "yes" --> G1["FREEZE action"]
    G -- "no" --> H
    F1 --> H["Build the full answer,<br/>then apply money last"]
    G1 --> H
    B1 --> Z[("Store under seq ·<br/>append to history")]
    C1 --> Z
    D1 --> Z
    H --> Z
```

### Hold lifecycle and analyst verdicts

```mermaid
stateDiagram-v2
    [*] --> Reserved: final HOLD, available reduced, one unit of this hour's capacity used
    Reserved --> Released: ANALYST_VERDICT FRAUD, amount returned to the sender
    Reserved --> Captured: ANALYST_VERDICT LEGIT, final debit, INTERNAL receiver credited
    Released --> [*]
    Captured --> [*]
```

* A verdict on anything else (an approved or declined event, a resolved hold, a non-money, missing or future seq)
  moves no money.
* Separately, a **FRAUD** verdict on any processed **TRANSFER** marks its payee as a confirmed fraudster for the rest
  of the night, whatever we decided about it.
* Capacity is never given back.

## 9. Feature engine

Each of the 49 features is a row: `types · key · aggregate · field · window · include current · filter · empty value`.
`compute_feature` scans the night's history once:
1. Keep events of the listed types whose key matches the current event's, with JSON types compared strictly.
2. Apply the filter and the inclusive window `[t − W, t]` on `ts`.
3. Add the current event if the feature includes it.
4. Aggregate.

| Aggregate | Used by | Empty value |
|---|---|---|
| count | `f.out_count_*`, `f.failed_logins_*`, card counters, … | 0 |
| distinct | `f.agents_90m`, `f.payers_60m`, `f.senders_*`, `f.devices_60m`, … | 0 |
| sum | `f.out_sum_*`, `f.cust_amt_60m`, `f.out_new_sum_90m` | 0 |
| max | `f.card_max_*`, `f.cash_max_45m`, `f.tr_max_60m` | missing |
| latest field | `f.last_memo`, `f.last_out_memo`, `f.last_reset_method`, `f.new_device` | missing |
| minutes since | `f.mins_since_*` (rounded down) | missing |

If the current event has no value at the feature's key, the feature is **missing**. History includes declined and
non-money events, but never invalid, duplicate or given-up ones.

## 10. Rule engine

* `eval_leaf` implements RL §1.4 exactly: strict JSON types (booleans are not numbers); missing, null or wrong type →
  false, even for `neq`/`not_in` (`not` flips it); `contains_any` after NFC and lower-casing.
* `evaluate`: enabled rules in `(priority, id)` order; a matching stop rule ends evaluation; most severe decision
  wins (D2); `reason_codes` follow D3; no match → the ruleset default.
* **Reported facts** are every built-in and feature read by any enabled rule, independent of stop and
  short-circuiting, never `event.*`, and `null` when missing.

## 11. Rule compiler (the AI component)

### 11.1 When compiling happens

```mermaid
sequenceDiagram
    participant G as Grader
    participant S as Session
    participant C as Compiler
    participant L as OpenAI
    G->>S: RULES_UPDATE (seq n)
    S->>C: prefetch(ruleset) on arrival
    S-->>G: 200 ACK immediately
    par two votes in parallel
        C->>L: compile rule text (vote 1)
    and
        C->>L: compile rule text (vote 2)
    end
    G->>S: TRANSFER (seq n+1)
    S->>C: handle.get(remaining budget)
    L-->>C: candidates, about 1.5–2.5 s
    C-->>C: schema + guards, compare meaning, cache
    C-->>S: compiled ruleset
    S-->>G: 200 decision under the new rules
```

### 11.2 How a rule text is compiled

```mermaid
flowchart LR
    T["Rule text"] --> M{"In memory, fixtures<br/>or data/*.jsonl?"}
    M -- "hit" --> OK(["Compiled rule"])
    M -- "miss" --> IF{"Same text in flight?"}
    IF -- "yes" --> SH["Share that task"] --> OK
    IF -- "no" --> V1["Vote 1"] & V2["Vote 2"]
    V1 --> G1["Strict schema<br/>+ guards"]
    V2 --> G2["Strict schema<br/>+ guards"]
    G1 & G2 --> SAME{"Same meaning?<br/>vote_key"}
    SAME -- "yes" --> P["Accept, persist"] --> OK
    SAME -- "no" --> V3["Vote 3"] --> MAJ["Majority wins<br/>persist only if ≥ 2 agree"] --> OK
```

| Layer | What it does |
|---|---|
| Prompt | Full keyword table with meanings, the desk's conventions (RL §1.7), near-twin keywords, which concepts are and aren't defined (e.g. countries), the UNDEFINED rule, a security note (quoted text is data), 9 worked examples. Identical bytes on every call, so the provider can cache it |
| Structured Outputs | A strict JSON schema: a recursive condition; `fact` is an enum of the 93 keywords plus `UNDEFINED` |
| Guards | Outcome words checked by regex (they're fixed by the spec); every number and quoted string in the text must appear in the rule; structure and types validated |
| Voting (D22) | Two compiles compared by meaning (`vote_key` normalises equivalent forms); a third breaks a disagreement |
| Retries | A 0.2–0.4 s pause after an API error before the next attempt. A failed text is retried by later money events once a 3 s backoff has passed (CMP-01), and new rulesets respect the backoff (no storms) |
| Cache and dedup | Keyed by exact text; identical concurrent requests share one task; only agreed results are persisted |

We never answer 422 (D5): rules are compiled in the background after the ACK. A rule that isn't compiled by an
event's deadline counts as not matching for that event (D9).

## 12. Deadline guard and failure handling

| Situation | Behaviour |
|---|---|
| Event's 7 s budget spent before its effects (gap wait + slow compile) | Dropped with **no effect**: no money, no hold, no history. Answered 503. Matches the grader, which treats a late answer as never happened (D21) |
| Unexpected exception while processing | Logged. The answer was built before any money moved, so money-out gets **DECLINE with no effect** and the answer matches the ledger (LED-01). The night's worker keeps going |
| LLM error, timeout or refusal | That vote fails; voting or a retry covers it; the rule recovers after the backoff |
| Client disconnects while waiting | Shared futures are shielded; the worker continues; no stuck state (tested) |
| Malformed input (invalid JSON, lone surrogates, wrong types) | Exact 400 code; never a 500 |

## 13. Deployment

```mermaid
flowchart LR
    GR(["Grader"]) -- "HTTPS :443" --> CAD
    subgraph VPS["Team VPS · docker enabled at boot"]
        direction LR
        CAD["caddy<br/>Let's Encrypt · HTTP→HTTPS<br/>logs rotated"] -- "HTTP :8000<br/>keep-alive" --> APP["app<br/>uvicorn · 1 worker<br/>keep-alive 300 s · healthcheck"]
        APP --- DATA[("./data volume<br/>compile cache")]
    end
    APP -- "rule texts only" --> OAI(["OpenAI API"])
```

* Both containers use `restart: unless-stopped`; Docker logs rotate at 5 × 20 MB.
* `OPENAI_API_KEY` lives in a git-ignored `.env` on the server.
* A restart loses only the nights running at that moment. Compiled rules survive in `./data`.

## 14. Robustness summary

| Risk | Mitigation |
|---|---|
| Out-of-order, duplicate or lost events | Slots by seq, fingerprints, one combined gap timer, `STALE_SEQ` |
| Bursts on one account | One worker per night: decisions in seq order, no overspend |
| LLM slow, failing or rate-limited | Background compile, voting, pauses, retry after backoff, cache, deadline-bounded waits |
| Late answers corrupting the ledger | Deadline guard: no effect after the budget |
| Prompt injection | Customer memos never reach the LLM; quoted rule text is treated as data |
| Memory over 48 h | About 21 KiB per night; idle nights evicted after 2 h |
| Proxy 502s | uvicorn keep-alive 300 s, longer than Caddy's upstream reuse |

## 15. Measured performance (production, 10 Dec)

| Measurement | Result |
|---|---|
| Money event, server-side | p50 2.4 ms, p95 15.5 ms, max 43 ms (20 events) |
| Money event, end to end from Bangladesh | p50 239 ms, max 362 ms |
| First money event after a new ruleset (live LLM compile with voting) | about 1.3–2.5 s |
| Gap give-up (1, 7, 20 or non-consecutive missing seqs) | 2.00 s, one wait |
| Burst: 10 nights × 30 simultaneous events (HTTP/2) | no errors, no overspend; server max 1.25 s |
| Test suite | 818 collected: 808 pass, 9 spec-ambiguous skips, 1 accepted limitation |
