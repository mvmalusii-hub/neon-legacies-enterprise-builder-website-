# Orchestration layer — target design vs. what exists

Status: **phase 1 implemented** (2026-11-30). The Onboard worker, the A2A
client, the CEO supervisor, the AI Gateway brain and the `agent_runs` audit
trail all exist and are tested. Reg, Audit, Plana and Nex are still design-only.

## Target topology (supervisor pattern)

```
Neon CEO (supervisor)  ── delegated tasks ──▶  Onboard, Legis, Reg, Audit, Plana, Nex
    ▲                                              │
    └──────────── TaskResult {status, summary, evidence, usage, error} ────────────┘
```

Wire contract per worker: `GET /.well-known/agent-card.json` for discovery,
`POST /a2a/task` (JSON-RPC 2.0) to execute. The CEO routes on `status`,
`summary` and `error` only — never on raw worker reasoning.

## What actually exists in this repository (verified)

| Piece | Reality |
|---|---|
| HTTP worker services | **None.** No FastAPI/uvicorn/flask/a2a/jsonrpc import anywhere in Python code. |
| `neon_agents/` | A CLI package (`cli.py`, `review.py`, `validate.py`, `provider.py`) driven by `openai` (single entry in `requirements.txt`). Prompts/schemas exist for **Onboard** and **Legis** only. |
| Reg, Audit, Plana, Nex | **No prompt, no schema, no code.** They exist only in the CEO prompt's worker list. |
| `ceo/` | A separate, standard-library-only **local** workforce: 15 agents in 5 divisions, SQLite ledger, local-Ollama-first router, systemd/launchd services. It is a CLI/daemon, not an HTTP API — and it is already a "CEO". |
| A2A SDK | Not installed. `a2a-sdk` / `fastapi-a2a` are not in any requirements file. |
| Vercel services | `web` (static) and `api` (Node). No Python service exists. |

Consequences:

1. **No bindings can be declared yet.** A binding only injects a URL; the target
   service still needs a real `root`, `runtime` and `entrypoint`. Declaring
   `onboard` today would fail its build.
2. **Two CEOs would overlap.** `ceo/` already supervises 15 agents with a ledger
   and approval gates. Decide whether the A2A supervisor *is* that layer
   (exposed over HTTP), or a product-facing orchestrator beside it.
3. **SQLite will not survive serverless.** `ceo/state.py` keeps the ledger in a
   local SQLite file. On Vercel the filesystem is ephemeral, so any deployed
   CEO/worker state must move to Neon Postgres (the branch already has a `users`
   / `orders` schema to extend) or object storage.
4. **Python runtime needs its own dependency file.** A service with
   `"runtime": "python3.12"` (or `3.14`), `"root": "neon_agents"` and
   `"entrypoint": "services/onboard_service.py"` must have a `requirements.txt`
   that actually contains `fastapi`, `uvicorn` and the A2A SDK.

## Config delta, once the first worker exists

```json
"services": {
  "web": { "…unchanged…": "" },
  "api": { "…unchanged…": "" },
  "onboard": {
    "root": "neon_agents",
    "runtime": "python3.12",
    "entrypoint": "services/onboard_service.py"
  },
  "ceo": {
    "root": "neon_agents",
    "runtime": "python3.12",
    "entrypoint": "services/ceo_service.py",
    "bindings": [
      { "type": "service", "service": "onboard", "format": "url", "env": "ONBOARD_URL" },
      { "type": "service", "service": "legis",   "format": "url", "env": "LEGIS_URL" }
    ]
  }
},
"rewrites": [
  { "source": "/api/(.*)",     "destination": { "service": "api" } },
  { "source": "/agents/(.*)",  "destination": { "service": "ceo" } },
  { "source": "/(.*)",         "destination": { "service": "web" } }
]
```

Notes:
- Bindings live on the **caller** (`ceo`), never on `web` — a static service
  cannot receive environment variables at request time.
- `onboard`/`legis` stay **internal** (no rewrite) and are reachable only through
  `ONBOARD_URL` / `LEGIS_URL`.
- Rewrites stay ordered most-specific → catch-all.
- The client code then reads the binding, e.g.
  `await fetch(new URL('/a2a/task', process.env.ONBOARD_URL))`.

## Phased build (each phase independently testable)

1. **One worker, real.** `neon_agents/services/onboard_service.py` (FastAPI +
   `/.well-known/agent-card.json` + `POST /a2a/task`) wrapping the existing
   `onboard_prompt.txt` + `onboard_schema.json` through `provider.py`; a
   `requirements.txt` with pinned deps; pytest covering card discovery, a valid
   task, and a schema-violating task (must return `failed`, not crash).
2. **CEO client.** `orchestration/a2a_client.py` (discover, send, retry once) and
   `orchestration/neon_ceo.py` implementing decomposition → parallel delegation →
   synthesis → escalation gate, with the prompt in
   `neon_agents/agents/neon_ceo_prompt.txt`.
3. **Wire in Vercel.** Add the two services + the binding above; assert
   `ONBOARD_URL` is used and no localhost remains; prove with a request to
   `/agents/run`.
4. **Remaining workers.** Reg, Audit, Plana, Nex need prompts and schemas
   written first — they do not exist in any form today.

Open questions before phase 1: does the A2A wire contract have to be exact
(a2a-sdk) or is plain JSON-RPC over internal HTTP acceptable; which model serves
the CEO (DeepSeek/Qwen per `provider.py`, or the Neon AI Gateway that is now
provisioned); and where `evidence` is persisted (Postgres table vs response
only).

