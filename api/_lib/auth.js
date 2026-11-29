'use strict';
/**
 * Password hashing, sessions and login throttling.
 *
 * Passwords: scrypt from node:crypto (no native module, no dependency).
 * Sessions: random 32-byte token in an HttpOnly cookie; only its SHA-256
 *           is stored, so a database leak cannot be replayed as a login.
 */
const crypto = require('node:crypto');
const http = require('./http');

const SESSION_COOKIE = 'nl_session';
const DEFAULT_SESSION_DAYS = 30;

const SCRYPT = { N: 16384, r: 8, p: 1, keylen: 64, maxmem: 64 * 1024 * 1024 };

const MIN_PASSWORD = 10;
const MAX_PASSWORD = 200;

/** Short list of the passwords that show up in every credential dump. */
const COMMON_PASSWORDS = new Set([
    'password123', 'password1234', '1234567890', 'qwertyuiop',
    'letmein12345', 'welcome12345', 'admin1234567', 'iloveyou1234',
    'passw0rd1234', 'changeme1234', 'neonlegacies', 'neonlegacies1'
]);

function normalizeEmail(email) {
    return String(email === null || email === undefined ? '' : email)
        .trim().toLowerCase();
}

function assertEmail(email) {
    if (!email || email.length > 254 ||
        !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
        throw new http.HttpError(400, 'invalid_email',
            'Enter a valid email address.');
    }
}

function assertPassword(password, email) {
    const value = String(password === null || password === undefined ? '' : password);
    if (value.length < MIN_PASSWORD) {
        throw new http.HttpError(400, 'weak_password',
            'Use at least ' + MIN_PASSWORD + ' characters.');
    }
    if (value.length > MAX_PASSWORD) {
        throw new http.HttpError(400, 'weak_password',
            'Use at most ' + MAX_PASSWORD + ' characters.');
    }
    if (COMMON_PASSWORDS.has(value.toLowerCase())) {
        throw new http.HttpError(400, 'weak_password',
            'That password is too common. Choose something unique.');
    }
    const local = String(email || '').split('@')[0];
    if (local && local.length > 2 && value.toLowerCase().indexOf(local) !== -1) {
        throw new http.HttpError(400, 'weak_password',
            'Do not use your email address inside the password.');
    }
}

function scrypt(password, salt, params) {
    return new Promise(function (resolve, reject) {
        crypto.scrypt(String(password), salt, params.keylen, {
            N: params.N, r: params.r, p: params.p, maxmem: SCRYPT.maxmem
        }, function (err, key) {
            if (err) { reject(err); } else { resolve(key); }
        });
    });
}

async function hashPassword(password) {
    const salt = crypto.randomBytes(16);
    const key = await scrypt(password, salt, SCRYPT);
    return ['scrypt', SCRYPT.N, SCRYPT.r, SCRYPT.p,
        salt.toString('base64'), key.toString('base64')].join('$');
}

async function verifyPassword(password, stored) {
    const parts = String(stored || '').split('$');
    if (parts.length !== 6 || parts[0] !== 'scrypt') { return false; }
    const expected = Buffer.from(parts[5], 'base64');
    const params = {
        N: Number(parts[1]), r: Number(parts[2]), p: Number(parts[3]),
        keylen: expected.length || SCRYPT.keylen
    };
    if (!Number.isInteger(params.N) || !Number.isInteger(params.r) ||
        !Number.isInteger(params.p) || params.keylen < 16) {
        return false;
    }
    const key = await scrypt(password, Buffer.from(parts[4], 'base64'), params);
    return key.length === expected.length && crypto.timingSafeEqual(key, expected);
}

/**
 * Spend the same time on an unknown email as on a wrong password, so the
 * response time does not reveal which accounts exist.
 */
let burnHash = null;
async function burnPasswordCheck(password) {
    if (!burnHash) { burnHash = await hashPassword('burned-check-value'); }
    await verifyPassword(password, burnHash);
}

function newToken() {
    return crypto.randomBytes(32).toString('base64url');
}

function hashToken(token) {
    return crypto.createHash('sha256').update(String(token)).digest('hex');
}

function ttlSeconds() {
    const days = Number(process.env.AUTH_SESSION_DAYS || DEFAULT_SESSION_DAYS);
    return Math.max(1, Math.min(365, days)) * 86400;
}

function parseCookies(header) {
    const out = {};
    String(header || '').split(';').forEach(function (part) {
        const idx = part.indexOf('=');
        if (idx < 1) { return; }
        const name = part.slice(0, idx).trim();
        if (!name) { return; }
        const value = part.slice(idx + 1).trim();
        try { out[name] = decodeURIComponent(value); }
        catch (err) { out[name] = value; }
    });
    return out;
}

/** Is this request already https? (Cloudflare terminates TLS in front.) */
function isHttps(ctx) {
    if (String(process.env.APP_URL || '').indexOf('https://') === 0) { return true; }
    const headers = ctx.headers || {};
    const proto = String(headers['x-forwarded-proto'] || '')
        .split(',')[0].trim().toLowerCase();
    if (proto === 'https') { return true; }
    return /"scheme"\s*:\s*"https"/i.test(String(headers['cf-visitor'] || ''));
}

