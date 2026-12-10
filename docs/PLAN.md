# Build Plan and Task Tracker

**Deadline:** submissions lock **22:00 BST, 10 Dec 2026**. No commits or redeploys after that. The service must stay
up until **12 Dec 22:00**. Plan written at 18:40 (3h20m left).

Status: `[ ]` not started · `[~]` in progress · `[x]` done (verified) · `[!]` blocked.
A task is marked done only after its **verification** has actually passed.

---

## 1. Live tracker

| ID | Step | Task | Priority | Feeds (marks) | Est. | Depends on | Status |
|---|---|---|---|---|---|---|---|
| T01 | 0 | Document analysis | Critical | all | 15m | — | [x] |
| T02 | 1 | Team decisions (stack ✅, combination ✅, OpenAI ✅, VPS ✅, repo/video ✅) | Critical | all | 10m | T01 | [x] |
| T02b | 2 | README + docs (this plan), team review | Critical | all | 10m | T02 | [~] review |
| T03 | 3 | Scaffold repo + `/health` deployed on HTTPS (VPS) | Must | uptime | 15m | T02 | [~] |
| T04 | 4 | OpenAI latency/accuracy spike → team picks model *(compiler agent)* | Must | RE 14, Conseq 12 | 15m | `OPENAI_API_KEY` in `.env` | [x] |
| T05 | 5 | Request validation (all 400 codes) | Must | Validation 7 | 20m | T03 | [x] |
| T06 | 6 | Session: reorder, gap timer, duplicates, 409s, worker | Must | OOO 12, Idem 9, Conc 12, Iso 6 | 30m | T03 | [x] |
| T07 | 7 | Ledger + decision pipeline + verdicts | Must | Ledger 10, Conseq 12 | 30m | T06 | [x] |
| T08 | 8 | Rule engine (operators, strict types, severity) | Must | RE 14 | 15m | — | [x] |
| T09 | 9 | Keyword table, facts resolver, 49 features | Must | Facts 18 | 35m | T07 | [x] |
| T10 | 10 | Replay harness + Night 0 green with fixture rules | Must | all | 15m | T05–T09 | [x] |
| T11 | 11 | LLM rule compiler (prompt, schema, guards, cache, deadline) *(compiler agent)* | Must | RE, Facts, Conseq | 45m | T04, T08 | [~] merged; needs key |
| T12 | 12 | Compiler eval corpus (~40 rules) + accuracy run *(compiler agent)* | High | RE, Conseq | 25m | T11 | [ ] |
| T13 | 13 | Synthetic nights (ledger, verdicts, freeze, capacity, errors, OOO) | High | all | 25m | T10 | [ ] |
| T14 | 14 | Deploy full service + load/concurrency test on live URL | Must | Conc, Iso, uptime | 20m | T10, T11 | [ ] |
| T15 | 15 | Hardening: compile retries, disk cache, eviction | Nice | uptime, RE | 10m | T11 | [ ] |
| T16 | 16 | Final README: results, hosting, limitations | Must | submission | 10m | T14 | [ ] |
| T17 | 17 | Explanation video | Must | tie-break | 15m | T14 | [ ] |
| T18 | 18 | Final audit + submission form | Must | submission | 7m | all | [ ] |

**Open inputs from the team (blocking):** `OPENAI_API_KEY` in `.env` (T04, T11) · VPS access and a domain (T03
deploy) · URL of an empty GitHub repo (T03 push).

---

## 2. Timeline (BST)

