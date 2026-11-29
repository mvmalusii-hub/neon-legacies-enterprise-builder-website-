'use strict';
/**
 * Vercel catch-all function: /api/* -> api/_lib/app.js
 *
 * Vercel parses application/json before the function runs, so `req.body`
 * is already an object for the JSON routes; for uploads we send
 * application/octet-stream and receive a Buffer. Both are normalised in
 * http.asBuffer().
 */
const { route } = require('./_lib/app');
const http = require('./_lib/http');

const MAX_FUNCTION_BODY = 6 * 1024 * 1024;

async function readBody(req) {
    if (req.body !== undefined) { return http.asBuffer(req.body); }
    const chunks = [];
    let size = 0;
    for await (const chunk of req) {
        size += chunk.length;
        if (size > MAX_FUNCTION_BODY) {
            const err = new Error('request body too large');
            err.code = 'BODY_TOO_LARGE';
            throw err;
        }
        chunks.push(chunk);
    }
    return Buffer.concat(chunks);
}

module.exports = async function handler(req, res) {
    const headers = req.headers || {};
    const host = headers.host || 'localhost';
    const url = new URL(req.url || '/', 'http://' + host);

    let body;
    try {
        body = await readBody(req);
    } catch (err) {
        res.statusCode = 413;
        res.setHeader('content-type', 'application/json; charset=utf-8');
        res.end(JSON.stringify({
            ok: false,
            error: 'body_too_large',
            message: 'The request body is too large.'
        }));
        return;
    }

    const result = await route({
        method: req.method,
        path: url.pathname,
        query: Object.fromEntries(url.searchParams.entries()),
        headers: headers,
        body: body,
        ip: String(headers['cf-connecting-ip'] ||
            (headers['x-forwarded-for'] || '').split(',')[0].trim() ||
            (req.socket && req.socket.remoteAddress) || '')
    });

    res.statusCode = result.status;
    Object.keys(result.headers || {}).forEach(function (name) {
        const value = result.headers[name];
        if (value !== undefined && value !== null) { res.setHeader(name, value); }
    });

    if (result.body === null || result.body === undefined) {
        res.end();
        return;
    }
    res.end(result.body);
};
