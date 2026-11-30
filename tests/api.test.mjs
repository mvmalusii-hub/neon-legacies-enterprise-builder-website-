/**
 * API integration tests.
 *
 *   npm test
 *
 * These run the real handlers from api/ against PGlite - a full Postgres
 * compiled to WebAssembly - so SQL, constraints, bytea round-trips and
 * timing-sensitive flows are genuinely exercised, with no server and no
 * network. The same code is what Vercel executes against Neon.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { PGlite } from '@electric-sql/pglite';

const require = createRequire(import.meta.url);
const { route } = require('../api/_lib/app.js');

process.env.AUTH_REQUIRE_VERIFIED_EMAIL = 'true';
process.env.MAIL_TRANSPORT = 'console';
process.env.AUTH_EXPOSE_LINKS = 'true';
process.env.AUTH_SESSION_DAYS = '30';
process.env.CRON_SECRET = 'test-cron-secret';
process.env.AUDIT_TOKEN = 'test-audit-token';
process.env.APP_URL = 'https://www.neonlegacies.test';
process.env.ADMIN_EMAILS = 'owner@neonlegacies.test';

const pg = new PGlite();
await pg.waitReady;
await pg.exec(await readFile(new URL('../db/schema.sql', import.meta.url), 'utf8'));
const db = { query: (text, params) => pg.query(text, params) };

function ctx(method, pathname, options) {
    const opts = options || {};
    const headers = Object.assign({ host: 'www.neonlegacies.test' }, opts.headers || {});
    if (opts.cookie) {
        headers.cookie = 'nl_session=' + encodeURIComponent(opts.cookie);
    }
    let body = Buffer.alloc(0);
    if (opts.body !== undefined) {
        body = Buffer.isBuffer(opts.body)
            ? opts.body
            : Buffer.from(JSON.stringify(opts.body), 'utf8');
    }
    return {
        method,
        path: pathname,
        query: Object.fromEntries(new URL('https://x.test' + pathname).searchParams),
        headers,
        body,
        ip: opts.ip || '203.0.113.10'
    };
}

function payload(res) {
    return JSON.parse(res.body || '{}');
}

function sessionFrom(res) {
    const first = String(res.headers['set-cookie'] || '').split(';')[0];
    const value = first.split('=').slice(1).join('=');
    return value ? decodeURIComponent(value) : '';
}

function tokenFrom(url) {
    return new URL(url).searchParams.get('token');
}

/** signup + follow the verification link; returns the signed-in cookie. */
async function makeAccount(email, password, ip) {
    const signup = await route(ctx('POST', '/api/auth/signup', {
        body: { email, password, fullName: 'Test Member' },
        ip
    }), db);
    assert.equal(signup.status, 201, 'signup succeeded for ' + email);
    const data = payload(signup);
    if (!data.verifyUrl) { return sessionFrom(signup); }
    const verify = await route(ctx('GET',
        '/api/auth/verify?token=' + encodeURIComponent(tokenFrom(data.verifyUrl)),
        { ip }), db);
    assert.equal(verify.status, 303, 'verification link signed the member in');
    return sessionFrom(verify);
}

const PASSWORD = 'correct horse battery';

test('health reports the database is reachable', async () => {
    const res = await route(ctx('GET', '/api/health'), db);
    assert.equal(res.status, 200);
    assert.equal(payload(res).ok, true);
    assert.equal(res.headers['cache-control'], 'no-store');
});

test('signup stores a scrypt hash, never the password, and asks for verification', async () => {
    const res = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'Thabo@Example.com ', password: PASSWORD, fullName: 'Thabo M' }
    }), db);
    assert.equal(res.status, 201);
    const data = payload(res);
    assert.equal(data.user.email, 'thabo@example.com', 'email normalised');
    assert.equal(data.verificationRequired, true);
    assert.match(data.verifyUrl,
        /^https:\/\/www\.neonlegacies\.test\/api\/auth\/verify\?token=/);
    assert.equal(res.headers['set-cookie'], undefined,
        'no session before the address is confirmed');

    const stored = await db.query('select password_hash from users where email = $1',
        ['thabo@example.com']);
    assert.match(stored.rows[0].password_hash, /^scrypt\$16384\$8\$1\$/);
    assert.ok(!stored.rows[0].password_hash.includes(PASSWORD),
        'the plaintext password is nowhere in the row');
});