| Time | Work | Checkpoint |
|---|---|---|
| 18:40–18:50 | Team reviews README + docs (Step 2) | Plan approved |
| 18:50–19:05 | Step 3 scaffold + deploy `/health` · Step 4 LLM spike (in parallel) | Public HTTPS URL answers `/health` |
| 19:05–20:05 | Steps 5–9: validation, session, ledger/pipeline, rule engine, features | Unit tests green |
| 19:20 → | *Subagent A* writes the compiler eval corpus (Step 12 data) | |
| 19:30 → | *Subagent B* writes synthetic nights (Step 13 data) | |
| 20:05–20:20 | Step 10: Night 0 replay with fixture rules | **A (20:20): Night 0 = 100 % without the LLM** |
| 19:35–20:35 | Step 11: compiler (interleaved with the above) | |
| 20:35–20:55 | Steps 12–13: compiler accuracy, synthetic nights, fixes | **B (20:55): Night 0 = 100 % with the live LLM** |
| 20:55–21:15 | Step 14: deploy, load test on the live URL | Live URL passes replay + load test |
| 21:15–21:25 | Step 15: hardening, only if everything is green | **Feature freeze 21:25** |
| 21:25–21:45 | Steps 16–17: README final, video | |
| 21:45–21:52 | Step 18: final audit, submit form | **Submitted by 21:52** |
| 21:52–22:00 | Buffer. **Nothing pushed after 22:00** | |

**Go / no-go rules**
* At **A (20:20)**: if Night 0 is not green, stop new work and fix the core first. The core is worth ~74 marks.
* At **B (20:55)**: if compiler accuracy on the corpus is < 80 %, spend the Step 15 slot on prompt fixes instead of
  hardening.
* Cut order if behind: Step 15 → Step 13 depth → compiler retry/cross-checks → self-consistency. **Never cut:**
  validation, ordering, ledger, features, Night 0 replay, deployment, submission.

---

## 3. Step-by-step

### Step 0 · T01 · Document analysis — `[x]`
All three organizer files read (zip = `problem_set/`, sha256 verified). Output: the analysis report in the chat, now
condensed into `docs/SPEC.md`.

### Step 1 · T02 · Team decisions — `[x]`
| Decision | Status |
|---|---|
| Stack: Python + FastAPI | ✅ approved |
| Several matched rules → most severe wins | ✅ approved |
| `reason_codes` policy (DECISIONS D3) | 🟡 please review |
| LLM provider: OpenAI (D13); model picked from the Step 4 measurements | ✅ / ⏳ model |
| Hosting: team VPS, Docker Compose + Caddy (D14) | ✅ |
| GitHub repo owner: team lead | ✅ |
| Video: recorded by the team lead | ✅ |

### Step 2 · T02b · Docs and review — `[~]`
Files: `README.md`, `docs/SPEC.md`, `docs/ARCHITECTURE.md`, `docs/PLAN.md`, `docs/DECISIONS.md`.
**Done when:** the team approves (or edits) the plan and decisions D3, D5–D12, D15–D19.

### Step 3 · T03 · Scaffold and first deploy
1. `git init`; `.gitignore` (`.venv/`, `__pycache__/`, `.env`, `data/`, `problem_set/`, `*.zip`).
2. `requirements.txt`: `fastapi`, `uvicorn[standard]`, `openai`, `python-dotenv` (pinned after install);
   `requirements-dev.txt`: `pytest`, `pytest-asyncio`, `httpx`.
3. `app/main.py` with `/health` and a stub `/decide`; `app/config.py`; `.env.example`.
4. `Dockerfile` (python:3.12-slim, `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`),
   `docker-compose.yml` (`app` + `caddy`), `deploy/Caddyfile`.
5. Copy `problem_set/Night_Watch_Night_0.json` → `tests/fixtures/night_0.json`; write
   `tests/fixtures/compiled_rules.json` with Night 0's official compiled rules (RL p.8).
6. Push to the team lead's GitHub repo. On the VPS: clone, create `.env` (`OPENAI_API_KEY`, `NW_MODEL`, `DOMAIN`),
   `docker compose up -d --build`; ports 80/443 open; `DOMAIN` points at the VPS IP.

**Done when:** `curl https://<host>/health` returns `{"status":"ok"}` from the public URL.

### Step 4 · T04 · LLM spike (in parallel with Step 3)
1. Script `scripts/spike_compile.py`: list the models the key can use, then compile the three Night 0 rule texts
   (R-ATO-02 both phrasings, R-ATO-03) with 2–3 candidate models.
