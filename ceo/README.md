# The CEO — an always-alive workforce for this PC

One process, one SQLite ledger, eighteen agents in six divisions - including a
security division that outranks the other four - **budget R0**, no
paid dependency, and it keeps working when the internet does not.

It is not a chatbot with a personality. It is a small operating system for the
five things you actually do all day:

| Seat | Institution / work | Division that serves it |
|---|---|---|
| 1 | **Neon Legacies Enterprise Builder (Pty) Ltd** — document roadmaps, compliance packs, admin | Enterprise Operations |
| 1b | **Liwelile Impumelelo Community Centre** — NPO 167-542 / PBO 930052254, five programmes | Enterprise Operations |
| 2 | **Programmer & software developer** — `github.com/mvmalusii-hub` + this machine | Product & Engineering |
| 3 | **Trader** — platforms under development, own positions | Markets & Trading |
| 4 | **Brand & design** — content, EPKs, marketing ("our most prized job") | Brand, Content & Growth |

The CEO loop decides what gets worked on, the divisions do it, every handoff is a
row in the database, and nothing that needs a human signature, a rand or a public
post happens without an approval row.

```bash
python3 -m ceo.cli doctor          # is this machine ready?
python3 -m ceo.cli org --verbose   # the whole workforce and its job descriptions
python3 -m ceo.cli run             # the always-alive loop (put it under a supervisor)
```

---

## 1. What I actually found on the machine

Studied before designing. Everything below is measured, not assumed.

| Thing | Finding | Consequence |
|---|---|---|
| OS / kernel | Debian 12, Linux 6.12 x86_64 | `systemd` user units are the right supervisor |
| CPU | AMD EPYC 7B12, 32 threads | plenty for CPU inference, still no GPU |
| RAM | 125 GB on this build box | tier detection is automatic; the same code picks `low` on an 8 GB laptop |
| GPU | none (`nvidia-smi` absent) | models run on CPU: choose 1.7B–8B, not 14B, on small hardware |
| Disk | 16 GB on `/workspace`, 373 GB on `/` | models must go where there is room; `~/.ollama` is not in the repo |
| Runtimes | Python 3.11, Node 24, npm 11, bun, uv, git, **gh** | stdlib-only Python is viable — and it is what I used |
| **Missing** | `ollama` (not installed), `ffmpeg`, `imagemagick`, `tesseract`, `pandoc`, `sqlite3` CLI | no video/OCR pipeline yet; the design agents will be text-first until those exist |
| Python packages | no `openai`, no `requests` | would have forced a dependency, so HTTP is `urllib` |
| Live site | `www.neonlegacies.co.za`, GitHub Pages + Cloudflare Worker + Apps Script | revenue-critical: engineering ranks it above every refactor |
| Agent layer | `neon_agents/` already exists (Onboard + Legis, validator, review queue, tests) | the new CEO **reuses its conventions** instead of inventing a second culture |
| Deploy rule | `_config.yml` exclude list actually controls what Pages publishes | `ceo` was added to it — server-side source must never be web-reachable |

### The business, read from the repo

* **Products and published prices:** file directory structure **R600–R800**;
  roadmap + policy pack **R950–R1,200**; compliance pack **R6,000**; single
  documents **R300–R1,500**. Fixed fees, no hourly billing.
* **Catalogue:** 26 industries, each with a published document count
  (Construction 84, Healthcare 92, Retail 76, Finance 88, ECD 82, Consulting 70,
  Creative 68, NPO 85). The admin agent must match those numbers, not guess.
* **Liwelile's five programmes:** elderly feeding & wellness; arts & culture;
  sports & youth development; skills development (China/Japan); pupils'
  afterschool feeding & homework.
* **The estate:** `neon-legacies-…-website` (live), `licc-website`,
  `qagela` (Next.js prediction market, CLOB + parimutuel, double-entry ledger,
  Prisma), `epk-studio` + `epk-dashboard`, `sphola-sp-epk`,
  `picky-picky-mabelane` (React/Node/LiveKit/Stripe), portfolio EPK.
