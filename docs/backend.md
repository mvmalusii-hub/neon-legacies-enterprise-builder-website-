# Members backend — Vercel + Postgres (Neon)

This adds the four things a static GitHub Pages site cannot do:

| Need | What ships here |
|---|---|
| Password sign-in with a real user store | `users`, `sessions`, `email_tokens` tables; scrypt hashes; HttpOnly session cookies |
| Dashboards that query data | `orders` table + `/api/orders`; `dashboard.html` renders what the API returns |
| Uploads | `uploads` table (bytes in Postgres) + `/api/uploads`; 4 MB/file, 50 files, 100 MB per account |
| Scheduled jobs | `/api/cron/daily` + Vercel Cron: purge sessions, tokens, expired files, throttle rows, stale orders |

Everything is plain Node (no framework): one catch-all function in
`api/[...path].js` routes to `api/_lib/`. Tests run the real handlers against
PGlite (Postgres compiled to WebAssembly), so there is no mock database.

```
api/[...path].js          Vercel function (all /api/* routes)
api/_lib/app.js           router: method + path -> handler
api/_lib/auth.js          scrypt hashing, sessions, throttling
api/_lib/db.js            pg Pool (Neon pooled connection string)
api/_lib/handlers/        auth.js, orders.js, uploads.js, jobs.js
db/schema.sql             idempotent schema
db/migrate.mjs            npm run db:migrate
scripts/dev-server.mjs    npm run dev (site + API + PGlite)
scripts/build-static.mjs  builds public/ for Vercel
tests/api.test.mjs        npm test
dashboard.html            member dashboard (vanilla JS)
```

---

## 1. Create the database (Neon, free tier)

1. <https://console.neon.tech> → **New project** (region closest to your users,
   e.g. `eu-central-1`).
2. **Connection string** → copy the **pooled** one. It looks like:
   ```
   postgresql://neondb_owner:PASSWORD@ep-cool-name-123456-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require
   ```
   The `-pooler` host matters on serverless: it multiplexes connections so a
   burst of function invocations does not exhaust Postgres.
3. Apply the schema from this repository:
   ```bash
   export DATABASE_URL='postgresql://…-pooler…/neondb?sslmode=require'
   npm install
   npm run db:migrate
   ```
   It prints the table count. Re-running is safe (`CREATE … IF NOT EXISTS`).

Any managed Postgres works the same way; nothing here is Neon-specific except
the pooled connection string.

---

## 2. Environment variables (Vercel → Settings → Environment Variables)

| Name | Required | Purpose |
|---|---|---|
| `DATABASE_URL` | yes | Neon **pooled** connection string |
| `DATABASE_URL_DIRECT` | no | Direct (non-pooled) string; used only by `npm run db:migrate` |
| `APP_URL` | yes | `https://www.neonlegacies.co.za` – used in email links and the Origin check |
| `CRON_SECRET` | yes | Random string (`openssl rand -hex 32`); Vercel Cron sends it as a Bearer token |
| `RESEND_API_KEY` | yes in production | Resend API key for verification / reset email |
| `MAIL_FROM` | no | Defaults to `Neon Legacies <no-reply@neonlegacies.co.za>`; the domain must be verified in Resend |
| `ADMIN_EMAILS` | no | Comma-separated addresses that get `role = 'admin'` at signup (they see every order) |
| `AUTH_REQUIRE_VERIFIED_EMAIL` | no | Default `true`. `false` signs members in without email confirmation (dev only) |
| `AUTH_SESSION_DAYS` | no | Default `30` |
| `AUTH_LOCKOUT_MINUTES` | no | Default `15` |
| `AUTH_MAX_FAILURES_PER_EMAIL` | no | Default `8` failed logins per email per window |
| `AUTH_MAX_FAILURES_PER_IP` | no | Default `30` |
| `AUTH_EXPOSE_LINKS` | no | `true` returns the verify/reset link in the JSON instead of emailing it — **never in production** |
| `MAIL_TRANSPORT` | no | `console` logs instead of sending (dev/test) |
| `AUDIT_TOKEN` | for the CEO | Bearer token for `POST /api/internal/agent-runs`; unset disables the endpoint |
| `CEO_TOKEN` | for the CEO | Bearer token for `POST /agents/run`; unset disables the CEO service |
| `CEO_MODEL` | no | Gateway model for planning/synthesis (default `gpt-5-mini`) |
| `CUSTOM_BASE_URL` | no | Any OpenAI-compatible endpoint (Ollama `http://127.0.0.1:11434/v1`, LM Studio, vLLM) — tried **first**, free |
| `CUSTOM_MODEL` | no | Model id for `CUSTOM_BASE_URL` (default `local-model`) |
| `CUSTOM_API_KEY` | no | Only if the local server checks one |
| `AI_PRICE_IN_PER_M` / `AI_PRICE_OUT_PER_M` | no | USD per 1M tokens, used to fill `cost_estimate` in `agent_runs` |
| `AI_CA_BUNDLE` | no | Extra CA bundle for the AI Gateway SDK (corporate/filtering proxies) |
| `API_URL`, `ONBOARD_URL` | injected | Service bindings — do not set these by hand |