test('login is refused until the email is confirmed, then works', async () => {
    const before = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'thabo@example.com', password: PASSWORD }
    }), db);
    assert.equal(before.status, 403);
    assert.equal(payload(before).error, 'email_not_verified');

    const res = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'lerato@example.com', password: PASSWORD }
    }), db);
    const verify = await route(ctx('GET',
        '/api/auth/verify?token=' + encodeURIComponent(tokenFrom(payload(res).verifyUrl))), db);
    assert.equal(verify.status, 303);
    assert.equal(verify.headers.location, '/dashboard.html?verified=1');
    const cookie = sessionFrom(verify);
    assert.ok(cookie.length > 40, 'verification signed the member in');

    const me = await route(ctx('GET', '/api/auth/me', { cookie }), db);
    assert.equal(me.status, 200);
    assert.equal(payload(me).user.email, 'lerato@example.com');
    assert.equal(payload(me).user.emailVerified, true);

    const login = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'lerato@example.com', password: PASSWORD }
    }), db);
    assert.equal(login.status, 200);
    assert.ok(sessionFrom(login).length > 40);
    assert.equal(payload(login).stats.orders, 0);
});

test('duplicate emails, weak passwords and bad addresses are refused', async () => {
    const dup = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'LERATO@example.com', password: PASSWORD }
    }), db);
    assert.equal(dup.status, 409);
    assert.equal(payload(dup).error, 'email_taken');

    const weak = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'weak@example.com', password: 'short' }
    }), db);
    assert.equal(weak.status, 400);
    assert.equal(payload(weak).error, 'weak_password');

    const bad = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'not-an-email', password: PASSWORD }
    }), db);
    assert.equal(bad.status, 400);
    assert.equal(payload(bad).error, 'invalid_email');
});

test('wrong passwords fail, correct ones open a session, logout closes it', async () => {
    await makeAccount('sipho@example.com', PASSWORD);
    const wrong = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'sipho@example.com', password: 'not the password' }
    }), db);
    assert.equal(wrong.status, 401);
    assert.equal(payload(wrong).error, 'invalid_credentials');

    const unknown = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'nobody@example.com', password: 'whatever-long-enough' },
        ip: '198.51.100.11'
    }), db);
    assert.equal(unknown.status, 401, 'unknown accounts look like wrong passwords');

    const login = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'sipho@example.com', password: PASSWORD }
    }), db);
    assert.equal(login.status, 200);
    const fresh = sessionFrom(login);

    const me = await route(ctx('GET', '/api/auth/me', { cookie: fresh }), db);
    assert.equal(me.status, 200);

    const out = await route(ctx('POST', '/api/auth/logout', { cookie: fresh }), db);
    assert.equal(out.status, 200);
    const after = await route(ctx('GET', '/api/auth/me', { cookie: fresh }), db);
    assert.equal(after.status, 401, 'the old cookie is dead after logout');
});

test('the ninth failed attempt in a row is throttled out', async () => {
    const ip = '198.51.100.200';
    await makeAccount('locked@example.com', PASSWORD, ip);
    // Shipped default: 8 failures per email per 15-minute window.
    const statuses = [];
    for (let attempt = 0; attempt < 9; attempt += 1) {
        const res = await route(ctx('POST', '/api/auth/login', {
            body: { email: 'locked@example.com', password: 'wrong password here' },
            ip
        }), db);
        statuses.push(res.status);
    }
    assert.deepEqual(statuses, [401, 401, 401, 401, 401, 401, 401, 401, 429],
        'throttle enforced in the database: ' + statuses.join(','));
    assert.equal(statuses.filter(function (code) { return code === 429; }).length, 1);
});

