'use strict';
/**
 * File uploads.
 *
 * The browser sends the raw file as the request body (application/octet-stream)
 * with the name in `x-filename`, so there is no multipart parser to maintain
 * and no temporary directory to clean up. Bytes live in Postgres and are only
 * readable by their owner (or an admin) through this API.
 */
const crypto = require('node:crypto');
const http = require('../http');
const auth = require('../auth');

/** Vercel caps a function request at ~4.5 MB; stay under it. */
const MAX_UPLOAD_BYTES = 4 * 1024 * 1024;
const MAX_FILES_PER_USER = 50;
const MAX_BYTES_PER_USER = 100 * 1024 * 1024;

function cleanFilename(raw) {
    let name = String(raw === null || raw === undefined ? '' : raw);
    if (/%[0-9a-fA-F]{2}/.test(name)) {
        try { name = decodeURIComponent(name); } catch (err) { /* keep raw */ }
    }
    name = name.split(/[\\/]/).pop();
    name = name.replace(/[\u0000-\u001f\u007f]/g, '').trim();
    return name.slice(0, 120);
}

function cleanContentType(raw) {
    const type = String(raw || '').split(';')[0].trim().toLowerCase();
    return /^[a-z0-9][a-z0-9.+-]*\/[a-z0-9][a-z0-9.+-]*$/.test(type)
        ? type : 'application/octet-stream';
}

function toUpload(row) {
    return {
        id: row.id,
        filename: row.filename,
        contentType: row.content_type,
        byteSize: Number(row.byte_size || 0),
        sha256: row.sha256,
        createdAt: row.created_at,
        expiresAt: row.expires_at || null
    };
}

async function usageFor(db, userId) {
    const result = await db.query(
        `select count(*)::int as files, coalesce(sum(byte_size), 0)::bigint as bytes
           from uploads where user_id = $1`, [userId]);
    const row = result.rows[0] || {};
    return { files: Number(row.files || 0), bytes: Number(row.bytes || 0) };
}

async function list(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const result = await db.query(
        `select id, filename, content_type, byte_size, sha256, created_at, expires_at
           from uploads where user_id = $1
          order by created_at desc limit 100`, [session.user.id]);
    const usage = await usageFor(db, session.user.id);
    return http.json(200, {
        uploads: result.rows.map(toUpload),
        usage: {
            files: usage.files,
            bytes: usage.bytes,
            maxFiles: MAX_FILES_PER_USER,
            maxBytes: MAX_BYTES_PER_USER,
            maxFileBytes: MAX_UPLOAD_BYTES
        }
    });
}

async function create(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const raw = http.asBuffer(ctx.body);
    const headers = ctx.headers || {};

    if (raw.length === 0) {
        throw new http.HttpError(400, 'empty_file',
            'The upload was empty. Send the file as the request body.');
    }
    if (raw.length > MAX_UPLOAD_BYTES) {
        throw new http.HttpError(413, 'file_too_large',
            'Files are limited to ' + (MAX_UPLOAD_BYTES / 1024 / 1024) + ' MB.',
            { 'x-max-bytes': String(MAX_UPLOAD_BYTES) });
    }

    const filename = cleanFilename(headers['x-filename']);
    if (!filename) {
        throw new http.HttpError(400, 'missing_filename',
            'Send an x-filename header with the file name.');
    }

    const usage = await usageFor(db, session.user.id);
    if (usage.files >= MAX_FILES_PER_USER ||
        usage.bytes + raw.length > MAX_BYTES_PER_USER) {
        throw new http.HttpError(413, 'quota_exceeded',
            'This account has reached its upload quota. Delete a file first.');
    }

    const expiresDays = Number(headers['x-expires-days'] || 0);
    const expiresAt = expiresDays >= 1 && expiresDays <= 365
        ? new Date(Date.now() + Math.trunc(expiresDays) * 86400000)
        : null;

    const sha256 = crypto.createHash('sha256').update(raw).digest('hex');
    // x-content-type wins because the browser sends JSON/urlencoded files as
    // application/octet-stream to stop Vercel parsing (and rewriting) them.
    const contentType = cleanContentType(
        headers['x-content-type'] || headers['content-type']);
    const result = await db.query(
        `insert into uploads
            (user_id, filename, content_type, byte_size, sha256, data, expires_at)
         values ($1, $2, $3, $4, $5, $6::bytea, $7)
         returning id, filename, content_type, byte_size, sha256, created_at, expires_at`,
        [session.user.id, filename, contentType,
            raw.length, sha256, raw, expiresAt]
    );

    return http.json(201, { upload: toUpload(result.rows[0]) }, {
        location: '/api/uploads/' + result.rows[0].id
    });
}

/** The row, but only if the caller may see it; otherwise exactly 404. */
async function findOwned(ctx, db) {
    const session = await auth.requireUser(db, ctx);
    const id = String((ctx.params || [])[0] || '');
    const result = await db.query(
        `select id, user_id, filename, content_type, byte_size, sha256, data,
                created_at, expires_at
           from uploads where id = $1`, [id]);
    const row = result.rows[0];
    if (!row || (row.user_id !== session.user.id && session.user.role !== 'admin')) {
        throw new http.HttpError(404, 'upload_not_found', 'No such file.');
    }
    return row;
}

async function download(ctx, db) {
    const row = await findOwned(ctx, db);
    // pg returns Buffer; PGlite returns Uint8Array.
    const body = Buffer.isBuffer(row.data) ? row.data : Buffer.from(row.data);
    const safeName = String(row.filename).replace(/["\\\r\n]/g, '_');
    return {
        status: 200,
        headers: {
            'content-type': row.content_type,
            'content-length': String(body.length),
            'content-disposition': 'attachment; filename="' + safeName + '"',
            'cache-control': 'private, no-store',
            etag: '"' + row.sha256 + '"'
        },
        body: body
    };
}

async function remove(ctx, db) {
    const row = await findOwned(ctx, db);
    await db.query('delete from uploads where id = $1', [row.id]);
    return http.noContent();
}

module.exports = {
    list, create, download, remove,
    MAX_UPLOAD_BYTES, MAX_FILES_PER_USER, MAX_BYTES_PER_USER, cleanFilename
};