* **The honest constraint:** you are the only human. Every agent's job is to
  arrive at a decision *and* the first step, so your time goes on signing,
  deciding and selling — not on remembering.

---

## 2. The workforce

Eighteen agents. Not thirty: every extra agent is another prompt to pay for on a
CPU, and another opinion to reconcile. Six divisions, each with a director who
owns a number, three shared services in the Office of the CEO, and four agents
with an absolute veto (spend, release, trading, security).

### Office of the CEO — decides, controls, remembers

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `chief_of_staff` | One ranked plan a day; arbitrates between divisions; escalates only what needs you | daily 06:15 | — |
| `chief_finance` | Guards R0; ranks revenue lines by rand-per-hour-of-compute; names the next unlock | weekly + on order | **veto** on spend |
| `records_clerk` | Turns every run into a searchable line; keeps the decision log | daily 20:30 | — |

### Enterprise Operations — the cash engine

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `ops_director` | One revenue move for Neon Legacies, one compliance/funding move for Liwelile per week | weekly Mon | — |
| `admin_manager` | Order → document list → drafts → file structure → delivery pack → invoice line | on order + daily 08:00 | — |
| `compliance_lead` | NPO/PBO calendar, sponsorship pack, funder one-pagers, POPIA | weekly Wed | — |
| `leads_warden` | Classifies and routes every enquiry, chases at 24h/72h, records why a lead died | daily 07:00 | — |

### Product & Engineering — ship without breaking the till

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `eng_director` | One shippable change a day across six repos, ranked by revenue proximity | daily 07:30 | — |
| `developer` | Implements one scoped work order on a `cline/` branch, with a test | on work order | — |
| `qa_warden` | Runs the suites, checks the Pages exclude list and headers, refuses red releases | on handoff + daily 17:30 | **veto** on release |

### Security & Resilience — the sixth division, above the other four

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `ciso` | Threat model, severity and blast radius, signoff on anything touching auth/DNS/secrets, incident playbook | weekly Mon 06:45 + on critical | **veto** on risky deploys |
| `secops_analyst` | Triages the daily scan into a short ordered list; closes a finding only on re-scan evidence | daily 06:30 | — |
| `hardening_engineer` | Fixes one exposure per work order, with a regression test and before/after evidence | on work order | — |

A breach outranks revenue, so this division sits above the four business seats and
its work carries priority 9. The **scan itself is not an LLM**: it is
`ceo/security.py`, deterministic and testable, and the agents interpret it. An
agent that says "probably fine" cannot overrule a scanner that found a key.

### Markets & Trading — advisory, paper, sized

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `market_research` | ≤3 falsifiable theses a week with entry, target, invalidation; journals outcomes | weekly Tue | — |
| `risk_officer` | Sizes at 1% risk / 3% daily loss cap; paper-only until funded | on thesis + weekly Fri | **veto** on any trade |

### Brand, Content & Growth — keeps the lights on

| Agent | Does | Cadence | Power |
|---|---|---|---|
| `brand_director` | Content calendar, positioning for both institutions, offer ladder | weekly Mon | — |
| `content_studio` | Produces the asset (copy, one-pager, EPK section, design spec) on-brand | on brief + daily 10:00 | — |
| `distribution` | Prepares per-channel posts, tracks leads per channel, retires dead channels | daily 16:00 | — |

Job descriptions are data, not prose buried in a prompt: `ceo/agents.json` holds
mission, responsibilities, inputs, outputs, handoffs, KPIs, escalation rules,
approval requirements and guardrails per agent. `ceo/org.json` holds divisions,
the operator seats and the budget rules.


---

## 3. How the spiral actually turns

Nobody is told "be productive". Work enters at one of five doors, and each door
has a fixed path. Every arrow below is a row in `handoffs`, written by the agent
that finished and turned into a queued task for the agent that is next.

