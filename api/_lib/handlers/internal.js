'use strict';
/**
 * Internal API for the orchestration layer: the `agent_runs` audit trail.
 *
 * Called by the CEO service (orchestration/audit.py) over HTTP so that only the
 * Node API ever talks to Postgres. Guarded by AUDIT_TOKEN (bearer): without the
 * env var the endpoint is disabled rather than open, and a wrong token is a 401.
 */
const crypto = require('node:crypto');
const http = require('../http');

const STATUSES = ['completed', 'failed', 'needs_human'];
const MAX_ROWS = 100;
const COLUMNS = ['correlation_id', 'task_id', 'worker', 'status', 'summary',
    'evidence', 'tokens_in', 'tokens_out', 'cost_estimate', 'error'];

function requireToken(ctx) {
    const expected = String(process.env.AUDIT_TOKEN || '');
    if (!expected) {
        throw new http.HttpError(503, 'audit_not_configured',
            'Set AUDIT_TOKEN to accept agent runs.');
    }
    const given = String((ctx.headers || {}).authorization || '');
    const wanted = Buffer.from('Bearer ' + expected);
    const actual = Buffer.from(given);
    if (wanted.length !== actual.length || !crypto.timingSafeEqual(wanted, actual)) {
        throw new http.HttpError(401, 'unauthorized', 'Audit credentials are wrong.');
    }
}

function toInt(value, max) {
    const number = Number(value || 0);
    if (!Number.isFinite(number) || number < 0) {
        throw new http.HttpError(400, 'invalid_run', 'Token counts must be >= 0.');
    }
    return Math.min(Math.trunc(number), max);
}

function normalise(run) {
    if (!run || typeof run !== 'object') {
        throw new http.HttpError(400, 'invalid_run', 'Each run must be an object.');
    }
    const correlationId = String(run.correlation_id || '').trim();
    const worker = String(run.worker || '').trim();
    const status = String(run.status || '').trim();
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(correlationId)) {
        throw new http.HttpError(400, 'invalid_run', 'correlation_id must be a uuid.');
    }
    if (!worker || worker.length > 64) {
        throw new http.HttpError(400, 'invalid_run', 'worker is required (max 64 chars).');
    }
    if (STATUSES.indexOf(status) === -1) {
        throw new http.HttpError(400, 'invalid_run',
            'status must be one of: ' + STATUSES.join(', ') + '.');
    }
    return [
        correlationId,
        run.task_id ? String(run.task_id).slice(0, 200) : null,
        worker,
        status,
        run.summary ? String(run.summary).slice(0, 2000) : null,
        run.evidence === undefined || run.evidence === null
            ? null : JSON.stringify(run.evidence),
        toInt(run.tokens_in, 10000000),
        toInt(run.tokens_out, 10000000),
        Math.min(Number(run.cost_estimate || 0) || 0, 1000000),
        run.error ? String(run.error).slice(0, 2000) : null
    ];
}

async function create(ctx, db) {
    requireToken(ctx);
    const body = http.parseJson(ctx);
    const runs = Array.isArray(body.runs) ? body.runs : (body.worker ? [body] : []);
    if (!runs.length) {
        throw new http.HttpError(400, 'no_runs', 'Send { runs: [...] } or a single run.');
    }
    if (runs.length > MAX_ROWS) {
        throw new http.HttpError(413, 'too_many_runs', 'At most ' + MAX_ROWS + ' runs per call.');
    }

    const values = [];
    const params = [];
    const casts = ['', '', '', '', '', '::jsonb', '', '', '', ''];
    runs.forEach(function (run, index) {
        const row = normalise(run);
        const base = index * COLUMNS.length;
        values.push('(' + row.map(function (_, offset) {
            return '$' + (base + offset + 1) + casts[offset];
        }).join(', ') + ')');
        params.push.apply(params, row);
    });

    const result = await db.query(
        'insert into agent_runs (' + COLUMNS.join(', ') + ') values ' +
        values.join(', ') + ' returning id', params);

    return http.json(201, { ok: true, inserted: result.rows.length });
}

async function list(ctx, db) {
    requireToken(ctx);
    const correlationId = String((ctx.query || {}).correlation_id || '').trim();
    const worker = String((ctx.query || {}).worker || '').trim();
    const params = [];
    const where = [];
    if (correlationId) {
        params.push(correlationId);
        where.push('correlation_id = $' + params.length);
    }
    if (worker) {
        params.push(worker);
        where.push('worker = $' + params.length);
    }
    const result = await db.query(
        'select id, correlation_id, task_id, worker, status, summary, evidence, ' +
        'tokens_in, tokens_out, cost_estimate, error, created_at ' +
        'from agent_runs ' + (where.length ? 'where ' + where.join(' and ') : '') +
        ' order by id desc limit 200', params);

    return http.json(200, {
        runs: result.rows.map(function (row) {
            return {
                id: Number(row.id),
                correlationId: row.correlation_id,
                taskId: row.task_id,
                worker: row.worker,
                status: row.status,
                summary: row.summary,
                evidence: row.evidence,
                tokensIn: Number(row.tokens_in),
                tokensOut: Number(row.tokens_out),
                costEstimate: Number(row.cost_estimate),
                error: row.error,
                createdAt: row.created_at
            };
        })
    });
}

module.exports = { create, list, MAX_ROWS };
