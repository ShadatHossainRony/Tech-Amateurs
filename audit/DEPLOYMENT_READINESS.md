# Deployment readiness (deadline auditor, 2026-12-10 20:43 BST)

Verdict: **ready**. Production is up, correct on the replay (40/40), answers in time under burst. Remaining risks are operational (below); none needs a code change before 22:00.

| Item | Status | Evidence / note |
|---|---|---|
| One process, one uvicorn worker | OK | `Dockerfile` CMD `--workers 1`; compose has no `replicas`/`deploy:`; live header `server: uvicorn` behind `via: 1.1 Caddy` |
| Restart policy | OK | both services `restart: unless-stopped` |
| Survives VPS reboot | **Verify** | needs `systemctl is-enabled docker` = enabled on the VPS (DL-07); `DEPLOY.md:104` assumes it |
| Keep-alive vs Caddy reuse | OK | uvicorn `--timeout-keep-alive 300` > Caddy upstream idle keep-alive (2 min default) → no reuse-after-close 502 race |
| Proxy timeouts vs 8 s | OK | Caddyfile sets none; Caddy defaults: dial 3 s, no response-header/read timeout → Caddy never cuts a 7.5 s answer |
| Caddy retrying POSTs | OK | no `lb_try_duration`/`lb_retries`; Caddy defaults to no retries (single upstream), so a POST is never sent twice |
| Log growth | **Recommend** | no `logging:` options → docker json-file unbounded (DL-05). ~150 B per event, low risk for 48 h. Add `logging: {driver: json-file, options: {max-size: "20m", max-file: "5"}}` only at a quiet moment (needs container recreate = loses live nights) |
| `./data` volume | OK | `./data:/srv/data`, holds `compile_cache.jsonl` (append-only, one line per new rule text, KB-sized); survives restarts |
| Healthcheck | OK (limited) | `urllib` → `127.0.0.1:8000/health`, no external dependency (no LLM, no DNS). Unhealthy does not trigger a restart (DL-06) |
| TLS certificate | OK | Let's Encrypt YE1, valid to 2027-03-10; certs in named volume `caddy_data` (survive restarts) |
| HTTP → HTTPS | OK | 308 to https (Caddy automatic) |
| Validation errors | OK | exact bodies in PERFORMANCE_REPORT.md |
| Deadline (8 s rule) | OK | app answers ≤ 7.5 s server-side by construction; measured server max 3.3 s under 5×30 cold bursts |
| Cold-connection bursts | **Watch** | 1 of 2 runs with ~190 simultaneous new TLS connections had a client max of 11.9 s and 1 event given up (STALE_SEQ); SYN retransmits observed (DL-08). Check `nstat -az TcpExtListenOverflows TcpExtListenDrops` on the VPS; raise `net.core.somaxconn` / `tcp_max_syn_backlog` if non-zero |

## 48-hour risks
1. **LLM quota / billing / key revocation.** A failed compile leaves a rule "failed" → the night uses the ruleset default (in time, but wrong decisions for that rule). Check the OpenAI usage limit covers 48 h of grader traffic (×2–3 calls per new text with D22 voting); keep `./data/compile_cache.jsonl` (already-seen texts never call the LLM again).
2. **VPS reboot**: lost nights in progress are unavoidable; make sure docker starts on boot (item above).
3. **Disk**: logs (DL-05) and the cache are small; check `df -h` once.
4. **Do not redeploy during grading** unless necessary: any `docker compose up -d` that recreates `app` drops all in-memory nights.
5. Memory: ≈21 KiB per short night (measured), TTL eviction every 5 min after 2 h idle → bounded.