2. Check that the recursive strict JSON schema is accepted by Structured Outputs. If not, use JSON mode + our
   validator.
3. Measure latency (5 runs per model): non-reasoning models at `temperature 0`, reasoning models at low effort.
4. Compare every output with RL p.8.

**Done when:** a table of model × exact-match × p50/p95 latency exists. **The team picks the model** (D13).

### Step 5 · T05 · Validation (`app/validation.py`, `app/timeutil.py`, `app/constants.py`)
1. Strict timestamp parser (`YYYY-MM-DDTHH:MM:SS+06:00`, real calendar date).
2. `is_int(v)` that rejects booleans; per-type field specs (required fields, types, enums, nested blocks; `memo`
   optional; `first_seen` key required but may be null).
3. Precedence exactly as DECISIONS D8; `UNKNOWN_ACCOUNT` for `account_id` and INTERNAL payees.

**Verify:** `tests/unit/test_validation.py`, one valid and several invalid events for every code (incl. `amount: true`,
`amount: 0`, `"rail":"SWIFT"`, `ts` with `Z`, missing `first_seen` key vs `first_seen: null`).

### Step 6 · T06 · Session manager (`app/session.py`)
1. `SessionManager`: create on `SESSION_START`, duplicate-start handling, TTL eviction task.
2. `Session.submit`: fingerprint (D6); duplicates (pending or done) → same future; `PAYLOAD_MISMATCH`; `STALE_SEQ`.
3. Worker + gap logic exactly as ARCHITECTURE §6; request budget cap.

**Verify:** `tests/unit/test_ordering.py` with a stub pipeline: in-order; reversed wave `[4,3]`; dropped seq → give-up
after ~1.5 s → late copy → 409 STALE_SEQ; duplicate before and after processing; mismatch; 30 concurrent submits
processed in seq order; two sessions interleaved independently.

### Step 7 · T07 · Ledger + pipeline (`app/ledger.py`, `app/pipeline.py`, `app/explain.py`)
1. Ledger: credit, debit, reserve, release, capture, freeze, `hour_key`, capacity counters.
2. Pipeline steps 1–7 (SPEC §6.2), money responses with `balance_after` and `explanation`, plain ACK for the rest.
3. `ANALYST_VERDICT` (SPEC §6.4) and `confirmed_fraud` marking.
4. History append after processing (with the decision); keep the stored response per seq.

**Verify:** `tests/unit/test_ledger.py`: insufficient funds; frozen decline; credit into a frozen account; HOLD then
FRAUD (released) and LEGIT (captured, INTERNAL credited); verdict on a non-HOLD (no effect); capacity exhaustion
→ `HOLD_CAPACITY_EXCEEDED` + debit; capacity per Dhaka hour; freeze action and later decline.

### Step 8 · T08 · Rule engine (`app/rules/engine.py`)
1. `json_type`, every operator, missing and type-mismatch semantics, NFC + lower-case `contains_any`.
2. Ruleset evaluation: priority, id ties, stop, default, **most severe wins**, reason policy (D3), freeze flag,
   `reported_keywords`.

**Verify:** `tests/unit/test_engine.py` truth tables: `neq` on missing = false, `not(neq on missing)` = true,
`eq true` vs `1`, `in` with mixed types, empty `all`/`any`, `contains_any` with `""`, Bangla NFC, stop vs non-stop
order, severity.

### Step 9 · T09 · Facts and features (`app/rules/keywords.py`, `app/facts.py`, `app/features.py`)
1. `keywords.py`: all 93 keywords with meanings (also used by the compiler prompt and validator).
2. `facts.py`: `event.*` resolver (only listed paths), the 8 built-in facts.
3. `features.py`: FeatureSpec table for all 49 features (SPEC §8.3) + the six aggregators.