```
                       ┌──────────────────────────┐
   clock / event ─────►│  chief_of_staff (06:15)  │
                       │  3 ranked moves, 1 step  │
                       └───┬────────┬────────┬────┘
              ┌────────────┘        │        └─────────────┐
              ▼                     ▼                      ▼
      ops_director           eng_director            brand_director
              │                     │                      │
   ┌──────────┼──────────┐          ▼                      ▼
   ▼          ▼          ▼     developer ──► qa_warden  content_studio
leads_     admin_   compliance_      ▲            │           │
warden     manager     lead          └────────────┘           ▼
   │          │          │           (red = stop)       distribution
   │          ▼          ▼                                    │
   │      qa_warden   content_studio                          ▼
   │          │                                                │
   └──────────┴──────────► chief_finance ◄──────────── leads_warden
                                 │
                                 ▼
                            records_clerk  (digest + decision log)
```

### A real day, in order

1. **06:15** — `chief_of_staff` reads the last 24h and the open approvals, and
   publishes three ranked moves. Each move becomes a task for a director.
2. **07:00** — `leads_warden` classifies every enquiry from the site forms,
   WhatsApp, referral links and DMs. A hot Construction lead goes to
   `admin_manager` with the package and the published price attached.
3. **07:30** — `eng_director` picks the one change that pays: a broken order form
   beats a refactor. `developer` implements it on a `cline/` branch and hands to
   `qa_warden`, who runs the suites and can say no.
4. **08:00** — `admin_manager` turns the order into its document list
   (Construction → 84), drafts what can be drafted, marks what needs a signature,
   builds the R600–R800 file structure, and hands the invoice line to
   `chief_finance`.
5. **10:00** — `content_studio` turns the week's win into an asset **only after**
   `compliance_lead` or `ops_director` has confirmed the fact. Unverified facts
   stay marked as drafts.
6. **16:00** — `distribution` prepares the per-channel versions and the publish
   checklist. Publishing waits for your approval; the file is ready either way.
7. **17:30** — `qa_warden`'s daily sweep: test suites, the Pages exclude list, the
   security headers. A red suite blocks the release, not the report.
8. **20:30** — `records_clerk` compresses the day into the digest and the
   decision log, so tomorrow's 06:15 starts informed instead of from zero.

### The four properties that make it a spiral, not a queue

* **Every output is an artifact, not a chat message.** Markdown files land in
  `ceo/var/outbox/<date>/`, with the task id, the agent, the model and the token
  count in the front matter. A claim without a file is a failed task.
* **Handoffs are parsed from a strict line** (`HANDOFF: agent :: artifact`). An
  invented colleague is ignored and logged, so the org chart cannot be corrupted.
* **Depth brake.** A handoff chain stops at depth 3, and a task id can only ever
  hand to a given agent once. Two agents cannot politely pass the same job back
  and forth all night.
* **The ledger outlives the process.** Kill it with `-9` and the lease expires;
  the task comes back on the next tick, with its attempt count and history.


---

## 4. Guardrails: what the machine may never do on its own

| Never | Enforced where |
|---|---|
| Send anything to a client, funder or lead | `approval_kinds: send` → status `awaiting_approval` |
| Publish anything publicly | `publish` |
| Spend a rand, add a subscription | `spend` + `chief_finance` veto |
| Place, size or move a trade | `trade` + `risk_officer` veto; advisory only, ever |
| Deploy, change DNS/payments/auth | `deploy` + `eng_director` approval list |
| Claim a document is "approved" by CIPC/SARS/HPCSA/FSCA/CIDB/DSD | hard rule in every prompt |
| Leave beneficiary names, addresses or ID numbers | `compliance_lead` guardrail |
| Force-push or commit to `main` | `eng_director` + `qa_warden` guardrails |
| Invent a client, an order or a rand | `chief_of_staff` guardrail; finance reconciles against the order log |

Decide an approval with:

