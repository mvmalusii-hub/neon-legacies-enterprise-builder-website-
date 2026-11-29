'use strict';
/**
 * Scheduled jobs, driven by Vercel Cron (`vercel.json`) or any external
 * scheduler. One daily pass:
 *
 *   - drop sessions that expired or were revoked more than 7 days ago
 *   - drop used/expired email tokens
 *   - drop uploads past their own expiry
 *   - drop throttle rows older than 30 days
 *   - mark orders still pending after 30 days as 'stale'
 *
 * Protected by CRON_SECRET (Vercel sends it automatically as a Bearer token
 * when the env var exists).
 */
const crypto = require('node:crypto');
const http = require('../http');

function secretMatches(ctx) {
    const expected = String(process.env.CRON_SECRET || '');
    const given = String((ctx.headers || {}).authorization || '');
    if (!expected) { return false; }
    const wanted = Buffer.from('Bearer ' + expected);
    const actual = Buffer.from(given);
    if (wanted.length !== actual.length) { return false; }
    return crypto.timingSafeEqual(wanted, actual);
}

async function counted(db, sql, params) {
    const result = await db.query(sql.replace(';', '') + ' returning 1', params || []);
    return result.rows.length;
}

async function daily(ctx, db) {
    if (!process.env.CRON_SECRET) {
        throw new http.HttpError(503, 'cron_not_configured',
            'Set CRON_SECRET so scheduled jobs can authenticate.');
    }
    if (!secretMatches(ctx)) {
        throw new http.HttpError(401, 'unauthorized',
            'Scheduled job credentials are wrong.');
    }

    const startedAt = Date.now();
    const results = {};
    results.sessions = await counted(db,
        `delete from sessions
          where expires_at < now() - interval '7 days'
             or (revoked_at is not null and revoked_at < now() - interval '7 days')`);
    results.tokens = await counted(db,
        `delete from email_tokens
          where (used_at is not null and used_at < now() - interval '1 day')
             or expires_at < now() - interval '7 days'`);
    results.uploads = await counted(db,
        `delete from uploads where expires_at is not null and expires_at < now()`);
    results.attempts = await counted(db,
        `delete from login_attempts where created_at < now() - interval '30 days'`);
    results.staleOrders = await counted(db,
        `update orders
            set status = 'stale', updated_at = now()
          where status = 'pending'
            and created_at < now() - interval '30 days'`);

    const tookMs = Date.now() - startedAt;
    await db.query(
        `insert into job_runs (job, finished_at, ok, detail)
         values ('daily', now(), true, $1::jsonb)`,
        [JSON.stringify({ results: results, tookMs: tookMs })]);

    return http.json(200, { ok: true, job: 'daily', tookMs: tookMs, results: results });
}

module.exports = { daily, secretMatches };
