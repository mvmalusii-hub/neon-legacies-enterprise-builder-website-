#!/usr/bin/env node
/**
 * Local development server: the static site + the real API on real Postgres
 * semantics (PGlite - a full Postgres build compiled to WebAssembly).
 *
 *   npm run dev        ->  http://localhost:8000
 *
 * The API code under api/ is exactly what Vercel runs; PGlite only replaces
 * the database. Data lives in .data/pglite (gitignored) - delete that folder
 * to start from an empty database.
 */
import http from 'node:http';
import { mkdir, readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { route } = require('../api/_lib/app.js');

const ROOT = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const PORT = Number(process.env.PORT || 8000);
const DATA_DIR = process.env.PGLITE_DATA_DIR || path.join(ROOT, '.data', 'pglite');
const USE_NEON = process.env.USE_NEON === '1';

process.env.APP_URL = process.env.APP_URL || ('http://localhost:' + PORT);
process.env.AUTH_REQUIRE_VERIFIED_EMAIL =
    process.env.AUTH_REQUIRE_VERIFIED_EMAIL || 'false';
process.env.MAIL_TRANSPORT = process.env.MAIL_TRANSPORT || 'console';

let db;
let databaseLabel;
if (USE_NEON) {
    // Run the real app against the real branch: the WebSocket driver works
    // from networks that cannot open 5432 (the deployed app still uses pg).
    if (!process.env.DATABASE_URL) {
        console.error('USE_NEON=1 needs DATABASE_URL (or `neon env pull`).');
        process.exit(1);
    }
    const { Pool } = await import('@neondatabase/serverless');
    const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
    const tables = await pool.query(
        `select count(*)::int as n from information_schema.tables
          where table_schema = current_schema() and table_type = 'BASE TABLE'`);
    if (!tables.rows[0].n) {
        console.warn('Warning: the branch has no tables. Run `npm run db:migrate`.');
    }
    db = { query: (text, params) => pool.query(text, params) };
    databaseLabel = 'Neon branch over WebSocket (' + new URL(process.env.DATABASE_URL).host + ')';
} else {
    const { PGlite } = await import('@electric-sql/pglite');
    await mkdir(DATA_DIR, { recursive: true });
    const pg = new PGlite(DATA_DIR);
    await pg.waitReady;
    await pg.exec(await readFile(path.join(ROOT, 'db', 'schema.sql'), 'utf8'));
    db = { query: (text, params) => pg.query(text, params) };
    databaseLabel = 'PGlite at ' + DATA_DIR;
}

const TYPES = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.mjs': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.webmanifest': 'application/manifest+json',
    '.xml': 'application/xml; charset=utf-8',
    '.txt': 'text/plain; charset=utf-8',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.ico': 'image/x-icon',
    '.pdf': 'application/pdf',
    '.woff': 'font/woff',
    '.woff2': 'font/woff2'
};

const DENY = [
    /^\.git/, /^\.cline-home/, /^\.data/, /^node_modules(\/|$)/,
    /^api(\/|$)/, /^db(\/|$)/, /^scripts(\/|$)/, /^tests(\/|$)/,
    /^docs(\/|$)/, /^ceo(\/|$)/, /^neon_agents(\/|$)/, /^public(\/|$)/,
    /^(package(-lock)?\.json|vercel\.json|README\.md|WEBSITE_TEST_REPORT\.md)$/
];

function resolveStatic(pathname) {
    let relative;
    try {
        relative = decodeURIComponent(pathname);
    } catch (err) {
        return null;
    }
    relative = relative.replace(/^\/+/, '') || 'index.html';
    if (DENY.some(function (pattern) { return pattern.test(relative); })) {
        return null;
    }
    const absolute = path.resolve(ROOT, relative);
    if (absolute !== ROOT && !absolute.startsWith(ROOT + path.sep)) {
        return null;
    }
    return absolute;
}

async function readBody(req) {
    const chunks = [];
    let size = 0;
    for await (const chunk of req) {
        size += chunk.length;
        if (size > 6 * 1024 * 1024) { break; }
        chunks.push(chunk);
    }
    return Buffer.concat(chunks);
}

function notFound(res) {
    res.statusCode = 404;
    res.setHeader('content-type', 'text/html; charset=utf-8');
    res.end('<!DOCTYPE html><html><body><h1>404</h1>' +
        '<p>Not found. <a href="/">Home</a></p></body></html>');
}

const server = http.createServer(async (req, res) => {
    const url = new URL(req.url || '/', 'http://' + (req.headers.host || 'localhost'));

    if (url.pathname === '/api' || url.pathname.indexOf('/api/') === 0) {
        const result = await route({
            method: req.method,
            path: url.pathname,
            query: Object.fromEntries(url.searchParams.entries()),
            headers: req.headers,
            body: await readBody(req),
            ip: (req.socket && req.socket.remoteAddress) || ''
        }, db);
        res.statusCode = result.status;
        Object.keys(result.headers || {}).forEach(function (name) {
            const value = result.headers[name];
            if (value !== undefined && value !== null) { res.setHeader(name, value); }
        });
        res.end(result.body === null || result.body === undefined
            ? undefined : result.body);
        return;
    }

    const absolute = resolveStatic(url.pathname);
    if (!absolute) { notFound(res); return; }

    try {
        const info = await stat(absolute);
        const file = info.isDirectory() ? path.join(absolute, 'index.html') : absolute;
        const body = await readFile(file);
        res.statusCode = 200;
        res.setHeader('content-type',
            TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream');
        res.setHeader('cache-control', 'no-store');
        res.end(body);
    } catch (err) {
        notFound(res);
    }
});

server.listen(PORT, function () {
    console.log('Neon Legacies dev server: http://localhost:' + PORT);
    console.log('Database: ' + databaseLabel);
    console.log('Email verification: ' +
        (process.env.AUTH_REQUIRE_VERIFIED_EMAIL === 'false'
            ? 'off (dev) - signup signs you straight in'
            : 'on - the link is returned in the JSON when AUTH_EXPOSE_LINKS=true'));
});
