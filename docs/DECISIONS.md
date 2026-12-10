# Decisions and Assumptions Log

Every choice that the spec does not dictate. **Status:** ✅ approved by the team · 🟡 proposed (needs review) ·
⏳ pending input · 📌 fixed by the spec (recorded for clarity).

| ID | Decision | Status | Why | Alternatives considered | Switch |
|---|---|---|---|---|---|
| D1 | **Python 3.12 + FastAPI + uvicorn, one worker, asyncio, in-memory state** | ✅ 18:35 | Big integers, fastest to write, a single event loop removes data races | TypeScript/Fastify (64-bit JSON integer problem), Go (slower to write) | — |
| D2 | **Several matched rules: the most severe decision wins** (DECLINE > HOLD > APPROVE) | ✅ 18:35 | Spec step 6 reads like aggregation ("final decision… *any* matched DECLINE rule"), and stop flags only matter for decisions under this reading | First matched rule decides | `engine.SEVERITY` |
| D3 | **`reason_codes` when rules match** = reasons of *all* matched rules in evaluation order, duplicates removed; `NONE` dropped when any other reason is present (`["NONE"]` only if nothing else). No match → `[default.reason]` | 🟡 | Spec: "from the matched rules… order matters… `["NONE"]` when there is nothing to report". Order only matters if several reasons appear | (b) reasons of matched rules whose decision equals the final decision; (c) reason of the first most-severe rule only | `NW_REASON_POLICY` = `all_matched` \| `final_decision_only` |
| D4 | Freeze only when the final decision is DECLINE and a matched DECLINE rule has `freeze` | 📌 PS §10.2 | — | — | — |
| D5 | **Always ACK `SESSION_START`/`RULES_UPDATE`; compile in the background; never answer 422** | 🟡 | 422 is never the expected answer (RL §1.8), so it can only lose that event's checks. Later events are graded against the correct rules either way | Compile synchronously and answer 422 on failure | — |
| D6 | **Duplicate detection compares the canonical payload without `received_at`** | 🟡 | `received_at` reflects network delay and "no rule and no pipeline step uses it". A re-delivered copy might carry a different value, and treating that as a mismatch would cost idempotency marks | Compare everything | `session.FINGERPRINT_EXCLUDE` |
| D7 | **Gap timer**: when `next_seq` is missing and later events wait, give up the whole gap at `first waiting arrival + gap_timeout_ms + 500 ms grace` (2.0 s), **extended while events of the night keep arriving until it has been quiet for 1 s, capped at 4.0 s** (`NW_GAP_GRACE_MS`, `NW_GAP_QUIET_MS`, `NW_GAP_MAX_MS`). Absorbs slow request intake (seen over the internet with many new TLS connections). Safe: a late copy comes ≥ 4 s after the reference gives up (≈ 5.5 s after the wave), and during a real loss the night is silent, so we give up at the base time | 🟡 | Stagger ≤ 100 ms and late copies ≥ 4 s after give-up leave a wide safe margin. Measuring from arrival keeps us aligned with the reference even when our worker was busy | Timer from when the worker noticed the gap; per-seq timers | — |
| D8 | **Validation order**: JSON → object → envelope presence → envelope types → `UNKNOWN_TYPE` → `UNKNOWN_SESSION` → type fields presence → type fields types/values → `UNKNOWN_ACCOUNT` → (in session) duplicate / `PAYLOAD_MISMATCH` / `STALE_SEQ` | 🟡 | Each invalid test event has exactly one problem, so order only matters in edge cases. This order checks the cheapest, most general things first | — | — |
| D9 | **Compile failure**: a rule that cannot be compiled (after one retry) or misses the deadline is treated as **never matching**; the other rules work normally | 🟡 | Most likely to keep the other rules' answers right | Fall back to the previous ruleset; use default for everything | — |
| D10 | A `default` decision of HOLD (no rule matched) also uses hold capacity (step 5) | 🟡 | Step 5 says "the decision is HOLD", without restricting it to rules | Only rule HOLDs count | — |
| D11 | A FRAUD verdict whose `ref_seq` was never processed (lost, given up, future) has no effect at all, not even payee marking | 🟡 | We never saw that transfer, so we cannot know its payee | — | — |
| D12 | Undefined concepts compile to a leaf with fact `UNDEFINED:<what it said>`, which always reads missing. Such names are **left out** of `facts` | 🟡 | Spec: "echo them as null or leave them out"; leaving out is simplest | Echo as `null` | — |
| D13 | **LLM: OpenAI `gpt-5.4-mini`, reasoning effort `low`**, Structured Outputs with a strict JSON schema. Measured: Night 0 texts 15/15; 57-case corpus 57/57; 16 hard cases 15/16 (the miss is a semantically identical single-child `any`); p50 1.5–1.7 s, max 2.4 s. Live in Docker: 146/146 checks | ✅ 19:40 (team) | 100 % with the shortest worst-case latency, so a guard retry still fits the 8 s budget | gpt-5.5 / gpt-6-luna (also perfect, max ≈ 4.7 s); gpt-4.1 (fastest but mapped an undefined concept to a near keyword) | `NW_MODEL`, `NW_REASONING_EFFORT` |
| D14 | **Hosting: the team's VPS.** Docker Compose (`app` + `caddy`), HTTPS via Caddy + Let's Encrypt, `restart: unless-stopped` | ✅ 18:45 · domain `tech-amateurs.shadathossainrony.dev` (19:45) | Always on, full control, no idle sleep | Railway, Fly.io, Render | — |
| D15 | Organizer PDFs and zip are **not committed**; `Night_Watch_Night_0.json` is copied to `tests/fixtures/` | 🟡 | Avoid redistributing organizer documents; keep the practice night as a test | Commit everything | `.gitignore` |
| D16 | stdlib `json` for parsing; `NaN`/`Infinity` constants are rejected as `MALFORMED_JSON` | 🟡 | Exact big integers; those constants are not valid JSON | orjson | — |
| D17 | **Internal error policy**: never crash; log the event. Non-money events get the plain ACK. Money events get the rule default decision, with the ledger untouched if the error happened before step 7 | 🟡 | A well-formed answer can still pass some checks; a 500 passes none | Return 500 | — |
| D18 | Sessions are evicted after 2 h without activity | 🟡 | Bounded memory over the 48 h window; nights are short | Keep forever | `NW_SESSION_TTL_S` |
| D19 | A `SESSION_START` whose `seq` is not 1 is still accepted as the start (seq taken from the event) | 🟡 | Spec says seq 1 is always SESSION_START; we don't invent an error code for it | `INVALID_FIELD` | — |
| D20 | The GitHub repo is owned by the team lead, who also records the video | ✅ 18:45 | — | — | — |
| D22 | **Compiler voting**: each new rule text is compiled twice in parallel; if the two mean the same (compared after normalising equivalent forms), use it, otherwise a third compile decides by majority (`NW_COMPILE_VOTES`, default 2; 1 = off). Plus a prompt line naming which countries ARE defined (merchant, remittance source) after measuring 7/10 wrong UNDEFINED for "the merchant's country" | ✅ 20:32 (team) | A random mistranslation must now happen twice the same way; measured 57/57 and 16/16 (by meaning) with p50 ≈ 1.6–1.9 s, max ≈ 2.5 s | Single compile (one bad call is cached for the night) | `NW_COMPILE_VOTES` |
| D21 | **Deadline guard** (organizers' 8-second rule): an event whose 7 s budget is spent before its effects are applied is dropped with no effect (no money, not in history) and answered `503 TIMEOUT`, because the grader treats a late event as never happened | ✅ 20:05 | Keeps our ledger identical to the grader's even if something is unexpectedly slow | Apply anyway (ledger diverges) | `NW_REQUEST_BUDGET_S` |

## Open questions for the organizers (if a channel exists)

1. How is the final decision chosen when several non-stop rules match (D2), and which reasons are reported (D3)?
2. Does a duplicate delivery keep the same `received_at` (D6)?
3. Where is the *Night Watch Participant Guidelines* document (conduct rules, submission form, video format)?

## Change log

| Time (BST) | Change |
|---|---|
| 18:35 | D1, D2 approved by the team. Log created |
| 18:45 | D13 provider = OpenAI; D14 hosting = team VPS; D20 repo owner and video. Docs updated to match |
| 21:30 | D21: per-event budget 7.0 → 6.0 s (`NW_REQUEST_BUDGET_S`): a failing compile now answers at about 6 s instead of 7 s, leaving room for a new TLS connection from the grader. Measured: slowest successful voted compile about 3.2 s |
| 20:32 | D22: compiler voting + country clarification in the prompt |
| 20:08 | Organizers' 8-second rule reviewed: D21 deadline guard added; D7 base back to 2.0 s (events of a wave arrive within 100 ms), cap 4.0 s. Rate limits measured: 5000 RPM / 2M TPM |
| 20:05 | D7: adaptive gap wait (extend while the night is active, 1 s quiet, 4.5 s cap) after production showed a straggler beyond 3.0 s with 3 nights |
| 19:52 | D7: grace raised to 1500 ms after production load tests over the internet showed request intake spread > 2 s at 6 concurrent nights |
| 19:40 | D13: model = gpt-5.4-mini (low effort) after the spike, the 57-case eval and the 16 hard cases |
| 19:20 | D7: added a 500 ms grace (`NW_GAP_GRACE_MS`) after the load test showed request intake can lag under heavy concurrency |
