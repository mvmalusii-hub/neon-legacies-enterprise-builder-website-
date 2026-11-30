#!/usr/bin/env node
/**
 * Apply db/schema.sql over Neon's HTTPS driver instead of TCP 5432.
 *
 *   node db/migrate-http.mjs
 *
 * Use this when the machine running the migration cannot reach 5432 (locked
 * down egress, corporate proxy that mangles STARTTLS) but HTTPS works. Each
 * statement is its own request, so the script deliberately avoids BEGIN/COMMIT:
 * every statement in schema.sql is idempotent (CREATE ... IF NOT EXISTS).
 *
 * Vercel/CI with normal egress should keep using `npm run db:migrate` (pg over
 * the direct host) - that is the path the app itself uses at runtime.
 */
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Pool } from '@neondatabase/serverless';

const here = path.dirname(fileURLToPath(import.meta.url));
const envFile = path.resolve(here, '..', '.env.local');

/** Minimal .env reader so this works without shell sourcing. */
async function loadEnv() {
    if (process.env.DATABASE_URL || process.env.DATABASE_URL_UNPOOLED) { return; }
    try {
        const text = await readFile(envFile, 'utf8');
        for (const line of text.split('\n')) {
            const match = /^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/.exec(line);
            if (!match) { continue; }
            let value = match[2].trim();
            if ((value.startsWith('"') && value.endsWith('"')) ||
                (value.startsWith("'") && value.endsWith("'"))) {
                value = value.slice(1, -1);
            }
            if (!(match[1] in process.env)) { process.env[match[1]] = value; }
        }
    } catch (err) { /* no .env.local: rely on the environment */ }
}

await loadEnv();
const url = process.env.DATABASE_URL_UNPOOLED || process.env.DATABASE_URL || '';
if (!url) {
    console.error('No DATABASE_URL / DATABASE_URL_UNPOOLED. Run `neon deploy` first.');
    process.exit(1);
}

const pool = new Pool({ connectionString: url, max: 1 });
const schema = await readFile(path.join(here, 'schema.sql'), 'utf8');

console.log('Applying db/schema.sql over WebSocket (port 443) to ' +
    new URL(url).host + ' …');

const client = await pool.connect();
try {
    await client.query('begin');
    // One simple-protocol query can carry the whole file: the driver sends it
    // as a single request, so the DDL finishes in one round trip instead of 40.
    await client.query(schema);
    await client.query(
        "insert into schema_migrations (version) values ('001_init') " +
        'on conflict (version) do nothing');
    await client.query('commit');

    const tables = await client.query(
        `select table_name from information_schema.tables
          where table_schema = current_schema() and table_type = 'BASE TABLE'
          order by table_name`);
    console.log('Schema applied in one transaction. Tables: ' +
        tables.rows.map(function (row) { return row.table_name; }).join(', '));
} catch (err) {
    try { await client.query('rollback'); } catch (ignored) { /* gone */ }
    console.error('Migration failed, nothing changed: ' + err.message);
    process.exitCode = 1;
} finally {
    client.release();
    await pool.end().catch(function () {});
}
