# Orchestration layer — target design vs. what exists

Status: **design only**. Nothing in this document is deployed, and no Vercel
service binding exists yet. It records the supervisor architecture, where the
repository diverges from it, and the smallest verifiable slice to build first.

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