**Verify:** `tests/unit/test_features.py`: one test per feature family incl. window edges (exactly W minutes before
counts), "+cur" features, missing key on the current event → missing, `f.dev_big_60m` ignoring cash-outs,
`f.last_memo` when the latest transfer has no memo, distinct with mixed types; Night 0 seq 6 facts.

### Step 10 · T10 · Replay harness + Night 0 (`tests/replay/replay.py`)
1. Reads a night file; sends `seq` deliveries one by one (await each), and `ooo` blocks concurrently in the
   wave's `order` with ≤ 100 ms stagger.
2. Compares status + every graded field (`decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`,
   each fact). Ignores `explanation`. Prints a diff and pass rate.

**Verify:** `NW_COMPILER_MODE=fixtures` → Night 0 = **100 %**. → **Checkpoint A**.

### Step 11 · T11 · Rule compiler (`app/rules/schema.py`, `prompt.py`, `compiler.py`)
1. Output schema + `validate_compiled` (ARCHITECTURE §11.3).
2. System prompt: keyword table (from `keywords.py`), conventions, operator words, near-twin warnings, UNDEFINED
   rule, examples.
3. `Compiler`: memory/fixture/JSONL cache, in-flight dedup, background compile + prefetch, `RulesetHandle.get(deadline)`
   with partial results, one retry on guard failure (refused or empty output counts as a failure), timeouts.
4. Wire into `session` (`SESSION_START`, `RULES_UPDATE`) and `pipeline` step 4.

**Verify:** Night 0 replay with `NW_COMPILER_MODE=llm` and an empty cache = **100 %**; the second run hits the cache
(no LLM calls). → **Checkpoint B**.

### Step 12 · T12 · Compiler eval (`tests/compiler_eval/`)
1. *Subagent A* writes `corpus.jsonl`: ~40 rule texts following SPEC §9 with their exact compiled JSON. Covers every
   operator, nested `all`/`any`/`not`, typed values ("the number 1", "the string \"7000\""), enums in plain words,
   quoted Bangla strings, near-twin keywords, undefined concepts, all outcome phrasings, outcome-first sentences.
   **Reviewed by a human before use.**
2. `run_eval.py`: exact match of canonical JSON, per-category accuracy, latency p50/p95.

**Verify:** accuracy ≥ 90 %; every failure is inspected and, if systematic, fixed in the prompt.

### Step 13 · T13 · Synthetic nights (`tests/nights/`)
*Subagent B* writes 4–6 small nights in the Night 0 file format, with hand-computed expected responses: ledger
(holds, verdicts, INTERNAL), freeze, capacity, invalid events, duplicates, dropped events with late copies, a
30-event burst. Uses fixture-compiled rules so they test the engine, not the LLM. **Expected outputs are reviewed by a
human** (avoid testing the code against itself).

**Verify:** all nights 100 %, or each difference is explained and fixed.

### Step 14 · T14 · Deploy and load test
1. Deploy the latest build; set env vars; confirm a single worker.
2. `scripts/load_test.py`: 10 concurrent nights, a 30-request burst on one account, duplicates and out-of-order
   waves; record max latency.
3. Replay Night 0 against the **live URL**.

**Verify:** live Night 0 = 100 %; no overspend; max latency < 7 s; no errors in the logs.

### Step 15 · T15 · Hardening (only if green at 21:15)
Compile retry on guard failure; JSONL cache persisted and preloaded; session eviction; per-event exception guard
(D17); structured logging.

### Step 16 · T16 · Final README
Fill URL, hosting, test results (unit count, Night 0, synthetic nights, compiler accuracy, latency), known
limitations, and how to run.

### Step 17 · T17 · Explanation video (~3–4 min)
Script: problem in one sentence → architecture diagram → one night end to end (Night 0: out-of-order wave, rules
update, HOLD with facts) → how the AI compiler is kept exact (constrained vocabulary, guards, cache, memo isolation) →
testing results → limitations.