Signup deliberately refuses with HTTP 503 `mailer_not_configured` when email
confirmation is required but no mailer is set, rather than creating accounts
nobody can activate.

---

## 3. Deploy to Vercel

`vercel.json` uses **Vercel services**: one project, two independently built
services, one domain.

| Service | Root | What it is | Public path |
|---|---|---|---|
| `web` | `.` | static site: `node scripts/build-static.mjs` → `public/` | `/` (catch-all) |
| `api` | `.` | `api/[...path].js` on `nodejs24.x` — auth, orders, uploads, cron | `/api/*` |

```json
"rewrites": [
  { "source": "/api/(.*)", "destination": { "service": "api" } },
  { "source": "/(.*)",   "destination": { "service": "web" } }
]
```

Both services are public (the browser calls `/api/*`), so **no service bindings
are needed**: neither service calls the other server-side. `web` cannot — it is
static — and `api` only talks to Neon (`DATABASE_URL`), Resend and Google, all
external. If a future service needs another one internally, declare a binding on
the *caller*:

```json
"bindings": [{ "type": "service", "service": "internal-name", "format": "url", "env": "INTERNAL_URL" }]
```

1. <https://vercel.com/new> → import the GitHub repository
   (`mvmalusii-hub/neon-legacies-enterprise-builder-website-`).
2. Leave the framework preset on **Other** — `vercel.json` sets the build
   (`npm ci --omit=dev` → `node scripts/build-static.mjs` → `public/`) and the
   runtime per service. (The repo has a `Gemfile` for GitHub Pages; detection
   must not switch the project to Jekyll.)
3. Add the environment variables above, then **Deploy**.
4. Check it:
   ```bash
   curl -s https://<project>.vercel.app/api/health      # {"ok":true,…}
   curl -sI https://<project>.vercel.app/dashboard.html  # 200
   npx vercel dev                                        # all services locally
   ```

`scripts/build-static.mjs` copies only site files into `public/`; `api/`,
`db/`, `scripts/`, `tests/`, `docs/`, `ceo/`, `neon_agents/` and every dotfile
stay out of the published output. `npm run build:verify` proves it.

### Cron

`vercel.json` schedules `/api/cron/daily` at 03:00 UTC. Vercel adds
`Authorization: Bearer $CRON_SECRET` automatically. Run it by hand:

```bash
curl -s -H "Authorization: Bearer $CRON_SECRET" https://<project>.vercel.app/api/cron/daily
```

---

### One command, if you would rather not click through dashboards

```bash
DATABASE_URL='postgresql://…-pooler…' \
VERCEL_TOKEN='…' \
CLOUDFLARE_API_TOKEN='…' ZONE_ID='…' ACCOUNT_ID='…' \
GH_PAGES_TOKEN='…' CRON_SECRET="$(openssl rand -hex 32)" \
RESEND_API_KEY='re_…' APP_URL='https://www.neonlegacies.co.za' \
  npm run go-live -- --apply
```