```bash
python3 -m ceo.cli approvals
python3 -m ceo.cli approve a_1a2b3c4d5e6f --yes --note "post it, the client agreed"
python3 -m ceo.cli approve a_1a2b3c4d5e6f --no
```

---

## 5. Models on R0 — what to actually pull

Your Ollama install is the right call. It is the difference between "the CEO is
down" and "the CEO is slower". What to run depends only on RAM:

| Tier | RAM | Reasoning / drafting | Triage / digests | Code | Vision |
|---|---|---|---|---|---|
| `low` | < 10 GB | `qwen3:4b` | `qwen3:1.7b` | `qwen2.5-coder:1.5b` | `gemma3:4b` |
| `mid` | 10–25 GB | `qwen3:8b` | `qwen3:1.7b` | `qwen2.5-coder:7b` | `gemma3:4b` |
| `high` | 26 GB+ | `qwen3:14b` | `qwen3:4b` | `qwen2.5-coder:14b` | `gemma3:12b` |

Plus `nomic-embed-text` (about 300 MB) for memory and search.

```bash
./ceo/scripts/pull-models.sh --minimal   # ONE model, ~1.4 GB - the CEO works today
./ceo/scripts/pull-models.sh             # the whole tier (low = 8.5 GB, mid = 14.9 GB)
./ceo/scripts/pull-models.sh --status    # installed / partial blobs / disk free
./ceo/scripts/pull-models.sh --speed-test  # slow line, or stuck?
python3 -m ceo.cli models                # the table + exact pull commands
```

**If a download looks stuck**, in this order:

1. `./ceo/scripts/pull-models.sh --status` - a `partials` line means bytes *are* on
disk. Ollama resumes them: re-run the same pull, do not delete anything.
2. `--speed-test` - it fetches 4 MB and reports MB/s with an ETA. 400 KB/s is not
stuck, it is 6 hours for 8.5 GB; `--minimal` is 50 minutes.
3. `--minimal` - one model (`qwen3:1.7b`, 1.36 GB). Every agent falls back to the
`fast` model, so the CEO runs fully with it. Pull the rest overnight.
4. `ceo doctor` - it now reports partial blobs and the exact size downloaded.
5. Still nothing moving? `curl -v https://registry.ollama.ai/v2/` - proxy, VPN or
DNS. Ollama cannot resume across a firewall that drops the connection, but it does
resume across a normal interruption.

On a metered or shared line, pulling all five models at once is what makes it feel
hung: `low` is 8.47 GB (measured from the registry), `mid` is 14.89 GB, `high` is
29.14 GB. The script prints the total and refuses to look surprised by it.

**Why these:** the Qwen3 family is the safest general-purpose local choice for
tool-calling-shaped work and scales from 0.6B to 235B, so the same family keeps
working when your hardware changes; `qwen2.5-coder` is the strongest small model
for actual code; `gemma3:4b` reads a screenshot (design proofs, invoice photos)
without a GPU. Smaller models are genuinely worse at multi-step judgement - the
design compensates by giving each agent **one job and a strict output format**
instead of hoping a 4B model can plan a company.

**Honest expectations on CPU-only:**

* 3–8 tokens/second for a 3–4B model, 1.5–4 tok/s for 7–8B.
* A 400-word answer takes **1–3 minutes**. That is fine: the loop is
  asynchronous and the queue is the buffer. Do not sit and watch it.
* Keep the context small. Every prompt carries the agent's JD, a 25-line ledger
  digest and the open approvals - nothing else.
* Ollama settings that stop it thrashing a small machine:

```bash
export OLLAMA_MAX_LOADED_MODELS=1   # one model in RAM, not four
export OLLAMA_NUM_PARALLEL=1        # CPU inference does not parallelise well
export OLLAMA_KEEP_ALIVE=30m        # keep the working model warm
```

**Cloud overflow, still R0.** If you ever add a free key (`DEEPSEEK_API_KEY`,
`QWEN_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`), it is used only *after*
both local models fail, and only until `cloud.daily_token_cap`
(default 120 000 tokens/day) is reached. Tokens are written to the spend ledger
**before** the next attempt, so a crash cannot hide a paid call. With no key, the
machine never leaves your PC.