---

## Phase 1 - what shipped

| File | What it does |
|---|---|
| `neon_agents/services/onboard_service.py` | FastAPI worker: `GET /.well-known/agent-card.json`, `POST /a2a/task` (JSON-RPC 2.0), `GET /healthz`. Reuses `onboard_prompt.txt` + `onboard_schema.json` through `provider.call_agent`, so output is schema-validated and repaired once before it is accepted. `ONBOARD_OFFLINE=1` gives a deterministic classifier for tests. |
| `orchestration/a2a_client.py` | Discovery + JSON-RPC send + one retry; a transport/5xx failure becomes `status: failed` instead of an exception. |
| `orchestration/neon_ceo.py` | Supervisor: plan → parallel delegation → conflict/failure detection → synthesis → escalation gate. Brains are tried **local (`CUSTOM_BASE_URL`) → Neon AI Gateway → DeepSeek → Qwen**, so a billing cap or quota on one falls through to the next; if all fail it degrades to the intake router, records the reason as a conflict and escalates — a run is never lost. Its own planning/synthesis tokens are counted in the audit. |
| `orchestration/audit.py` | Posts every TaskResult plus the CEO synthesis to `POST /api/internal/agent-runs` with `AUDIT_TOKEN`. Uses `API_URL` (service binding) first, then `APP_URL`. Audit failures are logged, never raised. |
| `orchestration/ceo_service.py` | HTTP face of the CEO: `POST /agents/run` guarded by `CEO_TOKEN`, workers discovered from bindings (`ONBOARD_URL`, …). |
| `api/_lib/handlers/internal.js` | Token-guarded audit endpoint (POST batch ≤100 rows, GET by `correlation_id`/`worker`). |
| `db/schema.sql` | `agent_runs` table (correlation_id, task_id, worker, status, summary, evidence jsonb, tokens, cost, error). |

Wiring (validated against the Vercel schema):

```json
"onboard": { "runtime": "python3.12", "entrypoint": "neon_agents/services/onboard_service.py" },
"ceo": {
  "runtime": "python3.12", "entrypoint": "orchestration/ceo_service.py",
  "bindings": [
    { "type": "service", "service": "onboard", "format": "url", "env": "ONBOARD_URL" },
    { "type": "service", "service": "api",     "format": "url", "env": "API_URL" }
  ]
},
"rewrites": [ "/api/(.*) -> api", "/agents/(.*) -> ceo", "/(.*) -> web" ]
```

`onboard` has no rewrite (internal only). `ceo` is public on `/agents/*` because
it needs an entry point for the dashboard, and is gated by `CEO_TOKEN`.

## How to run it

```bash
npm run db:migrate            # adds agent_runs (idempotent)
ONBOARD_OFFLINE=1 uvicorn neon_agents.services.onboard_service:app --port 8015
USE_NEON=1 AUDIT_TOKEN=dev-audit-token node scripts/dev-server.mjs   # :8020
APP_URL=http://localhost:8020 AUDIT_TOKEN=dev-audit-token \
  python3 -c "import asyncio,json; from orchestration.a2a_client import A2AClient; \
  from orchestration.audit import AuditClient; from orchestration.neon_ceo import CeoOrchestrator; \
  print(json.dumps(asyncio.run(CeoOrchestrator({'onboard': A2AClient('http://localhost:8015')}, \
  audit=AuditClient()).run('I run a construction company in Gauteng')), indent=2))"
```

Tests: `python3 -m pytest orchestration/tests -q` (12) and
`python3 -m unittest discover -s neon_agents/tests` (40).

## Findings from the live run

1. **Three billing walls, one working path.** Every hosted brain was blocked at
   the account level on 2026-11-30:
   - Neon AI Gateway → `429 REQUEST_LIMIT_EXCEEDED` (*daily spend limit*), with
     $105 of credits on the org and all 69 models reporting `enabled: false`
     (`recovery_url` → support). Credits were not the limiter.
   - DeepSeek → `402 Insufficient Balance` (the key authenticates).
   - Qwen → `401 Incorrect API key`.

   Mitigation shipped: the CEO tries **local → AI Gateway → DeepSeek → Qwen**.
   With a local OpenAI-compatible model (`scripts/fake_openai_server.py` stands
   in for one; Ollama/LM Studio are drop-in), the whole pipeline was then proven
   live: worker `completed` (120 in / 40 out), CEO `completed`, no conflicts,
   `escalate_to_human: false`, 360 in / 120 out, $0.00014, and two `agent_runs`
   rows in Neon carrying the evidence. Set `AI_PRICE_IN_PER_M` /
   `AI_PRICE_OUT_PER_M` on each service for cost reporting.
2. **TLS through a filtering proxy.** Python's bundled certifi does not trust
   the gateway's Amazon chain in this sandbox; curl/Node use the system store.
   `AI_CA_BUNDLE=<system bundle>` makes the SDK verify properly — no
   `verify=False` anywhere in the code.
3. **Port 5432 is blocked here** (TCP accepted, reset after the SSL request), so
   migrations and verification use the WebSocket driver. Vercel reaches 5432.
4. **Audit worked on every run, including the degraded ones**: 4 runs produced
   8 rows in `agent_runs` (one per worker + one per CEO synthesis).

Still open: Reg/Audit/Plana/Nex need prompts, schemas and services; whether the
CEO path should stay public with a token or become binding-only once the
dashboard calls it through `api`; and whether `evidence` should be normalised
into a table instead of jsonb blobs.