### Step 18 · T18 · Final audit and submission
Checklist:
- [ ] Live `/health` OK; live Night 0 replay 100 %
- [ ] Single worker; both containers `restart: unless-stopped`; `OPENAI_API_KEY` set on the VPS; API credit
      sufficient for 48 h
- [ ] No secrets in git history (`git log -p | grep -E "sk-[A-Za-z0-9_-]{20,}"` → nothing)
- [ ] Repo public or shared with the organizer account; README complete
- [ ] Form submitted: base URL, repo, video, **before 22:00**
- [ ] After 22:00: no pushes or redeploys; monitor uptime until 12 Dec 22:00

---

## 4. Agent plan

| Agent | Branch | Work | Output |
|---|---|---|---|
| Lead (Claude, this session) | `feat/core-engine` | Steps 5–10, 13, 14–16: validation, session, ledger, pipeline, rule engine, features, replay harness, integration, deploy | the service |
| Compiler agent (Claude, teammate's account) | `feat/rule-compiler` | Steps 4, 11, 12: `app/rules/{keywords,schema,prompt,guards,compiler}.py`, spike, eval corpus. Brief: [`BRIEF_RULE_COMPILER.md`](BRIEF_RULE_COMPILER.md) | the compiler + `docs/COMPILER.md` |
| Subagent B (from this session) | — | Synthetic nights (Step 13 data), after the data model is fixed (~19:30) | `tests/nights/*.json` |

* **Interface contract:** BRIEF §3. Until the compiler branch merges, the core engine uses a fixtures-only stand-in
  with the same interface.
* **Merge order:** `feat/rule-compiler` publishes `keywords.py` first (~19:20) → the lead merges it early → final
  merge of both branches into `main` at ~20:45, followed by Night 0 with the live LLM (Checkpoint B).
* Everything another agent produces is **reviewed in this session** before it is trusted.

---

## 5. Deviations and change log

| Time (BST) | Change | Reason |
|---|---|---|
| 18:40 | Plan created | — |
| 18:45 | LLM provider → OpenAI; hosting → team VPS (Compose + Caddy); repo and video → team lead | Team decisions |
| 18:50 | Step 3 local part done: scaffold + docs committed (`f13f0ca`) and pushed to `github.com/ShadatHossainRony/Tech-Amateurs` (remote uses SSH) | HTTPS push had no credentials; SSH key works |
| 19:45 | Domain set: `tech-amateurs.shadathossainrony.dev` (Caddyfile, compose, .env.example, runbook, README). DNS A record still missing | Waiting on DNS |
| 21:04 | Audit (6 parallel agents, 818 tests) → 9 fixes with regression tests (`0493a8f`) → redeployed → production verified: Night 0 40/40, demo 26/26, live LLM 146/146, HTTP/2 bursts clean. README final | Ready to submit |
| 19:38 | Restart persistence verified: restarted container (new process 19:36:30) and a fresh local process both served all 10 cached rules with 0 LLM calls, 146/146 checks. Independent synthetic nights (1322 checks) all pass; replay harness now rejects extra fact keys | — |
| 19:40 | Model chosen (gpt-5.4-mini, low). Live Docker tests with real LLM compiles: 146/146 checks; hard compiler set 15/16 (miss is equivalent) | T04 done |
| 19:25 | Compiler branch merged into `feat/core-engine` (132 tests pass). Production-like run verified: prod deps only, Night 0 40/40, missing key fails safely, load test clean | Next: key in `.env` → model spike → local Docker run → in-depth tests |
| 19:20 | Core engine done on `feat/core-engine`: T05–T10 verified (109 tests incl. Night 0 = 40/40 checks, live-server replay, load test 6 nights × 30-burst with no errors). Compiler branch's keywords/schema/guards merged early; keyword sets identical | Ahead of plan (Checkpoint A was 20:20) |
| 19:00 | Work split: compiler (T04, T11, T12) → second Claude agent on `feat/rule-compiler` per `docs/BRIEF_RULE_COMPILER.md`; core → this session on `feat/core-engine` | Parallel branches |