**When there is no model at all** (Ollama down, laptop asleep, model pulled):
the task does not fail silently and it does not hallucinate. It runs the
`OfflineBackend`, which stores a clearly labelled `[OFFLINE STUB …]` artifact
containing the exact prompt that would have been sent — proof the loop is alive,
and the thing to re-run later with `ceo tick`.


---

## 6. Always alive — the part that makes it a CEO and not a script

Three layers, because "always on" is a promise about failures, not intent:

| Layer | What it does | Where |
|---|---|---|
| **Process** | One lock file means one CEO per machine; a stale lock is taken over | `ceo/var/ceo.lock` |
| **Supervisor** | systemd `Restart=always` / launchd `KeepAlive` / Windows restart loop | `ceo/service/` |
| **Clock** | A 10-minute catch-up tick, so clock jobs are served even if the daemon is down | `neon-ceo-tick.timer`, `NeonCEOTick` |

```bash
./ceo/service/install.sh              # Linux or macOS, installs + starts
./ceo/service/install.sh --dry-run    # show the exact changes first
sudo loginctl enable-linger $USER     # Linux: keep running after logout
```

Windows, from PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File ceo\service\install-windows.ps1
```

What survives what:

| Bad thing | What happens |
|---|---|
| `kill -9`, crash, OOM | systemd/launchd/loop restarts in 5–10 s; the leased task is requeued |
| Power cut / flat battery | On boot the tick fires; each daily job coalesces to **one** run, not a backlog |
| Internet gone | Local models only. Nothing blocks, nothing retries forever |
| Ollama down | Falls back to a smaller model, then the offline stub, and says so in the brief |
| Laptop sleep | The missed occurrence runs on wake (that is why catch-up exists) |
| Two copies started | The second exits immediately: one lock, one CEO |
| Disk full | `ceo doctor` says so; models are the risk, not the ledger (< 5 MB) |

Health, at a glance:

```bash
python3 -m ceo.cli status --strict    # exit 1 if the daemon is not alive
python3 -m ceo.cli doctor             # every precondition, with the fix
journalctl --user -u neon-ceo -f      # logs (Linux)
```

---

## 7. Security: what is checked, and what happens when it is found

`./ceo/bin/ceo security` (or `python3 -m ceo.cli security`) runs the same checks
the daemon runs daily. Deterministic, no model, no network unless you ask.

| Check | Catches | Severity |
|---|---|---|
| `secrets` | live-looking keys, tokens, private key blocks in any tracked file | critical |
| `gitignore` | a `.env`, `*.db` or `ceo/var/` that could be committed | high / medium |
| `exposure` | server-side paths missing from the Pages `exclude` list — the way a login backend leaks | high |
| `permissions` | the ledger, briefs or artifacts readable by other users; world-writable files | medium / high |
| `headers` | CSP, `frame-ancestors`, HSTS or `nosniff` removed; `'unsafe-eval'` added back | high |
| `listeners` | anything (especially Ollama) bound to `0.0.0.0` on shared wifi | medium / high |
| `backups` | no backup, or one older than 7 days | high |
| `online` (`--online`) | the **live site** answering `200` for `/apps-script`, `/ceo`, `/.git/config`, `/.env` | critical |

Response ladder, from `org.json` → `security_doctrine`:

| Severity | Response |
|---|---|
| critical | stop other work, fix within 24h, **approval row opened automatically**, operator told today |
| high | fix within 7 days, scheduled like revenue work, one remediation task queued per scan |
| medium | monthly sweep |
| low | list it, do not spend a day on it |

What the daemon does by itself, every day: writes one **archive** (ledger +
artifacts + manifest + restore notes), runs the scan, writes
`ceo/var/security/<date>.{md,json}`, and — if anything is critical or high —
queues exactly one `hardening_engineer` task at priority 9 and, for critical, an
approval. Weekly it **restores** the newest archive into a temp folder and runs
SQLite's `PRAGMA integrity_check`; a failed restore is a priority-9 task plus an
approval, because that is the day you find out you have nothing.

### Backups: the part that decides whether the business survives

Three separate problems, three separate answers:

| Problem | Answer |
|---|---|
| The ledger holds the client list, prices and approvals | Daily archive via SQLite's `backup()` API — consistent even while the daemon runs |
| The *work* is in `ceo/var/outbox`, which is gitignored — an intact index to nothing is worthless | The archive contains the database **and** the artifacts, briefs and security reports, plus `MANIFEST.json` and `RESTORE.txt` with the exact restore steps |
| A backup nobody has restored is a hypothesis | Weekly automatic restore test: extract, re-hash against the manifest, `integrity_check`, count rows |
| Same disk is not a backup | `ceo backup to <folder>` copies it off the machine and **remembers the path**, so the daily job keeps it current |

```bash
ceo backup status     # archive age, size, and whether the off-machine copy is fresh
ceo backup now        # create + immediately restore-test it
ceo backup verify     # prove the newest archive opens (run it on the USB stick too)
ceo backup to E:\ceo-backups     # or a Google Drive / OneDrive folder
```

The severity ladder is deliberate, so the finding stays believable:

| Situation | Severity |
|---|---|
| no ledger yet (fresh checkout) | **low** — nothing to lose; the first tick fixes it |
| ledger exists, no archive | **high** |
| archive older than 7 days | **high** |
| no off-machine copy configured | **medium** — structural, and one command to fix |
| mirror configured but empty or stale | **high** |

**The honest gap that remains:** nothing here can invent an off-machine location.
Until `backup_mirror` points at a USB stick, a synced folder or another machine,
a dead disk takes the original *and* the copy. `ceo backup to` is a 10-second fix;
`RESTORE.txt` inside every archive is the insurance that you can do it under
pressure, not just in theory.

**Hardening done at the source, not just reported:** the ledger, artifacts,
briefs and backups are written `0600` in `0700` folders, because they hold client
names and prices; the scan would otherwise flag the machine's own output every day.

**Data never leaves by accident.** If you ever add a cloud key, every prompt is
redacted first — SA ID numbers, phone numbers, emails, account-number runs and
anything credential-shaped become `[ID-REDACTED]`, `[EMAIL-REDACTED]`,
`[KEY-REDACTED]`, and the count is logged in `runs`. Set
`security.redact_cloud_prompts: false` only if you have thought about it.

An incident, in order: **contain** (stop the daemon: `ceo approve` nothing, take
the site behind Cloudflare "Under Attack" if it is live), **rotate** every key
touching the exposure, **restore** with `ceo backup verify` then unzip per `RESTORE.txt`, **notify** (POPIA if
personal data was involved), **explain** in `decisions`. `ciso` writes the
report; you make the calls.

**What this is not:** not an antivirus, not a firewall, not a WAF replacement and
not a penetration test. It covers the failure modes this business actually has —
leaked keys, published backends, weak headers, exposed model servers, no backups —
and it says which checks ran so a green report is never mistaken for safety.

---

## 8. Industry packs: the product that ships the day it lands

Three packs are complete and can be handed to a client today — **Construction 84**,
**Healthcare 92**, **Retail 76** documents. Each pack is four files
(`packs/<industry>/build/`): the cover and scope, the numbered roadmap, the folder
tree and naming convention, and a CSV index.

The number is not typed twice. `ceo/packs.py` reads the same
`neon_agents/agents/neon_industries.json` the website is generated from, adds the
industry list, and **refuses to build** if the result is not exactly the published
size, contains a duplicate, uses an unknown kind or status, makes a claim we cannot
support ("guaranteed", "100% compliant"), or leaves one of that sector's licences
unrepresented. A client can never receive an 83-document pack while the site sells
84.

```bash
ceo packs list --all                    # 3 ready, 23 not started (honest)
ceo packs validate --all                # exit 1 if any delivered pack is broken
ceo packs build --industry construction --force
ceo packs validate --all && git status  # what CI runs
```

Each row carries a **status** that is the honesty mechanism, and the cover states
the count in plain language — "13 of 84 items need a professional or a body":

| status | meaning |
|---|---|
| `draft` | Neon Legacies drafts it |
| `form` | blank template the client completes |
| `register` | log the client keeps running |
| `sign` | needs the client's signature or stamp |
| `pro` | needs a registered professional |
| `evidence` | client supplies the certificate/licence |

**IP warning:** this repository is public, so the full document lists are
readable. `packs` is in the Pages exclude list and `ceo security` fails if that
ever changes — but if the lists are the product, move `packs/` to a private repo.
The generator does not care where it lives.

`packs/README.md` has the 10-minute delivery script, the price ladder, and the
exact sentence to say when a client asks whether the pack makes them compliant.

---

## 9. Command sheet

The wrapper means you never type `python -m`:

```bash
./ceo/bin/ceo doctor                   # Linux/macOS (or: export PATH="$PWD/ceo/bin:$PATH")
.\ceo.cmd doctor                       # Windows PowerShell / cmd
```

```bash
ceo run                                # the always-alive loop
ceo tick                               # one pass (cron, Task Scheduler, CI)
ceo status                             # heartbeat, queue, approvals, spend, security
ceo brief                              # today's brief, built from the ledger
ceo org --verbose                      # the workforce + job descriptions + handoffs
ceo add admin_manager "Fulfil order #1 - Construction roadmap" \
    --payload industry=Construction --priority 9
