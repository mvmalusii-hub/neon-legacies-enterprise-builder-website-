'use strict';
/**
 * Postgres access.
 *
 * On Vercel the DATABASE_URL is Neon's *pooled* connection string
 * (`postgresql://...-pooler...neon.tech/neondb?sslmode=require`).
 * Tests inject their own `db` object (PGlite), so nothing here is
 * imported by the test suite.
 */
const { Pool } = require('pg');

const state = { pool: null, url: null };

function connectionString() {
    const url = process.env.DATABASE_URL || process.env.POSTGRES_URL ||
        process.env.POSTGRES_PRISMA_URL || '';
    if (!url) {
        throw new Error('DATABASE_URL is not set (Neon connection string)');
    }
    return url;
}

/** Neon and every hosted PG need TLS; a local socket does not. */
function needsSsl(url) {
    if (/sslmode=disable/.test(url)) { return false; }
    return !/^postgres(ql)?:\/\/([^@/]*@)?(localhost|127\.0\.0\.1|\[::1\])/i.test(url);
}

function getPool() {
    const url = connectionString();
    if (state.pool && state.url === url) { return state.pool; }
    if (state.pool) { state.pool.end().catch(function () {}); }
    state.pool = new Pool({
        connectionString: url,
        // Serverless: keep it small, the platform fans out per instance.
        max: Number(process.env.PG_POOL_MAX || 3),
        idleTimeoutMillis: 10_000,
        connectionTimeoutMillis: 10_000,
        ssl: needsSsl(url) ? { rejectUnauthorized: true } : undefined,
        application_name: 'neon-legacies-site'
    });
    state.url = url;
    state.pool.on('error', function (err) {
        console.error(JSON.stringify({
            level: 'error', msg: 'postgres pool error', error: err.message
        }));
    });
    attachForVercel(state.pool);
    return state.pool;
}

/**
 * Neon's postgres skill: on Vercel use node-postgres with Fluid compute and
 * `attachDatabasePool` so the runtime closes idle connections instead of
 * leaving them to pile up between invocations. Absent locally (dev server and
 * tests inject their own db), so this is best-effort by design.
 */
function attachForVercel(pool) {
    try {
        // eslint-disable-next-line global-require
        const { attachDatabasePool } = require('@vercel/functions');
        if (typeof attachDatabasePool === 'function') { attachDatabasePool(pool); }
    } catch (err) {
        /* not running on Vercel, or the helper is unavailable: nothing to do */
    }
}

function query(text, params) {
    return getPool().query(text, params);
}

/** Run `fn(client)` inside BEGIN/COMMIT, rolling back on any throw. */
async function withTransaction(fn) {
    const client = await getPool().connect();
    try {
        await client.query('begin');
        const result = await fn(client);
        await client.query('commit');
        return result;
    } catch (err) {
        try { await client.query('rollback'); } catch (ignored) { /* already dead */ }
        throw err;
    } finally {
        client.release();
    }
}

async function close() {
    if (!state.pool) { return; }
    const pool = state.pool;
    state.pool = null;
    state.url = null;
    await pool.end();
}

module.exports = { query, withTransaction, getPool, needsSsl, close };
