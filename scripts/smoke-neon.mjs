#!/usr/bin/env node
/**
 * End-to-end smoke test against the real Neon branch.
 *
 *   node scripts/smoke-neon.mjs
 *
 * Drives the same handlers Vercel runs (api/_lib/app.js) against Neon over the
 * WebSocket driver, because this sandbox cannot reach 5432. Signup → verify →
 * order → upload → download → cron → purge, then it deletes the throwaway user
 * so the branch is left clean.
 */
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { Pool } from '@neondatabase/serverless';

const require = createRequire(import.meta.url);
const ROOT = path.resolve(fileURLToPath(new URL('..', import.meta.url)));

async function loadEnv() {
    if (process.env.DATABASE_URL) { return; }
    const text = await readFile(path.join(ROOT, '.env.local'), 'utf8');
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
}

await loadEnv();
process.env.AUTH_REQUIRE_VERIFIED_EMAIL = 'true';
process.env.MAIL_TRANSPORT = 'console';
process.env.AUTH_EXPOSE_LINKS = 'true';
process.env.CRON_SECRET = process.env.CRON_SECRET || 'smoke-cron-secret';
process.env.APP_URL = 'https://www.neonlegacies.co.za';

const { route } = require('../api/_lib/app.js');

const pool = new Pool({
    connectionString: process.env.DATABASE_URL_UNPOOLED || process.env.DATABASE_URL,
    max: 2
});
const db = { query: (text, params) => pool.query(text, params) };

const results = [];
function record(name, ok, detail) {
    results.push({ name, ok, detail });
    console.log((ok ? '  PASS  ' : '  FAIL  ') + name + (detail ? '  —  ' + detail : ''));
}

function ctx(method, pathname, options) {
    const opts = options || {};
    const headers = Object.assign({ host: 'www.neonlegacies.co.za' }, opts.headers || {});
    if (opts.cookie) { headers.cookie = 'nl_session=' + encodeURIComponent(opts.cookie); }
    return {
        method,
        path: pathname,
        query: Object.fromEntries(new URL('https://x.test' + pathname).searchParams),
        headers,
        body: opts.body === undefined ? Buffer.alloc(0)
            : (Buffer.isBuffer(opts.body) ? opts.body : Buffer.from(JSON.stringify(opts.body))),
        ip: '203.0.113.77'
    };
}
const body = (res) => JSON.parse(res.body || '{}');
const cookieOf = (res) => {
    const first = String(res.headers['set-cookie'] || '').split(';')[0];
    return decodeURIComponent(first.split('=').slice(1).join('='));
};

const email = 'smoke+' + Date.now() + '@neonlegacies.test';
const password = 'smoke test passphrase';
let userId = null;

try {
    const health = await route(ctx('GET', '/api/health'), db);
    record('postgres: /api/health through the real branch',
        health.status === 200 && body(health).ok === true, 'HTTP ' + health.status);

    const signup = await route(ctx('POST', '/api/auth/signup', {
        body: { email, password, fullName: 'Smoke Test' }
    }), db);
    const signupBody = body(signup);
    record('signup writes a row and issues a verification link',
        signup.status === 201 && Boolean(signupBody.verifyUrl), 'HTTP ' + signup.status);
    userId = signupBody.user && signupBody.user.id;

    const token = new URL(signupBody.verifyUrl).searchParams.get('token');
    const verify = await route(ctx('GET',
        '/api/auth/verify?token=' + encodeURIComponent(token)), db);
    const cookie = cookieOf(verify);
    record('verify link confirms the address and opens a session',
        verify.status === 303 && cookie.length > 40, 'HTTP ' + verify.status);

    const me = await route(ctx('GET', '/api/auth/me', { cookie }), db);
    record('session reads back from Postgres',
        me.status === 200 && body(me).user.email === email, 'HTTP ' + me.status);

    const order = await route(ctx('POST', '/api/orders', {
        cookie, body: { service: 'Liquor licence application', amountCents: 125000 }
    }), db);
    const orderBody = body(order);
    record('order insert returns a reference',
        order.status === 201 && /^NL-\d{8}-[0-9A-F]{6}$/.test(orderBody.order.reference),
        orderBody.order && orderBody.order.reference);

    const list = await route(ctx('GET', '/api/orders', { cookie }), db);
    record('order list scoped to the member',
        list.status === 200 && body(list).total === 1, 'total=' + body(list).total);

    const bytes = Buffer.from('%PDF-1.4 neon smoke test\n', 'utf8');
    const upload = await route(ctx('POST', '/api/uploads', {
        cookie,
        headers: {
            'x-filename': 'smoke.pdf',
            'content-type': 'application/octet-stream',
            'x-content-type': 'application/pdf'
        },
        body: bytes
    }), db);
    const uploadBody = body(upload);
    record('upload stores bytes in Postgres', upload.status === 201,
        uploadBody.upload ? uploadBody.upload.byteSize + ' bytes'
            : JSON.stringify(uploadBody).slice(0, 90));

    if (uploadBody.upload) {
        const download = await route(ctx('GET',
            '/api/uploads/' + uploadBody.upload.id, { cookie }), db);
        const same = Buffer.isBuffer(download.body) && download.body.equals(bytes);
        record('download returns the exact bytes',
            download.status === 200 && same,
            download.body ? download.body.length + ' bytes' : 'no body');
    }

    await db.query(
        "update sessions set expires_at = now() - interval '10 days' where user_id = $1",
        [userId]);
    const cron = await route(ctx('GET', '/api/cron/daily', {
        headers: { authorization: 'Bearer ' + process.env.CRON_SECRET }
    }), db);
    record('cron runs and purges the expired session',
        cron.status === 200 && body(cron).results.sessions >= 1,
        JSON.stringify(body(cron).results || {}));

    const afterCron = await route(ctx('GET', '/api/auth/me', { cookie }), db);
    record('purged session is refused', afterCron.status === 401,
        'HTTP ' + afterCron.status);
} catch (err) {
    record('smoke run', false, (err && err.message) || String(err));
} finally {
    if (userId) {
        await db.query('delete from users where id = $1', [userId]).catch(function () {});
    }
    await pool.end().catch(function () {});
}

const failed = results.filter(function (result) { return !result.ok; }).length;
console.log('\n' + (results.length - failed) + '/' + results.length + ' checks passed.');
if (failed) { process.exitCode = 1; }