ceo tell developer "scope a fix for the order-form bug"
ceo packs list --all                   # 3 ready, 23 not started
ceo packs validate --all               # refuses a wrong-size or duplicate pack
ceo packs build --industry construction --force   # writes packs/construction/build/
ceo backup status                      # is there a copy, is it fresh, is it off-machine
ceo backup now                         # create + restore-test in one go
ceo backup to E:\ceo-backups           # copy off the machine and remember the path
ceo security                           # scan now, human-readable
ceo security --online --fail-on critical   # probe the live site for exposed source
ceo approvals                          # what is waiting on you
ceo approve <id> --yes                 # decide one
ceo doctor                             # readiness, with fixes
ceo models                             # free models for this RAM
python3 -m unittest discover -s ceo/tests -t .   # 133 tests, no network, no key
python3 ceo/scripts/verify-offline.py           # proves it: every connect() raises
```

Every `ceo ...` line also works as `python3 -m ceo.cli ...`; the wrapper just
saves typing and makes the Windows path behave.

Add work by hand (this is how you drive it from your side):

```python
from ceo.state import Ledger
ledger = Ledger("ceo/var/ceo.db")
ledger.enqueue(agent="admin_manager", division="enterprise",
               title="Fulfil order #12 - Construction roadmap",
               payload={"order": 12, "industry": "Construction"}, priority=9)
