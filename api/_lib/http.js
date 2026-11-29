'use strict';
/**
 * Small HTTP toolkit shared by the Vercel function, the dev server and tests.
 *
 * Every handler takes one `ctx` object and returns
 * `{ status, headers, body }` - no framework, nothing to upgrade.
 */

/** JSON bodies are small; uploads are the only big one (4 MB, see uploads.js). */
const MAX_JSON_BYTES = 64 * 1024;

class HttpError extends Error {
    constructor(status, code, message, extra) {
        super(message || code);
        this.name = 'HttpError';
        this.status = status;
        this.code = code;
        if (extra) { this.extra = extra; }
    }
}

function isParsedBody(value) {
    return value !== null && typeof value === 'object' &&
        !Array.isArray(value) && !Buffer.isBuffer(value) &&
        !(value instanceof Uint8Array);
}

/** Normalise whatever the adapter handed us into a Buffer. */
function asBuffer(body) {
    if (body === null || body === undefined) { return Buffer.alloc(0); }
    if (Buffer.isBuffer(body)) { return body; }
    if (body instanceof Uint8Array) { return Buffer.from(body); }
    if (typeof body === 'string') { return Buffer.from(body, 'utf8'); }
    return Buffer.from(JSON.stringify(body), 'utf8');
}

/** Parse and size-check a JSON request body. */
function parseJson(ctx, options) {
    const empty = options && options.empty ? null : {};
    if (isParsedBody(ctx.body)) {
        // Vercel parses application/json (and urlencoded) before the function runs.
        return ctx.body;
    }
    const raw = asBuffer(ctx.body);
    if (raw.length === 0) {
        if (empty !== null) { return empty; }
        throw new HttpError(400, 'empty_body', 'A JSON body is required.');
    }
    if (raw.length > MAX_JSON_BYTES) {
        throw new HttpError(413, 'body_too_large', 'The request body is too large.');
    }
    let parsed;
    try {
        parsed = JSON.parse(raw.toString('utf8'));
    } catch (err) {
        throw new HttpError(400, 'invalid_json', 'The request body is not valid JSON.');
    }
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new HttpError(400, 'invalid_json', 'The request body must be a JSON object.');
    }
    return parsed;
}

function json(status, data, headers) {
    return {
        status: status,
        headers: Object.assign({
            'content-type': 'application/json; charset=utf-8'
        }, headers || {}),
        body: JSON.stringify(data)
    };
}

function redirect(location, status, headers) {
    return {
        status: status || 303,
        headers: Object.assign({ location: location }, headers || {}),
        body: null
    };
}

function noContent(headers) {
    return { status: 204, headers: headers || {}, body: null };
}

/** Cloudflare first, then any proxy, then the socket (dev server). */
function requestIp(ctx) {
    const headers = ctx.headers || {};
    const cf = String(headers['cf-connecting-ip'] || '').trim();
    if (cf) { return cf; }
    const forwarded = String(headers['x-forwarded-for'] || '')
        .split(',')[0].trim();
    if (forwarded) { return forwarded; }
    return String(ctx.ip || '').slice(0, 100);
}

module.exports = {
    MAX_JSON_BYTES,
    HttpError,
    asBuffer,
    isParsedBody,
    parseJson,
    json,
    redirect,
    noContent,
    requestIp
};
