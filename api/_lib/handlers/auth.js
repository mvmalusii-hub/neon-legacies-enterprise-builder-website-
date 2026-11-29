'use strict';
/**
 * Account endpoints: signup, login, logout, me, verify, forgot, reset,
 * change password.
 *
 * Everything is checked server-side. The static pages only ever *display*
 * what /api/auth/me returns - a member area is not protected by hiding HTML.
 */
const http = require('../http');
const auth = require('../auth');
const mail = require('../mail');

const VERIFY_HOURS = 24;
const RESET_MINUTES = 60;

function appUrl() {
    return String(process.env.APP_URL || 'http://localhost:8000').replace(/\/+$/, '');
}

function needsVerification() {
    return process.env.AUTH_REQUIRE_VERIFIED_EMAIL !== 'false';
}

/**
 * Return the verification / reset link in the JSON response instead of by
 * email. Only ever true in development or when explicitly switched on,
 * because the link is a bearer token.
 */
function exposeLinks() {
    if (process.env.AUTH_EXPOSE_LINKS === 'true') { return true; }
    return !mail.configured() && process.env.NODE_ENV !== 'production';
}

function adminEmails() {
    return String(process.env.ADMIN_EMAILS || '')
        .split(',').map(function (value) { return value.trim().toLowerCase(); })
        .filter(Boolean);
}

async function stats(db, userId) {
    const result = await db.query(
        `select
            (select count(*) from orders  where user_id = $1) as orders,
            (select count(*) from orders  where user_id = $1
                and status in ('pending', 'in_progress')) as open_orders,
            (select count(*) from uploads where user_id = $1) as uploads,
            (select coalesce(sum(byte_size), 0) from uploads where user_id = $1) as upload_bytes`,
        [userId]
    );
    const row = result.rows[0] || {};
    return {
        orders: Number(row.orders || 0),
        openOrders: Number(row.open_orders || 0),
        uploads: Number(row.uploads || 0),
        uploadBytes: Number(row.upload_bytes || 0)
    };
}

async function issueToken(db, userId, kind, unit, amount) {
    const token = auth.newToken();
    await db.query(
        `insert into email_tokens (user_id, kind, token_hash, expires_at)
         values ($1, $2, $3, now() + ($4::text || ' ' || $5)::interval)`,
        [userId, kind, auth.hashToken(token), String(amount), unit]
    );
    return token;
}

async function signup(ctx, db) {
    const body = http.parseJson(ctx);
    const email = auth.normalizeEmail(body.email);
    auth.assertEmail(email);
    auth.assertPassword(body.password, email);
    const fullName = body.fullName
        ? String(body.fullName).trim().slice(0, 120) || null
        : null;

    if (needsVerification() && !mail.configured()) {
        throw new http.HttpError(503, 'mailer_not_configured',
            'Email verification is not configured on this deployment. ' +
            'Set RESEND_API_KEY, or AUTH_REQUIRE_VERIFIED_EMAIL=false.');
    }

    const passwordHash = await auth.hashPassword(body.password);
    const role = adminEmails().indexOf(email) !== -1 ? 'admin' : 'member';
    let row;
    try {
        const result = await db.query(
            `insert into users (email, password_hash, full_name, role, email_verified)
             values ($1, $2, $3, $4, $5)
             returning id, email, full_name, role, email_verified, created_at, last_login_at`,
            [email, passwordHash, fullName, role, !needsVerification()]
        );
        row = result.rows[0];
    } catch (err) {
        if (err && (err.code === '23505' || /duplicate key/i.test(String(err.message)))) {
            throw new http.HttpError(409, 'email_taken',
                'That email already has an account. Sign in instead.');
        }
        throw err;
    }

    const payload = { user: auth.publicUser(row) };
    const headers = {};

    if (needsVerification()) {
        const token = await issueToken(db, row.id, 'verify', 'hours', VERIFY_HOURS);
        const link = appUrl() + '/api/auth/verify?token=' + encodeURIComponent(token);
        await mail.send({
            to: email,
            subject: 'Confirm your Neon Legacies account',
            text: 'Welcome to Neon Legacies Enterprise Builder.\n\n' +
                'Confirm this email address to activate your account:\n' + link +
                '\n\nThe link expires in ' + VERIFY_HOURS + ' hours.'
        });
        payload.verificationRequired = true;
        if (exposeLinks()) { payload.verifyUrl = link; }
    } else {
        const session = await auth.createSession(db, row.id, ctx);
        headers['set-cookie'] = auth.sessionCookie(ctx, session.token, session.maxAge);
        payload.session = { expiresAt: session.expiresAt };
    }

    return http.json(201, payload, headers);
}

async function login(ctx, db) {
    const body = http.parseJson(ctx);
    const email = auth.normalizeEmail(body.email);
    const ip = http.requestIp(ctx);
    auth.assertEmail(email);
    const password = String(body.password === null || body.password === undefined
        ? '' : body.password);
    if (!password) {
        throw new http.HttpError(400, 'missing_password', 'Enter your password.');
    }

    await auth.assertNotLocked(db, email, ip);

    const result = await db.query(
        `select id, email, password_hash, full_name, role, email_verified,
                disabled, created_at, last_login_at
           from users where lower(email) = $1 limit 1`, [email]);
    const row = result.rows[0];

    if (!row) {
        await auth.burnPasswordCheck(password);
        await auth.recordAttempt(db, email, ip, false);
        throw new http.HttpError(401, 'invalid_credentials',
            'Email or password is incorrect.');
    }
    const ok = await auth.verifyPassword(password, row.password_hash);
    if (!ok) {
        await auth.recordAttempt(db, email, ip, false);
        throw new http.HttpError(401, 'invalid_credentials',
            'Email or password is incorrect.');
    }
    if (row.disabled) {
        throw new http.HttpError(403, 'account_disabled', 'This account is disabled.');
    }
    if (needsVerification() && !row.email_verified) {
        throw new http.HttpError(403, 'email_not_verified',
            'Confirm your email address first - check your inbox for the link.');
    }

    await auth.recordAttempt(db, email, ip, true);
    await db.query('update users set last_login_at = now() where id = $1', [row.id]);
    const session = await auth.createSession(db, row.id, ctx);

    return http.json(200, {
        user: auth.publicUser(row),
        stats: await stats(db, row.id),
        session: { expiresAt: session.expiresAt }
    }, { 'set-cookie': auth.sessionCookie(ctx, session.token, session.maxAge) });
}