function sessionCookie(ctx, token, maxAgeSeconds) {
    const bits = [
        SESSION_COOKIE + '=' + encodeURIComponent(token),
        'Path=/',
        'HttpOnly',
        'SameSite=Lax',
        'Max-Age=' + String(maxAgeSeconds || ttlSeconds())
    ];
    if (isHttps(ctx)) { bits.push('Secure'); }
    return bits.join('; ');
}

function clearSessionCookie(ctx) {
    const bits = [
        SESSION_COOKIE + '=', 'Path=/', 'HttpOnly', 'SameSite=Lax', 'Max-Age=0'
    ];
    if (isHttps(ctx)) { bits.push('Secure'); }
    return bits.join('; ');
}

function publicUser(row) {
    return {
        id: row.id,
        email: row.email,
        fullName: row.full_name || null,
        role: row.role || 'member',
        emailVerified: Boolean(row.email_verified),
        createdAt: row.created_at,
        lastLoginAt: row.last_login_at || null
    };
}

async function createSession(db, userId, ctx, ttlDaysOverride) {
    const token = newToken();
    const seconds = ttlDaysOverride ? ttlDaysOverride * 86400 : ttlSeconds();
    const expiresAt = new Date(Date.now() + seconds * 1000);
    const headers = ctx.headers || {};
    await db.query(
        `insert into sessions (user_id, token_hash, expires_at, ip, user_agent)
         values ($1, $2, $3, $4, $5)`,
        [userId, hashToken(token), expiresAt, http.requestIp(ctx),
            String(headers['user-agent'] || '').slice(0, 300)]
    );
    return { token: token, expiresAt: expiresAt, maxAge: seconds };
}

const SESSION_SELECT = `
    select s.id as session_id, s.expires_at,
           u.id, u.email, u.full_name, u.role, u.email_verified,
           u.created_at, u.last_login_at
      from sessions s
      join users u on u.id = s.user_id
     where s.token_hash = $1
       and s.revoked_at is null
       and s.expires_at > now()
       and u.disabled = false`;

function cookieToken(ctx) {
    return parseCookies((ctx.headers || {}).cookie)[SESSION_COOKIE] || '';
}

async function readSession(db, ctx) {
    const token = cookieToken(ctx);
    if (!token) { return null; }
    const result = await db.query(SESSION_SELECT, [hashToken(token)]);
    if (!result.rows.length) { return null; }
    const row = result.rows[0];
    return {
        sessionId: row.session_id,
        expiresAt: row.expires_at,
        user: publicUser(row),
        token: token
    };
}

async function requireUser(db, ctx) {
    const session = await readSession(db, ctx);
    if (!session) {
        throw new http.HttpError(401, 'not_signed_in', 'Sign in to continue.');
    }
    return session;
}

async function revokeCurrentSession(db, ctx) {
    const token = cookieToken(ctx);
    if (!token) { return false; }
    await db.query(
        'update sessions set revoked_at = now() where token_hash = $1 and revoked_at is null',
        [hashToken(token)]
    );
    return true;
}

/** After a password change only the session that changed it survives. */
async function revokeOtherSessions(db, userId, keepToken) {
    await db.query(
        `update sessions set revoked_at = now()
          where user_id = $1 and revoked_at is null and token_hash <> $2`,
        [userId, hashToken(keepToken || '')]
    );
}

const LOCKOUT_MINUTES = Math.max(1, Number(process.env.AUTH_LOCKOUT_MINUTES || 15));
const MAX_EMAIL_FAILURES = Math.max(1, Number(process.env.AUTH_MAX_FAILURES_PER_EMAIL || 8));
const MAX_IP_FAILURES = Math.max(1, Number(process.env.AUTH_MAX_FAILURES_PER_IP || 30));

/**
 * Serverless has no memory between requests, so the throttle counter lives in
 * Postgres: N failures for this email (or this IP) inside the window = locked.
 */
async function assertNotLocked(db, email, ip) {
    const result = await db.query(
        `select
            count(*) filter (where email = $1) as email_failures,
            count(*) filter (where ip = $2) as ip_failures
           from login_attempts
          where ok = false
            and created_at > now() - ($3::text || ' minutes')::interval
            and (email = $1 or ip = $2)`,
        [email, ip, String(LOCKOUT_MINUTES)]
    );
    const row = result.rows[0] || {};
    if (Number(row.email_failures || 0) >= MAX_EMAIL_FAILURES ||
        Number(row.ip_failures || 0) >= MAX_IP_FAILURES) {
        throw new http.HttpError(429, 'too_many_attempts',
            'Too many sign-in attempts. Try again in ' + LOCKOUT_MINUTES + ' minutes.',
            { 'retry-after': String(LOCKOUT_MINUTES * 60) });
    }
}

async function recordAttempt(db, email, ip, ok) {
    await db.query(
        'insert into login_attempts (email, ip, ok) values ($1, $2, $3)',
        [email, ip, Boolean(ok)]
    );
}

module.exports = {
    SESSION_COOKIE,
    MIN_PASSWORD,
    MAX_PASSWORD,
    LOCKOUT_MINUTES,
    normalizeEmail,
    assertEmail,
    assertPassword,
    hashPassword,
    verifyPassword,
    burnPasswordCheck,
    newToken,
    hashToken,
    ttlSeconds,
    parseCookies,
    isHttps,
    sessionCookie,
    clearSessionCookie,
    createSession,
    publicUser,
    readSession,
    requireUser,
    revokeCurrentSession,
    revokeOtherSessions,
    assertNotLocked,
    recordAttempt
};
