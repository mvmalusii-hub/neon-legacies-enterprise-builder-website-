'use strict';
/**
 * The API router.
 *
 * One function serves every route, which keeps the Vercel surface to
 * `api/[...path].js`, makes the whole backend testable without a running
 * server, and means a new endpoint is one line in ROUTES.
 */
const http = require('./http');
const authHandlers = require('./handlers/auth');
const orderHandlers = require('./handlers/orders');
const uploadHandlers = require('./handlers/uploads');
const internalHandlers = require('./handlers/internal');
const jobHandlers = require('./handlers/jobs');

const UUID = '([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})';

const ROUTES = [
    { methods: ['GET'], pattern: /^\/api\/health$/, handler: health },
    { methods: ['POST'], pattern: /^\/api\/auth\/signup$/, handler: authHandlers.signup },
    { methods: ['POST'], pattern: /^\/api\/auth\/login$/, handler: authHandlers.login },
    { methods: ['POST'], pattern: /^\/api\/auth\/logout$/, handler: authHandlers.logout },
    { methods: ['GET'], pattern: /^\/api\/auth\/me$/, handler: authHandlers.me },
    { methods: ['GET'], pattern: /^\/api\/auth\/verify$/, handler: authHandlers.verify },
    { methods: ['POST'], pattern: /^\/api\/auth\/forgot$/, handler: authHandlers.forgot },
    { methods: ['POST'], pattern: /^\/api\/auth\/reset$/, handler: authHandlers.reset },
    { methods: ['POST'], pattern: /^\/api\/account\/password$/, handler: authHandlers.changePassword },
    { methods: ['GET'], pattern: /^\/api\/orders$/, handler: orderHandlers.list },
    { methods: ['POST'], pattern: /^\/api\/orders$/, handler: orderHandlers.create },
    { methods: ['PATCH'], pattern: new RegExp('^/api/orders/' + UUID + '$'), handler: orderHandlers.update },
    { methods: ['GET'], pattern: /^\/api\/uploads$/, handler: uploadHandlers.list },
    { methods: ['POST'], pattern: /^\/api\/uploads$/, handler: uploadHandlers.create },
    { methods: ['GET'], pattern: new RegExp('^/api/uploads/' + UUID + '$'), handler: uploadHandlers.download },
    { methods: ['DELETE'], pattern: new RegExp('^/api/uploads/' + UUID + '$'), handler: uploadHandlers.remove },
    { methods: ['POST'], pattern: /^\/api\/internal\/agent-runs$/, handler: internalHandlers.create },
    { methods: ['GET'], pattern: /^\/api\/internal\/agent-runs$/, handler: internalHandlers.list },
    { methods: ['GET', 'POST'], pattern: /^\/api\/cron\/daily$/, handler: jobHandlers.daily }
];

async function health(ctx, db) {
    await db.query('select 1 as ok');
    return http.json(200, {
        ok: true,
        service: 'neon-legacies-api',
        time: new Date().toISOString()
    });
}

function normalizePath(path) {
    let normalized = String(path || '/').split('?')[0].replace(/\/{2,}/g, '/');
    if (normalized.length > 1 && normalized.endsWith('/')) {
        normalized = normalized.slice(0, -1);
    }
    return normalized;
}

function matchRoute(method, path) {
    for (const route of ROUTES) {
        if (route.methods.indexOf(method) === -1) { continue; }
        const match = route.pattern.exec(path);
        if (match) { return { route: route, params: match.slice(1) }; }
    }
    return null;
}

function allowFor(path) {
    const allowed = [];
    ROUTES.forEach(function (route) {
        if (!route.pattern.test(path)) { return; }
        route.methods.forEach(function (method) {
            if (allowed.indexOf(method) === -1) { allowed.push(method); }
        });
    });
    if (allowed.length === 0) { return ''; }
    if (allowed.indexOf('GET') !== -1 && allowed.indexOf('HEAD') === -1) {
        allowed.push('HEAD');
    }
    return allowed.concat(['OPTIONS']).join(', ');
}

/**
 * Cookies are SameSite=Lax, which already stops a cross-site POST from
 * carrying the session; the Origin check is the second lock on the door.
 */
function assertSameOrigin(ctx) {
    const headers = ctx.headers || {};
    const header = headers.origin || headers.referer;
    if (!header) { return; } // curl, cron, server-to-server
    let origin;
    try {
        origin = new URL(String(header)).origin;
    } catch (err) {
        throw new http.HttpError(400, 'bad_origin', 'The Origin header is unreadable.');
    }
    const allowed = new Set();
    const appUrl = String(process.env.APP_URL || '');
    if (appUrl) {
        try { allowed.add(new URL(appUrl).origin); } catch (err) { /* ignore */ }
    }
    const host = String(headers.host || '').trim();
    if (host) {
        allowed.add('https://' + host);
        allowed.add('http://' + host);
    }
    if (!allowed.has(origin)) {
        throw new http.HttpError(403, 'bad_origin',
            'Cross-site requests are not allowed.');
    }
}

function errorResponse(err) {
    if (err instanceof http.HttpError) {
        return http.json(err.status,
            { ok: false, error: err.code, message: err.message },
            err.extra);
    }
    const code = err && err.code;
    if (code === '42P01' || /relation .* does not exist/i.test(String(err && err.message))) {
        return http.json(503, {
            ok: false,
            error: 'database_not_migrated',
            message: 'The database schema is missing. Run: npm run db:migrate'
        });
    }
    if (['ECONNREFUSED', 'ENOTFOUND', 'ETIMEDOUT', '28P01', '3D000'].indexOf(code) !== -1) {
        return http.json(503, {
            ok: false,
            error: 'database_unavailable',
            message: 'The database is not reachable right now.'
        });
    }
    console.error(JSON.stringify({
        level: 'error',
        msg: 'api error',
        error: String(err && err.message ? err.message : err),
        code: code || null
    }));
    return http.json(500, {
        ok: false,
        error: 'server_error',
        message: 'Something went wrong on our side. Please try again.'
    });
}

async function route(ctx, dbOverride) {
    const method = String(ctx.method || 'GET').toUpperCase();
    const effectiveMethod = method === 'HEAD' ? 'GET' : method;
    const path = normalizePath(ctx.path);
    const db = dbOverride || require('./db');

    let result;
    try {
        if (!path.startsWith('/api/')) {
            throw new http.HttpError(404, 'not_found', 'No such API route.');
        }
        if (method === 'OPTIONS') {
            result = http.noContent({ allow: allowFor(path) });
        } else {
            const match = matchRoute(effectiveMethod, path);
            if (!match) {
                result = http.json(404,
                    { ok: false, error: 'not_found', message: 'No such API route.' },
                    { allow: allowFor(path) });
            } else {
                if (effectiveMethod !== 'GET') { assertSameOrigin(ctx); }
                result = await match.route.handler(
                    Object.assign({}, ctx, { params: match.params }), db);
            }
        }
    } catch (err) {
        result = errorResponse(err);
    }

    result.headers = Object.assign({
        'cache-control': 'no-store',
        'x-content-type-options': 'nosniff',
        'referrer-policy': 'no-referrer',
        'x-frame-options': 'DENY'
    }, result.headers || {});

    if (method === 'HEAD') { result.body = null; }
    return result;
}

module.exports = { route, ROUTES, matchRoute, allowFor, errorResponse, normalizePath };
