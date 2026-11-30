/**
 * Neon Function: health.
 *
 * Replaces the `hello` stub that `neon init` generated. It is the app's first
 * real wiring of Neon Functions: a Web-standard handler (Node 24 runtime) that
 * queries the branch's Lakebase Postgres through the injected DATABASE_URL and
 * reports row counts, so the function proves the database path end to end from
 * inside Neon's own network.
 *
 * Deploy:  neon deploy       (neon.ts declares it)
 * Invoke:  curl <function-url>
 */
import { Pool } from "pg";
import { parseEnv } from "@neon/env";
import { attachDatabasePool } from "@neon/functions";
import config from "./neon";

// Only the pooled URL is needed here: parseEnv validates it and ignores the
// unpooled/auth/gateway variables this handler does not use.
const { postgres } = parseEnv(config, ["DATABASE_URL"]);

const pool = new Pool({ connectionString: postgres.databaseUrl, max: 5 });
attachDatabasePool(pool);

const COUNT_SQL = `
  select
    (select count(*)::int from users)     as users,
    (select count(*)::int from sessions)  as sessions,
    (select count(*)::int from orders)    as orders,
    (select count(*)::int from uploads)   as uploads,
    (select count(*)::int from job_runs)  as job_runs
`;

async function handler(): Promise<Response> {
    try {
        const { rows } = await pool.query(COUNT_SQL);
        return Response.json({
            ok: true,
            service: "neon-legacies-health",
            runtime: "neon-functions",
            counts: rows[0],
            time: new Date().toISOString(),
        });
    } catch (error) {
        return Response.json({
            ok: false,
            service: "neon-legacies-health",
            error: error instanceof Error ? error.message : String(error),
        }, { status: 500 });
    }
}

export default { fetch: handler };