async function me(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    return http.json(200, {
        user: session.user,
        stats: await stats(db, session.user.id),
        session: { expiresAt: session.expiresAt }
    });
}

async function logout(ctx, db) {
    await auth.revokeCurrentSession(db, ctx);
    return http.json(200, { ok: true }, { 'set-cookie': auth.clearSessionCookie(ctx) });
}

/** GET /api/auth/verify?token=... - clicked from the email. */
async function verify(ctx, db) {
    const token = String((ctx.query || {}).token || '');
    if (!token) {
        throw new http.HttpError(400, 'missing_token', 'This link is incomplete.');
    }
    const result = await db.query(
        `select t.id, t.user_id
           from email_tokens t
           join users u on u.id = t.user_id
          where t.token_hash = $1
            and t.kind = 'verify'
            and t.used_at is null
            and t.expires_at > now()
            and u.disabled = false`, [auth.hashToken(token)]);
    if (!result.rows.length) {
        throw new http.HttpError(400, 'invalid_token',
            'This confirmation link has expired or was already used.');
    }
    const row = result.rows[0];
    await db.query('update users set email_verified = true where id = $1', [row.user_id]);
    await db.query('update email_tokens set used_at = now() where id = $1', [row.id]);
    const session = await auth.createSession(db, row.user_id, ctx);
    return http.redirect('/dashboard.html?verified=1', 303, {
        'set-cookie': auth.sessionCookie(ctx, session.token, session.maxAge)
    });
}

async function forgot(ctx, db) {
    const body = http.parseJson(ctx);
    const email = auth.normalizeEmail(body.email);
    // Always the same answer: whether an account exists is not public.
    const payload = { ok: true, message: 'If that address has an account, a reset link is on its way.' };
    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email) || !mail.configured()) {
        return http.json(202, payload);
    }
    const result = await db.query(
        'select id, email from users where lower(email) = $1 and disabled = false limit 1',
        [email]);
    const row = result.rows[0];
    if (!row) { return http.json(202, payload); }

    const token = await issueToken(db, row.id, 'reset', 'minutes', RESET_MINUTES);
    const link = appUrl() + '/dashboard.html?reset=' + encodeURIComponent(token);
    await mail.send({
        to: row.email,
        subject: 'Reset your Neon Legacies password',
        text: 'Someone asked to reset the password for this address.\n\n' +
            'Choose a new password here:\n' + link +
            '\n\nThe link expires in ' + RESET_MINUTES + ' minutes. ' +
            'If it was not you, ignore this email - the password stays the same.'
    });
    if (exposeLinks()) { payload.resetUrl = link; }
    return http.json(202, payload);
}

async function reset(ctx, db) {
    const body = http.parseJson(ctx);
    const token = String(body.token || '');
    if (!token) {
        throw new http.HttpError(400, 'missing_token', 'This link is incomplete.');
    }
    const result = await db.query(
        `select t.id, t.user_id, u.email
           from email_tokens t
           join users u on u.id = t.user_id
          where t.token_hash = $1
            and t.kind = 'reset'
            and t.used_at is null
            and t.expires_at > now()
            and u.disabled = false`, [auth.hashToken(token)]);
    if (!result.rows.length) {
        throw new http.HttpError(400, 'invalid_token',
            'This reset link has expired or was already used. Request a new one.');
    }
    const row = result.rows[0];
    auth.assertPassword(body.password, row.email);

    const hash = await auth.hashPassword(body.password);
    await db.query('update users set password_hash = $1 where id = $2', [hash, row.user_id]);
    await db.query('update email_tokens set used_at = now() where id = $1', [row.id]);
    await db.query(
        'update sessions set revoked_at = now() where user_id = $1 and revoked_at is null',
        [row.user_id]);
    return http.json(200, { ok: true, message: 'Password updated. Sign in with the new one.' });
}

async function changePassword(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const body = http.parseJson(ctx);
    const current = String(body.currentPassword === null || body.currentPassword === undefined
        ? '' : body.currentPassword);
    if (!current) {
        throw new http.HttpError(400, 'missing_password', 'Enter your current password.');
    }
    const result = await db.query('select password_hash from users where id = $1', [session.user.id]);
    const ok = await auth.verifyPassword(current, (result.rows[0] || {}).password_hash);
    if (!ok) {
        throw new http.HttpError(403, 'wrong_password', 'Your current password is incorrect.');
    }
    auth.assertPassword(body.newPassword, session.user.email);
    const hash = await auth.hashPassword(body.newPassword);
    await db.query('update users set password_hash = $1 where id = $2', [hash, session.user.id]);
    await auth.revokeOtherSessions(db, session.user.id, session.token);
    return http.json(200, { ok: true, message: 'Password changed. Other devices were signed out.' });
}

module.exports = { signup, login, me, logout, verify, forgot, reset, changePassword, stats };