`scripts/go-live.mjs` applies the schema, links the Vercel project, sets the
environment variables, deploys to production, turns on Pages "Enforce HTTPS",
turns on Cloudflare "Always Use HTTPS", deploys the security-headers Worker and
— only with `--switch-dns` — repoints `www` at Vercel. Without `--apply` it is a
dry run: it prints every call it would make and then lists the credentials that
are still missing. Each step is skipped, never guessed, when its credential is
absent.

Token scopes: `VERCEL_TOKEN` from <https://vercel.com/account/tokens>;
`CLOUDFLARE_API_TOKEN` with *Workers Scripts:Edit*, *Zone:Edit* and
*Zone Settings:Edit*; `GH_PAGES_TOKEN` is a classic PAT with `repo`
(the app token CI uses deliberately has no `workflows`/Pages write).

### No Cloudflare API token? Two supported paths

Some hardened networks block creating Cloudflare API tokens. Nothing here needs
one — both fixes below are dashboard edits:

**1. Keep Cloudflare in front (2 clicks).** SSL/TLS ▸ Edge Certificates ▸
**Always Use HTTPS = On**. Then paste `cloudflare/security-headers.worker.js`
into Workers & Pages and add the route `www.neonlegacies.co.za/*` if you also
want the CSP/HSTS without moving hosts. `npm run verify:live` confirms it.

**2. Bypass the Cloudflare edge (recommended once Vercel is live).** After the
Vercel deployment exists, set the `www` CNAME to `cname.vercel-dns.com` with
**Proxy status = DNS only (grey cloud)**. Vercel then terminates TLS, answers
`http://` with a 308, and sends HSTS/CSP from `vercel.json` — no Cloudflare
setting or token involved. The trade-off is that Cloudflare's WAF/caching no
longer sits in front; re-enable the orange cloud later if you want them back,
together with option 1.

### Checking the result

```bash
npm run verify:live        # read-only: https, redirect, headers, API, leaks
```

It prints a PASS/FAIL line per requirement and exits non-zero while anything is
still missing, so it works as a gate after each dashboard step.

---

## 4. Moving the domain from GitHub Pages to Vercel

GitHub Pages stays live until you switch, so do it in this order:

1. Keep Cloudflare as the DNS host (it already fronts the site). In
   **DNS → Records**, change the `www` CNAME from
   `mvmalusii-hub.github.io` to `cname.vercel-dns.com`; leave it **proxied**.
2. Vercel → **Settings → Domains** → add `www.neonlegacies.co.za` (and
   `neonlegacies.co.za` if you want the apex, which should 308 to `www`).
3. Wait for the certificate, then check:
   ```bash
   curl -sI https://www.neonlegacies.co.za/api/health   # 200, not HTML
   curl -sI http://www.neonlegacies.co.za/              # 301/308 to https
   ```
4. Only then remove the `CNAME` file / disable Pages in GitHub if you want to.

The Cloudflare Worker (`cloudflare/security-headers.worker.js`) duplicates the
headers that `vercel.json` now sets. Keeping it is harmless. If you retire it,
keep **"Always Use HTTPS"** on — that is what covers the GitHub Pages
`https_enforced: false` gap today.

---

## 5. API reference

All routes are JSON. Errors are
`{ "ok": false, "error": "code", "message": "…" }`.