```

Or let a real event do it: point the Apps Script intake at a webhook that runs
`tick`, and `leads_warden` picks the lead up on the next pass.


---

## 10. The R0 plan — first four weeks

The machine cannot conjure a client. It can make sure nothing is dropped, and
that the cheapest thing that earns a rand is always in front of you.

**Week 1 — prove the loop, no model spend.**
`doctor` green, models pulled for your RAM, the daemon under a supervisor.
Let it run 48 h untouched. Read two briefs. Judge the *plan quality*, not the
prose. When a plan is wrong, fix the job description, not the model.

**Week 2 — turn one existing thing into cash.**
`admin_manager` prepares the file-directory product (R600–R800) for the three
industries you get asked about most; `content_studio` writes the one-pagers;
`distribution` gives you the posts; `leads_warden` makes sure every enquiry from
the last 90 days got an answer. One paid order of R600 is the whole budget.

**Week 3 — Liwelile becomes fundable, not just loved.**
`compliance_lead` builds the live sponsorship pack over the five programmes and a
funder one-pager per target. Nothing is submitted without your approval.

**Week 4 — decide what the first rand buys.**

| Unlock | Paid for by | Why it is worth it |
|---|---|---|
| Cloud token top-up (DeepSeek/Qwen) | one R600–R800 order | the machine stops waiting on a 4B CPU model for the hard thinking |
| A branding asset you cannot make locally | one R950–R1,200 pack | closes the "small business looks established" gap |
| Media tooling, fonts, stock | one R6,000 compliance pack | unlocks real video/design output, which is your most prized job |
| A funded trading account | **never** from business cash | trading stays paper until the business pays for itself |

`chief_finance` writes this table into the weekly brief with your real numbers,
and rejects any spend that an order has not already covered.

---

## 11. What this is not

* **Not a lawyer, accountant or tax practitioner.** The site says so; every
  document agent says so. It drafts, it does not certify.
* **Not an autonomous trader.** It researches, journals and sizes. It cannot place
  an order, and there is no broker code in here at all.
* **Not an auto-poster.** It prepares and schedules; you press the button.
* **Not a replacement for your judgement on money.** The vetoes exist because a
  4B model with a plausible sentence is more dangerous than a blank page.
* **Not free of your attention.** Ten minutes a day on the brief and the
  approvals is the whole operating cost.

---

## 12. Files and tests

```
ceo/
├── org.json               6 divisions, operator seats, budget + security doctrine
├── agents.json            18 job descriptions (the real deliverable)
├── config.json            cadence, models per tier, caps, quiet hours
├── daemon.py              the always-alive loop, dispatch, briefs, lock
├── state.py               SQLite ledger: tasks, runs, handoffs, approvals, spend
├── scheduler.py           daily@HH:MM · weekly@dow HH:MM · event: (pure functions)
├── router.py              RAM tier → model; local → local-small → cloud → offline
├── backends.py            Ollama + OpenAI-compatible + honest offline stub
├── prompts.py             JD → prompt; strict HANDOFF parsing
├── backup.py              archive (ledger + artifacts + manifest + restore notes),
│                          rotation, weekly restore test, off-machine mirror
├── security.py            deterministic scan: secrets, exposure, permissions,
│                          headers, listeners, backups, online probe + redaction
├── packs.py               industry packs: validate against the published count,
│                          render cover + roadmap + folder tree + CSV index
├── cli.py                 run · tick · status · brief · org · ask · approvals · doctor · models
├── bin/ceo + ../../ceo.cmd wrappers so you type `ceo doctor`, not `python -m ...`
├── scripts/pull-models.sh free models that fit this machine
├── service/               systemd units + timer, launchd plist, Windows tasks, install.sh
├── workflows/ceo-tests.yml CI copy - installed by install-workflows.sh
└── tests/                 133 tests: cadence, leases, handoffs, gates, quiet hours
```

CI needs one command, because GitHub only runs workflows from
`.github/workflows/` and the automation token that built this layer is not
allowed to write that path (the same limitation `neon_agents/` documented):

```bash
./ceo/install-workflows.sh            # copy + show the git steps
./ceo/install-workflows.sh --commit   # copy and commit, then: git push
```

It needs no secrets: the job compiles the package, runs all 133 tests, checks the
org chart is internally consistent, and proves a tick works with no model at all.

```bash
python3 -m unittest discover -s ceo/tests -t . -v
```

The tests use a stub router and a temporary ledger: no model, no network, no API
key, so CI can prove the wiring on every push. That claim is machine-checked, not
asserted: `ceo/scripts/verify-offline.py` patches `socket.connect`,
`connect_ex` and `create_connection` to raise, then runs all 133 tests — 133 pass
with nothing plugged in. Which means CI without secrets cannot leak a client name
or spend a token, and the suite still runs on a PC with no internet. The one thing they cannot prove is
whether a 4B model gives good advice — that is what your first two briefs are for.

