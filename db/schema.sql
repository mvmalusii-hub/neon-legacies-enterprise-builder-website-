-- ============================================================
--  Neon Legacies Enterprise Builder - members database
--  ------------------------------------------------------------
--  Target: Postgres 15+ (Neon, or any managed Postgres).
--  Idempotent: safe to run on every deploy.
--
--    npm run db:migrate        (reads DATABASE_URL)
--
--  Nothing here is published to the website - `db/` is excluded
--  from the static build (scripts/build-static.mjs).
-- ============================================================

-- ------------------------------------------------------------
-- 1. People
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email           text NOT NULL,
    password_hash   text,
    full_name       text,
    role            text NOT NULL DEFAULT 'member'
                    CHECK (role IN ('member', 'admin')),
    email_verified  boolean NOT NULL DEFAULT false,
    disabled        boolean NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_login_at   timestamptz
);

-- Case-insensitive uniqueness without the citext extension.
CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_key ON users (lower(email));

-- ------------------------------------------------------------
-- 2. Sessions (the cookie only ever holds a random token; the
--    database holds its SHA-256, so a leaked dump is not a login)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash    text NOT NULL UNIQUE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    ip            text,
    user_agent    text,
    revoked_at    timestamptz
);

CREATE INDEX IF NOT EXISTS sessions_user_idx   ON sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions (expires_at);

-- ------------------------------------------------------------
-- 3. One-shot email tokens (verify address / reset password)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS email_tokens (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('verify', 'reset')),
    token_hash  text NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    used_at     timestamptz
);

CREATE INDEX IF NOT EXISTS email_tokens_user_idx ON email_tokens (user_id, kind);

-- ------------------------------------------------------------
-- 4. Login throttling (serverless has no memory, so the counter
--    has to live in the database)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS login_attempts (
    id          bigserial PRIMARY KEY,
    email       text NOT NULL,
    ip          text,
    ok          boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS login_attempts_email_idx ON login_attempts (lower(email), created_at DESC);
CREATE INDEX IF NOT EXISTS login_attempts_ip_idx    ON login_attempts (ip, created_at DESC);

-- ------------------------------------------------------------
-- 5. Orders (what the member dashboard reads and writes)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    reference     text NOT NULL UNIQUE,
    service       text NOT NULL,
    status        text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'in_progress', 'completed', 'cancelled', 'stale')),
    amount_cents  integer NOT NULL DEFAULT 0 CHECK (amount_cents >= 0),
    currency      text NOT NULL DEFAULT 'ZAR',
    details       jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS orders_user_idx   ON orders (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS orders_status_idx ON orders (status);

-- ------------------------------------------------------------
-- 6. Uploads (files live in Postgres so there is no second store
--    to secure or back up; capped at 4 MB by the API)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS uploads (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    filename      text NOT NULL,
    content_type  text NOT NULL DEFAULT 'application/octet-stream',
    byte_size     integer NOT NULL CHECK (byte_size >= 0),
    sha256        text NOT NULL,
    data          bytea NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz
);

CREATE INDEX IF NOT EXISTS uploads_user_idx   ON uploads (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS uploads_expiry_idx ON uploads (expires_at);

-- ------------------------------------------------------------
-- 7. Scheduled-job log (one row per cron run)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS job_runs (
    id           bigserial PRIMARY KEY,
    job          text NOT NULL,
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    ok           boolean,
    detail       jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS job_runs_job_idx ON job_runs (job, started_at DESC);

-- ------------------------------------------------------------
-- 8. Migration bookkeeping
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------
-- 9. Agent runs - the orchestration audit trail
--    One row per worker TaskResult, plus one for the CEO synthesis.
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_runs (
    id             bigserial PRIMARY KEY,
    correlation_id uuid NOT NULL,
    task_id        text,
    worker         text NOT NULL,
    status         text NOT NULL
                   CHECK (status IN ('completed', 'failed', 'needs_human')),
    summary        text,
    evidence       jsonb,
    tokens_in      integer NOT NULL DEFAULT 0 CHECK (tokens_in >= 0),
    tokens_out     integer NOT NULL DEFAULT 0 CHECK (tokens_out >= 0),
    cost_estimate  numeric(12, 6) NOT NULL DEFAULT 0,
    error          text,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS agent_runs_correlation_idx ON agent_runs (correlation_id);
CREATE INDEX IF NOT EXISTS agent_runs_worker_idx      ON agent_runs (worker, created_at DESC);
