'use strict';
/**
 * Outgoing mail.
 *
 *   MAIL_TRANSPORT=console   -> never leaves the process (dev, tests)
 *   RESEND_API_KEY=re_...    -> Resend's HTTPS API (no SMTP port to open)
 *   neither                  -> configured() is false, and signup refuses to
 *                               run while AUTH_REQUIRE_VERIFIED_EMAIL is on,
 *                               instead of silently creating unverifiable
 *                               accounts.
 */
const TRANSPORT = function () {
    return String(process.env.MAIL_TRANSPORT || '').toLowerCase();
};
const RESEND_KEY = function () {
    return String(process.env.RESEND_API_KEY || '');
};

function configured() {
    return TRANSPORT() === 'console' || Boolean(RESEND_KEY());
}

function fromAddress() {
    return process.env.MAIL_FROM || 'Neon Legacies <no-reply@neonlegacies.co.za>';
}

function escapeHtml(value) {
    return String(value === null || value === undefined ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

async function send(message) {
    const to = message.to;
    const subject = message.subject;
    const text = message.text || '';

    if (TRANSPORT() === 'console' || TRANSPORT() === 'log') {
        // Deliberately silent unless asked: test output stays readable.
        if (process.env.MAIL_LOG === '1') {
            console.log(JSON.stringify({ level: 'info', msg: 'mail', to: to, subject: subject, text: text }));
        }
        return { sent: false, transport: 'console' };
    }
    if (!RESEND_KEY()) {
        throw new Error('Mail is not configured (set RESEND_API_KEY or MAIL_TRANSPORT=console)');
    }

    const response = await fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: {
            authorization: 'Bearer ' + RESEND_KEY(),
            'content-type': 'application/json'
        },
        body: JSON.stringify({
            from: fromAddress(),
            to: [to],
            subject: subject,
            text: text,
            html: message.html || undefined
        })
    });
    if (!response.ok) {
        const detail = await response.text().catch(function () { return ''; });
        throw new Error('Resend rejected the message: HTTP ' + response.status +
            ' ' + detail.slice(0, 300));
    }
    return { sent: true, transport: 'resend' };
}

module.exports = { configured, send, fromAddress, escapeHtml };