test('unauthenticated and cross-site requests are refused', async () => {
    const noCookie = await route(ctx('GET', '/api/orders'), db);
    assert.equal(noCookie.status, 401);

    const cookie = await makeAccount('csrf@example.com', PASSWORD);
    const evil = await route(ctx('POST', '/api/orders', {
        cookie,
        headers: { origin: 'https://evil.example' },
        body: { service: 'Liquor licence' }
    }), db);
    assert.equal(evil.status, 403);
    assert.equal(payload(evil).error, 'bad_origin');

    const sameOrigin = await route(ctx('POST', '/api/orders', {
        cookie,
        headers: { origin: 'https://www.neonlegacies.test' },
        body: { service: 'Liquor licence' }
    }), db);
    assert.equal(sameOrigin.status, 201, 'our own origin is allowed');

    const unknownRoute = await route(ctx('GET', '/api/nope'), db);
    assert.equal(unknownRoute.status, 404);
});

test('orders: members see only their own, may cancel, may not complete', async () => {
    const member = await makeAccount('mem@example.com', PASSWORD);
    const other = await makeAccount('other@example.com', PASSWORD);
    const admin = await makeAccount('owner@neonlegacies.test', PASSWORD);

    const created = await route(ctx('POST', '/api/orders', {
        cookie: member,
        body: {
            service: 'Company registration',
            amountCents: 45000,
            details: { company: 'Acme' }
        }
    }), db);
    assert.equal(created.status, 201);
    const order = payload(created).order;
    assert.match(order.reference, /^NL-\d{8}-[0-9A-F]{6}$/);
    assert.equal(order.status, 'pending');
    assert.equal(order.amountCents, 45000);
    assert.deepEqual(order.details, { company: 'Acme' });

    const own = await route(ctx('GET', '/api/orders', { cookie: member }), db);
    assert.equal(payload(own).total, 1);
    assert.equal(payload(own).scope, 'own');

    const otherList = await route(ctx('GET', '/api/orders', { cookie: other }), db);
    assert.equal(payload(otherList).total, 0, 'other members see nothing');

    const steal = await route(ctx('PATCH', '/api/orders/' + order.id, {
        cookie: other, body: { status: 'cancelled' }
    }), db);
    assert.equal(steal.status, 404, 'not even the existence of the order leaks');

    const complete = await route(ctx('PATCH', '/api/orders/' + order.id, {
        cookie: member, body: { status: 'completed' }
    }), db);
    assert.equal(complete.status, 403);
    assert.equal(payload(complete).error, 'admin_only');

    const cancelled = await route(ctx('PATCH', '/api/orders/' + order.id, {
        cookie: member, body: { status: 'cancelled' }
    }), db);
    assert.equal(cancelled.status, 200);
    assert.equal(payload(cancelled).order.status, 'cancelled');

    const again = await route(ctx('PATCH', '/api/orders/' + order.id, {
        cookie: member, body: { status: 'cancelled' }
    }), db);
    assert.equal(again.status, 409);

    const adminList = await route(ctx('GET', '/api/orders', { cookie: admin }), db);
    assert.equal(payload(adminList).scope, 'all');
    assert.ok(payload(adminList).total >= 2);
    assert.ok(payload(adminList).orders[0].email, 'admin sees who placed it');

    const second = await route(ctx('POST', '/api/orders', {
        cookie: member, body: { service: 'UIF filing' }
    }), db);
    const secondId = payload(second).order.id;
    const done = await route(ctx('PATCH', '/api/orders/' + secondId, {
        cookie: admin, body: { status: 'completed' }
    }), db);
    assert.equal(done.status, 200);
    assert.equal(payload(done).order.status, 'completed');
});

test('orders reject invalid input', async () => {
    const cookie = await makeAccount('input@example.com', PASSWORD);
    const noService = await route(ctx('POST', '/api/orders', {
        cookie, body: { service: 'x' }
    }), db);
    assert.equal(noService.status, 400);

    const badAmount = await route(ctx('POST', '/api/orders', {
        cookie, body: { service: 'Liquor licence', amountCents: 12.5 }
    }), db);
    assert.equal(badAmount.status, 400);

    const badFilter = await route(ctx('GET', '/api/orders?status=hacked', { cookie }), db);
    assert.equal(badFilter.status, 400);
    assert.equal(payload(badFilter).error, 'invalid_status');
});

