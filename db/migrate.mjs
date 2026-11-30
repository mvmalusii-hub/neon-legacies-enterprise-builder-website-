#!/usr/bin/env node
/**
 * Apply db/schema.sql to the database in DATABASE_URL.
 *
 *   DATABASE_URL='postgresql://...neon.tech/neondb?sslmode=require' npm run db:migrate
 *
 * Idempotent: every statement is CREATE ... IF NOT EXISTS, so running it on
 * every deploy is safe. Wrapped in one transaction - a failure changes nothing.
 */
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import pg from 'pg';

const here = path.dirname(fileURLToPath(import.meta.url));
const schemaPath = path.join(here, 'schema.sql');

const url = process.env.DATABASE_URL_DIRECT || process.env.DATABASE_URL ||
    process.env.POSTGRES_URL || '';
if (!url) {
    console.error('DATABASE_URL is not set. Example:\n' +
        "  export DATABASE_URL='postgresql://user:pass@ep-xxx-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require'");
    process.exit(1);
}

// Neon's postgres skill: run migrations over a direct (non-pooled) connection.
// Transaction-level pooling can hand consecutive statements to different
// backends, which breaks BEGIN … COMMIT in schema work.
if (/-pooler\./.test(url) && !process.env.DATABASE_URL_DIRECT) {
    console.warn('Note: this is a pooled connection. Schema migrations prefer the ' +
        'direct one - set DATABASE_URL_DIRECT to the hostname without "-pooler".');
}

const local = /^postgres(ql)?:\/\/([^@/]*@)?(localhost|127\.0\.0\.1|\[::1\])/i.test(url);
const ssl = local || /sslmode=disable/.test(url) ? undefined : { rejectUnauthorized: true };

const client = new pg.Client({ connectionString: url, ssl });
const sql = await readFile(schemaPath, 'utf8');

await client.connect();
try {
    await client.query('begin');
    await client.query(sql);
    await client.query(
        "insert into schema_migrations (version) values ('001_init') " +
        'on conflict (version) do nothing'
    );
    await client.query('commit');

    const { rows } = await client.query(
        `select count(*)::int as tables
           from information_schema.tables
          where table_schema = current_schema() and table_type = 'BASE TABLE'`
    );
    console.log('Schema applied to ' + new URL(url).host +
        ' (' + rows[0].tables + ' tables).');
} catch (err) {
    try { await client.query('rollback'); } catch (ignored) { /* gone */ }
    console.error('Migration failed: ' + err.message);
    process.exitCode = 1;
} finally {
    await client.end();
}