| Method | Path | Auth | Notes |
|---|---|---|---|
| GET | `/api/health` | none | `{ok,service,time}`; also proves the DB answers |
| POST | `/api/auth/signup` | none | `{email,password,fullName?}` → 201; emails a verification link |
| POST | `/api/auth/login` | none | `{email,password}` → sets `nl_session`; 429 when throttled |
| POST | `/api/auth/logout` | cookie | revokes the session, clears the cookie |
| GET | `/api/auth/me` | cookie | user + `{orders,openOrders,uploads,uploadBytes}` |
| GET | `/api/auth/verify?token=` | none | confirms the address, signs in, 303 to `/dashboard.html?verified=1` |
| POST | `/api/auth/forgot` | none | always 202; emails a reset link if the account exists |
| POST | `/api/auth/reset` | none | `{token,password}`; revokes every session |
| POST | `/api/account/password` | cookie | `{currentPassword,newPassword}`; signs out other devices |
| GET | `/api/orders` | cookie | own orders; admins get `scope:"all"` + `email`; `?status=&limit=&offset=` |
| POST | `/api/orders` | cookie | `{service,amountCents?,details?}` → reference `NL-YYYYMMDD-XXXXXX` |
| PATCH | `/api/orders/:id` | cookie | members may only set `cancelled`; admins any status |
| GET | `/api/uploads` | cookie | own files + quota usage |
| POST | `/api/uploads` | cookie | raw body, `x-filename`, optional `x-expires-days`; ≤ 4 MB |
| GET | `/api/uploads/:id` | cookie | owner/admin only, `Content-Disposition: attachment` |
| DELETE | `/api/uploads/:id` | cookie | owner/admin only → 204 |
| GET/POST | `/api/cron/daily` | `CRON_SECRET` | purges expired data; logs to `job_runs` |
| POST | `/api/internal/agent-runs` | `AUDIT_TOKEN` | batch-inserts up to 100 orchestration rows (`agent_runs`) |
| GET | `/api/internal/agent-runs` | `AUDIT_TOKEN` | reads the audit trail (`?correlation_id=`, `?worker=`, newest 200) |

### Upload from the browser or with curl

```bash
curl -s -X POST https://www.neonlegacies.co.za/api/uploads \
  -H "cookie: nl_session=$SESSION" \
  -H "x-filename: $(python3 -c 'import urllib.parse;print(urllib.parse.quote("ID copy.pdf"))')" \
  -H "content-type: application/pdf" \
  --data-binary @id-copy.pdf
```

---

## 6. Security model

- **Passwords**: scrypt (`N=16384, r=8, p=1`, 64-byte key) with a 16-byte
  random salt per password. Stored as `scrypt$N$r$p$salt$hash`; verification is
  constant-time. Unknown emails still spend the same work, so response times do
  not reveal who has an account.
- **Sessions**: 32 random bytes, base64url, in `nl_session` — `HttpOnly`,
  `SameSite=Lax`, `Secure` whenever the request is https. Only the SHA-256 of
  the token is stored, so a database dump cannot be replayed.
- **CSRF**: `SameSite=Lax` plus an Origin/Referer check on every non-GET.
- **Authorisation**: ownership is a SQL predicate (`o.user_id = $1`), not a
  hidden button. Another member's order or file returns **404**, not 403, so
  ids cannot be probed.
- **Throttling**: failures per email/IP live in `login_attempts` because
  serverless has no memory between requests.
- **Member pages stay static**: `dashboard.html` is public HTML; the data
  behind it is only returned with a valid session. Never put private data into
  a static page.
- **Email links are bearer tokens**: single use, 24 h (verify) / 60 min (reset),
  stored only as SHA-256. `AUTH_EXPOSE_LINKS` exists for local testing only.

---

## 7. Local development

```bash
npm install
npm run dev          # http://localhost:8000
```

PGlite gives you a real Postgres in-process, stored in `.data/pglite`
(gitignored). Dev defaults: email verification off and mail to the console, so
signup signs you straight in.

Run everything CI runs:

```bash
npm test              # 15 API integration tests
npm run build:verify  # public/ build + "nothing private got published"
node apps-script/test/google-auth.test.js
node apps-script/test/cloudflare-worker.test.js
```

---

## 8. Limits and known trade-offs

- **4 MB per upload** — Vercel caps a function request at ~4.5 MB. Larger
  documents need object storage (Vercel Blob / S3) and a signed-URL flow.