test('uploads store bytes, download them back, and stay private', async () => {
    const cookie = await makeAccount('files@example.com', PASSWORD);
    const other = await makeAccount('snoop@example.com', PASSWORD);
    const bytes = Buffer.from('%PDF-1.4 test file', 'utf8');

    const created = await route(ctx('POST', '/api/uploads', {
        cookie,
        headers: {
            'x-filename': 'Test%20Doc.pdf',
            // What the browser sends: raw bytes so Vercel cannot rewrite them.
            'content-type': 'application/octet-stream',
            'x-content-type': 'application/pdf'
        },
        body: bytes
    }), db);
    assert.equal(created.status, 201);
    const upload = payload(created).upload;
    assert.equal(upload.filename, 'Test Doc.pdf', 'name decoded, path stripped');
    assert.equal(upload.byteSize, bytes.length);
    assert.equal(upload.contentType, 'application/pdf', 'x-content-type wins');

    const download = await route(ctx('GET', '/api/uploads/' + upload.id, { cookie }), db);
    assert.equal(download.status, 200);
    assert.equal(download.headers['content-type'], 'application/pdf');
    assert.equal(download.headers['content-disposition'],
        'attachment; filename="Test Doc.pdf"');
    assert.ok(Buffer.isBuffer(download.body), 'binary body, not JSON');
    assert.equal(download.body.length, bytes.length);
    assert.equal(download.body.toString('utf8'), '%PDF-1.4 test file',
        'the exact bytes came back out of Postgres');

    const list = await route(ctx('GET', '/api/uploads', { cookie }), db);
    assert.equal(payload(list).usage.files, 1);
    assert.equal(payload(list).usage.maxFileBytes, 4 * 1024 * 1024);

    const snoop = await route(ctx('GET', '/api/uploads/' + upload.id, { cookie: other }), db);
    assert.equal(snoop.status, 404, 'another member cannot read the file');

    const tooBig = await route(ctx('POST', '/api/uploads', {
        cookie,
        headers: { 'x-filename': 'big.bin' },
        body: Buffer.alloc(4 * 1024 * 1024 + 1)
    }), db);
    assert.equal(tooBig.status, 413);
    assert.equal(payload(tooBig).error, 'file_too_large');

    const noName = await route(ctx('POST', '/api/uploads', {
        cookie, body: Buffer.from('x')
    }), db);
    assert.equal(noName.status, 400);
    assert.equal(payload(noName).error, 'missing_filename');

    const removed = await route(ctx('DELETE', '/api/uploads/' + upload.id, { cookie }), db);
    assert.equal(removed.status, 204);
    const gone = await route(ctx('GET', '/api/uploads/' + upload.id, { cookie }), db);
    assert.equal(gone.status, 404);

    // A JSON file keeps its exact bytes (Vercel never gets to parse it).
    const jsonBytes = Buffer.from('{"company": "Acme", "vat":  "4900123456"}', 'utf8');
    const jsonUpload = await route(ctx('POST', '/api/uploads', {
        cookie,
        headers: {
            'x-filename': 'company.json',
            'content-type': 'application/octet-stream',
            'x-content-type': 'application/json'
        },
        body: jsonBytes
    }), db);
    assert.equal(jsonUpload.status, 201);
    assert.equal(payload(jsonUpload).upload.contentType, 'application/json');
    const jsonBack = await route(ctx('GET',
        '/api/uploads/' + payload(jsonUpload).upload.id, { cookie }), db);
    assert.equal(jsonBack.body.toString('utf8'), jsonBytes.toString('utf8'),
        'whitespace preserved, no re-encoding');
});

