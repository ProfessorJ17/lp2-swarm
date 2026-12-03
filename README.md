# LP2 Swarm — distributed grind27 seed sweep

Public volunteer compute for the Liber Primus LP2 cryptanalysis project.
Workers lease 2^24-seed chunks across two work fronts — the **S2T lane**
(the still-unfinished tail of the local 2^32 Py2.7-MT `exact`/`random29`
sweep, leased top-down to meet the local run in the middle) and the
**6 queued reducer lanes** (Q1–Q6 × 2^32) — run the panel-R36 `grind27`
engine locally, and report results to a central coordinator. Dashboard:
`solver.html` (hosted on the project GitHub Pages site at havoc.my.id).
Live coordinator: `https://lp2.caimeo-ai.online` (named Cloudflare tunnel).

## Layout

| file | purpose |
|---|---|
| `coordinator.py` | public work server (stdlib only). Run on any always-on host. |
| `worker.py` | self-bootstrapping worker: downloads engine + compiles + joins. |
| `join.sh` / `join.ps1` | one-line join scripts (curl-pipe / irm). |
| `solver.html` | live dashboard — copy into the `covah` repo root for GitHub Pages. |
| `grind27.c`, `engine.dat`, `panel_lm.f32`, `english_quadgrams.txt` | engine + frozen panel-R36 data (~1.8 MB). |

## Run the coordinator

```bash
python3 coordinator.py --port 8377
# expose publicly (free, no account):
cloudflared tunnel --url http://localhost:8377   # gives https://*.trycloudflare.com
# or on an always-on VPS: python3 coordinator.py --port 8377  (behind any TLS proxy)
```

State persists in `dist_state.json`; every chunk report appends to
`dist_results.jsonl` (the audit ledger — seed ranges, best_pmax, candidates).

## Identities & leaderboard

Every solver claims a **name + optional email** once (`POST /register`);
the server issues a secret token that the worker stores locally
(`.lp2_identity.json`, mode 600) and sends with every lease/report — so
nobody can impersonate another solver or forge stats. Names are
case-insensitive unique; emails (if given) are unique per solver and can
be changed anytime by re-registering the same name with a new email.
All-time stats (chunks, seeds, share %, best pmax, hardware specs,
first/last seen) are public on the dashboard leaderboard and persist in
`dist_results.jsonl` even across coordinator restarts.

On the dashboard, use **"claim your solver tag"** to reserve your name
before joining — then use the same name+email in the join command.

## Join (anyone)

Linux/macOS:
```bash
curl -sL https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/join.sh | bash -s -- https://lp2.caimeo-ai.online YOURTAG you@mail.com
```

Windows PowerShell (the `Set-ExecutionPolicy` prefix bypasses the default
script-block — it only applies to that one PowerShell window):
```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
irm https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/join.ps1 -OutFile $env:TEMP\lp2join.ps1
& $env:TEMP\lp2join.ps1 -Server https://lp2.caimeo-ai.online -Name YOURTAG -Email you@mail.com
```
Or skip the script entirely — `worker.py` is pure Python:
```powershell
irm https://raw.githubusercontent.com/ProfessorJ17/lp2-swarm/main/worker.py -OutFile $env:TEMP\lp2worker.py
python $env:TEMP\lp2worker.py --server https://lp2.caimeo-ai.online --name YOURTAG --email you@mail.com
```
(Name/email may be omitted — you'll be prompted.)

Requirements: Python 3.8+ and a C compiler (`gcc`/`clang`/`cc`). First run
downloads ~1.8 MB of engine data, compiles with `-O3 -fopenmp`, self-tests
against the known planted vector, then starts leasing chunks. Ctrl+C leaves
gracefully — unfinished leases auto-requeue after 30 min.

## Dashboard

Open `solver.html` (already configured with the live coordinator), Connect.
Shows chunk/lane progress, seeds/sec, ETA, the all-time solver leaderboard
(name, email, machine specs, share %, best pmax, online status), and the
recent report feed. All endpoints are public and CORS-enabled; writes
require a registered token.

## Honesty / integrity notes

- Every chunk result is range-stamped (`seed_start..seed_end`) and logged to
  `dist_results.jsonl` — coverage claims remain auditable.
- Workers self-test the engine before reporting; a broken build refuses to
  join rather than emit junk.
- `candidates` (pmax ≥ 5.0) are shipped back for later Python adjudication —
  nothing is auto-certified. Claim bar: 7.634 (exact) / 7.384 (pair).
- This is cryptanalysis of a public puzzle artifact (Cicada 3301, 2014).