- **Files in Postgres** — simplest thing that is backed up with the database;
  fine for ID copies and PDFs, not for video.
- **No 2FA yet.** Add TOTP before this guards high-value accounts.
- **Cold starts** — the function opens a small pool per instance; Neon's pooled
  host plus `PG_POOL_MAX=3` keeps that cheap.
- **Google sign-in is unchanged** (`auth.js` + Apps Script). The dashboard uses
  email + password; linking Google identities to `users` is the next step.

---

## 10. Neon project services (CLI-provisioned)

| | |
|---|---|
| Project | `neon-legacies` (`tiny-moon-04002155`) |
| Branch | `production` (`br-bold-resonance-bgq7bs7w`), default |
| Region / engine | `aws-eu-central-1`, Postgres 18 |
| Policy | `neon.ts` — Auth, AI Gateway, Functions (`health`), Realtime |

`neon deploy` applied that policy and pulled 11 variables into `.env.local`
(gitignored): `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `NEON_BRANCH`,
`NEON_BRANCH_ID`, `NEON_AUTH_BASE_URL`, `NEON_AUTH_JWKS_URL`,
`NEON_FUNCTION_HOST_SUFFIX`, `NEON_AI_GATEWAY_BASE_URL`,
`NEON_AI_GATEWAY_TOKEN`, `NEON_REALTIME_URL`, `NEON_REALTIME_SECRET`.

| Service | Verified by | Wired into the app? |
|---|---|---|
| **Postgres** | `db/schema.sql` applied (8 tables); `npm run smoke:neon` → 10/10 checks (signup, verify, session, order, upload byte-for-byte, cron purge) | **Yes.** `DATABASE_URL` → `pg` on Vercel (`attachDatabasePool`), WebSocket driver only for machines that cannot reach 5432 |
| **Functions** | `curl` on `…-health.compute.c-9.eu-central-1.aws.neon.tech/` → `{"ok":true,…,"counts":{…}}` | As an ops probe (`health.ts`). The site's request path stays on Vercel |
| **Neon Auth** | `curl $NEON_AUTH_JWKS_URL` → Ed25519 JWKS, HTTP 200 | **No** — the app has its own scrypt/session auth with tests; the Neon skill explicitly says not to replace a working auth server |
| **AI Gateway** | `GET /v1/models` → 69/69 enabled; `POST /v1/chat/completions` → HTTP 200 | **No** — the site makes no LLM calls (only the local `neon_agents/` + `ceo/` tooling does) |
| **Realtime** | `neon realtime subscribe "select count(*) as users from users"` → initial snapshot + “Live — waiting for changes” | **No** — no reactive UI to subscribe yet |

Commands:

```bash
npm run db:migrate:http   # schema over 443 (when 5432 is blocked)
npm run db:migrate        # schema over the direct host (normal networks/CI)
npm run smoke:neon        # 10 end-to-end checks against the real branch
neon realtime subscribe "select count(*) as users from users"
```

Notes:
- From this sandbox, TCP 5432 is accepted then reset after the SSL request, so
  migrations and the smoke test use Neon's WebSocket driver over 443. Vercel
  reaches 5432 normally, which is why the app keeps `pg`.
- `DATABASE_URL` in `.env.local` is quoted; paste the value **without** the
  surrounding quotes when adding it to Vercel.
- The function created by `neon init` (`hello`) was replaced by `health`; the
  old deployment may linger until `neon functions delete hello`.

---

## 11. Rollback

- **Vercel**: *Deployments → previous → Promote to Production*. The schema is
  additive, so an older build keeps working.
- **Domain**: point the `www` CNAME back to `mvmalusii-hub.github.io`. GitHub
  Pages never stopped publishing, so the static site returns immediately (the
  dashboard shows its "API not deployed here" notice).
- **Data**: `pg_dump "$DATABASE_URL" -Fc -f neon-legacies.dump` (Neon keeps
  point-in-time restore, with a shorter window on the free tier).