test('the daily job needs the secret and purges expired data', async () => {
    const noAuth = await route(ctx('GET', '/api/cron/daily'), db);
    assert.equal(noAuth.status, 401);
    const wrong = await route(ctx('GET', '/api/cron/daily', {
        headers: { authorization: 'Bearer nope' }
    }), db);
    assert.equal(wrong.status, 401);

    const cookie = await makeAccount('cron@example.com', PASSWORD);
    const file = await route(ctx('POST', '/api/uploads', {
        cookie,
        headers: { 'x-filename': 'old.txt', 'x-expires-days': '1' },
        body: Buffer.from('old')
    }), db);
    const uploadId = payload(file).upload.id;
    assert.ok(payload(file).upload.expiresAt, 'expiry stored when asked for');

    await db.query("update uploads set expires_at = now() - interval '1 day' where id = $1",
        [uploadId]);
    await db.query("update sessions set expires_at = now() - interval '10 days'");

    const res = await route(ctx('GET', '/api/cron/daily', {
        headers: { authorization: 'Bearer test-cron-secret' }
    }), db);
    assert.equal(res.status, 200);
    const data = payload(res);
    assert.equal(data.ok, true);
    assert.ok(data.results.uploads >= 1, 'expired upload purged');
    assert.ok(data.results.sessions >= 1, 'old sessions purged');

    const me = await route(ctx('GET', '/api/auth/me', { cookie }), db);
    assert.equal(me.status, 401, 'the purged session no longer works');

    const runs = await db.query("select count(*)::int as n from job_runs where job = 'daily'");
    assert.equal(runs.rows[0].n, 1, 'the run is logged for the ops view');
});

test('changing the password signs other devices out and nothing else', async () => {
    const first = await makeAccount('change@example.com', PASSWORD);
    const login = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'change@example.com', password: PASSWORD }
    }), db);
    const second = sessionFrom(login);
    assert.ok(second.length > 40);

    const wrongCurrent = await route(ctx('POST', '/api/account/password', {
        cookie: first,
        body: { currentPassword: 'nope nope nope', newPassword: 'another good password' }
    }), db);
    assert.equal(wrongCurrent.status, 403);
    assert.equal(payload(wrongCurrent).error, 'wrong_password');

    const changed = await route(ctx('POST', '/api/account/password', {
        cookie: first,
        body: { currentPassword: PASSWORD, newPassword: 'another good password' }
    }), db);
    assert.equal(changed.status, 200);

    const kept = await route(ctx('GET', '/api/auth/me', { cookie: first }), db);
    assert.equal(kept.status, 200, 'the device that changed it stays signed in');
    const revoked = await route(ctx('GET', '/api/auth/me', { cookie: second }), db);
    assert.equal(revoked.status, 401, 'the other device was signed out');

    const oldLogin = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'change@example.com', password: PASSWORD }
    }), db);
    assert.equal(oldLogin.status, 401);
    const newLogin = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'change@example.com', password: 'another good password' }
    }), db);
    assert.equal(newLogin.status, 200);
});

test('a reset link sets a new password, once', async () => {
    await makeAccount('reset@example.com', PASSWORD);
    const forgot = await route(ctx('POST', '/api/auth/forgot', {
        body: { email: 'reset@example.com' }
    }), db);
    assert.equal(forgot.status, 202);
    const resetUrl = payload(forgot).resetUrl;
    assert.ok(resetUrl, 'the link is exposed in dev instead of emailed');
    const token = new URL(resetUrl).searchParams.get('reset');

    const unknown = await route(ctx('POST', '/api/auth/forgot', {
        body: { email: 'ghost@example.com' }
    }), db);
    assert.equal(unknown.status, 202, 'unknown addresses get the same answer');
    assert.equal(payload(unknown).resetUrl, undefined);

    const reset = await route(ctx('POST', '/api/auth/reset', {
        body: { token, password: 'brand new pass phrase' }
    }), db);
    assert.equal(reset.status, 200);

    const reuse = await route(ctx('POST', '/api/auth/reset', {
        body: { token, password: 'brand new pass phrase' }
    }), db);
    assert.equal(reuse.status, 400, 'the token cannot be used twice');

    const oldLogin = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'reset@example.com', password: PASSWORD }
    }), db);
    assert.equal(oldLogin.status, 401);
    const newLogin = await route(ctx('POST', '/api/auth/login', {
        body: { email: 'reset@example.com', password: 'brand new pass phrase' }
    }), db);
    assert.equal(newLogin.status, 200);
});

