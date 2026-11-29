'use strict';
/**
 * Orders - the data the member dashboard reads.
 *
 * A member only ever sees their own rows; an admin (users.role = 'admin',
 * granted through ADMIN_EMAILS at signup) sees everything and may set any
 * status. Ownership is enforced in SQL, never in the browser.
 */
const crypto = require('node:crypto');
const http = require('../http');
const auth = require('../auth');

const STATUSES = ['pending', 'in_progress', 'completed', 'cancelled', 'stale'];
const MAX_AMOUNT_CENTS = 100000000; // R1 000 000.00

function clampInt(value, min, max, fallback) {
    const number = Number(value);
    if (!Number.isFinite(number)) { return fallback; }
    return Math.max(min, Math.min(max, Math.trunc(number)));
}

function toOrder(row) {
    const order = {
        id: row.id,
        reference: row.reference,
        service: row.service,
        status: row.status,
        amountCents: Number(row.amount_cents || 0),
        currency: row.currency || 'ZAR',
        details: row.details || {},
        createdAt: row.created_at,
        updatedAt: row.updated_at
    };
    if (row.email) { order.email = row.email; }
    return order;
}

function newReference() {
    const day = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    return 'NL-' + day + '-' + crypto.randomBytes(3).toString('hex').toUpperCase();
}

async function list(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const query = ctx.query || {};
    const status = String(query.status || '').trim();
    if (status && STATUSES.indexOf(status) === -1) {
        throw new http.HttpError(400, 'invalid_status', 'Unknown order status.');
    }
    const limit = clampInt(query.limit, 1, 100, 20);
    const offset = clampInt(query.offset, 0, 100000, 0);

    const isAdmin = session.user.role === 'admin';
    const params = [];
    const where = [];
    if (!isAdmin) {
        params.push(session.user.id);
        where.push('o.user_id = $' + params.length);
    }
    if (status) {
        params.push(status);
        where.push('o.status = $' + params.length);
    }
    const filter = where.length ? 'where ' + where.join(' and ') : '';

    const countParams = params.slice();
    const totalResult = await db.query(
        'select count(*)::int as total from orders o ' + filter, countParams);

    const listParams = params.slice();
    listParams.push(limit, offset);
    const result = await db.query(
        `select o.*, u.email
           from orders o
           join users u on u.id = o.user_id
           ${filter}
          order by o.created_at desc
          limit $${listParams.length - 1} offset $${listParams.length}`,
        listParams);

    const row = totalResult.rows[0] || {};
    return http.json(200, {
        orders: result.rows.map(toOrder),
        total: Number(row.total || 0),
        limit: limit,
        offset: offset,
        scope: isAdmin ? 'all' : 'own'
    });
}

async function create(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const body = http.parseJson(ctx);

    const service = String(body.service === null || body.service === undefined
        ? '' : body.service).trim();
    if (service.length < 2 || service.length > 80) {
        throw new http.HttpError(400, 'invalid_service',
            'Choose a service (2-80 characters).');
    }

    const amountCents = body.amountCents === undefined || body.amountCents === null
        ? 0 : Number(body.amountCents);
    if (!Number.isInteger(amountCents) || amountCents < 0 ||
        amountCents > MAX_AMOUNT_CENTS) {
        throw new http.HttpError(400, 'invalid_amount',
            'The amount must be whole cents between 0 and ' + MAX_AMOUNT_CENTS + '.');
    }

    const details = body.details && typeof body.details === 'object' &&
        !Array.isArray(body.details) ? body.details : {};
    const reference = newReference();

    const result = await db.query(
        `insert into orders (user_id, reference, service, amount_cents, details)
         values ($1, $2, $3, $4, $5::jsonb)
         returning *`,
        [session.user.id, reference, service, amountCents, JSON.stringify(details)]);

    return http.json(201, { order: toOrder(result.rows[0]) }, {
        location: '/api/orders/' + result.rows[0].id
    });
}

async function update(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const id = String((ctx.params || [])[0] || '');
    const body = http.parseJson(ctx);
    const status = String(body.status || '').trim();
    if (STATUSES.indexOf(status) === -1) {
        throw new http.HttpError(400, 'invalid_status',
            'Status must be one of: ' + STATUSES.join(', ') + '.');
    }

    const found = await db.query(
        'select id, user_id, status from orders where id = $1', [id]);
    const order = found.rows[0];
    const isAdmin = session.user.role === 'admin';

    // A member asking for someone else's order gets the same answer as a
    // missing one: no order ids leak by probing.
    if (!order || (!isAdmin && order.user_id !== session.user.id)) {
        throw new http.HttpError(404, 'order_not_found', 'No such order.');
    }
    if (!isAdmin) {
        if (status !== 'cancelled') {
            throw new http.HttpError(403, 'admin_only',
                'Members can only cancel an order; our team moves it through the rest.');
        }
        if (order.status !== 'pending' && order.status !== 'in_progress') {
            throw new http.HttpError(409, 'not_cancellable',
                'This order can no longer be cancelled.');
        }
    }

    const result = await db.query(
        `update orders set status = $1, updated_at = now()
          where id = $2 returning *`, [status, id]);
    return http.json(200, { order: toOrder(result.rows[0]) });
}

module.exports = { list, create, update, STATUSES, toOrder };