test('a signup without a mailer fails loudly instead of creating a dead account', async () => {
    const savedTransport = process.env.MAIL_TRANSPORT;
    const savedExpose = process.env.AUTH_EXPOSE_LINKS;
    delete process.env.MAIL_TRANSPORT;
    delete process.env.AUTH_EXPOSE_LINKS;

    const res = await route(ctx('POST', '/api/auth/signup', {
        body: { email: 'nomailer@example.com', password: PASSWORD }
    }), db);
    assert.equal(res.status, 503);
    assert.equal(payload(res).error, 'mailer_not_configured');

    const count = await db.query('select count(*)::int as n from users where email = $1',
        ['nomailer@example.com']);
    assert.equal(count.rows[0].n, 0, 'nothing half-created');

    process.env.MAIL_TRANSPORT = savedTransport;
    process.env.AUTH_EXPOSE_LINKS = savedExpose;
});

test('agent runs are audited through a token-guarded endpoint', async () => {
    const correlationId = '11111111-2222-4333-8444-555555555555';
    const payloadBody = {
        correlation_id: correlationId,
        runs: [
            {
                correlation_id: correlationId, task_id: 'task-1', worker: 'onboard',
                status: 'completed', summary: 'Construction: roadmap of 84 documents',
                evidence: { industry: 'Construction', roadmap_size: 84 },
                tokens_in: 120, tokens_out: 40, cost_estimate: 0.00012
            },
            {
                correlation_id: correlationId, task_id: 'task-2', worker: 'ceo',
                status: 'needs_human', summary: 'Escalated: conflicting classifications',
                evidence: { conflicts: ['conflicting classifications: Construction (onboard)'] }
            }
        ]
    };
    const auth = { authorization: 'Bearer test-audit-token' };

    const unauth = await route(ctx('POST', '/api/internal/agent-runs', {
        body: payloadBody
    }), db);
    assert.equal(unauth.status, 401, 'audit endpoint is closed without the token');

    const bad = await route(ctx('POST', '/api/internal/agent-runs', {
        headers: auth,
        body: {
            correlation_id: correlationId,
            runs: [{ correlation_id: correlationId, worker: 'onboard', status: 'weird' }]
        }
    }), db);
    assert.equal(bad.status, 400);
    assert.equal(payload(bad).error, 'invalid_run');

    const ok = await route(ctx('POST', '/api/internal/agent-runs', {
        headers: auth, body: payloadBody
    }), db);
    assert.equal(ok.status, 201);
    assert.equal(payload(ok).inserted, 2);

    const list = await route(ctx('GET',
        '/api/internal/agent-runs?correlation_id=' + correlationId, { headers: auth }), db);
    assert.equal(list.status, 200);
    const runs = payload(list).runs;
    assert.equal(runs.length, 2);
    assert.equal(runs[0].worker, 'ceo', 'newest first');
    assert.equal(runs[0].status, 'needs_human');
    const onboard = runs.find(function (run) { return run.worker === 'onboard'; });
    assert.deepEqual(onboard.evidence, { industry: 'Construction', roadmap_size: 84 });
    assert.equal(onboard.tokensIn, 120);
    assert.equal(onboard.costEstimate, 0.00012);
});

test('OPTIONS advertises the methods and HEAD sends no body', async () => {
    const options = await route(ctx('OPTIONS', '/api/orders'), db);
    assert.equal(options.status, 204);
    assert.match(options.headers.allow, /GET/);
    assert.match(options.headers.allow, /POST/);

    const head = await route(ctx('HEAD', '/api/health'), db);
    assert.equal(head.status, 200);
    assert.equal(head.body, null);
});
