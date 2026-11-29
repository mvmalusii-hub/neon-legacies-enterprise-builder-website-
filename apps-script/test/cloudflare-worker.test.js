'use strict';
/**
 * Cloudflare Worker (login security headers) – tests.
 *
 *   node apps-script/test/cloudflare-worker.test.js
 *
 * Runs the real cloudflare/security-headers.worker.js against a stubbed
 * origin, and guards the headers that Google sign-in depends on.
 */
let tests = 0;
let assertions = 0;
const failures = [];

function assert(condition, message) {
    assertions += 1;
    if (!condition) { failures.push(message); }
}

function eq(actual, expected, message) {
    assertions += 1;
    if (actual !== expected) {
        failures.push(message + ' (expected ' + JSON.stringify(expected) +
            ', got ' + JSON.stringify(actual) + ')');
    }
}

async function test(name, fn) {
    tests += 1;
    const before = failures.length;
    try {
        await fn();
    } catch (err) {
        failures.push(name + ' threw: ' + (err && err.message ? err.message : err));
    }
    console.log((failures.length === before ? '  ok   ' : '  FAIL ') + name);
}

function htmlReply() {
    return new Response('<!DOCTYPE html><html><body>hi</body></html>', {
        status: 200,
        headers: { 'content-type': 'text/html; charset=utf-8' }
    });
}

/** What GitHub Pages would answer, unless a test says otherwise. */
let originReply = htmlReply;
/** Proof that a redirected request never reached GitHub. */
let originCalls = 0;

globalThis.fetch = async function () { originCalls += 1; return originReply(); };

function page(path) {
    return new Request('https://www.neonlegacies.co.za' + path, { method: 'GET' });
}

(async function main() {
    const worker = (await import('../../cloudflare/security-headers.worker.js')).default;
    console.log('Cloudflare Worker – real security-headers.worker.js\n');

    await test('HTML pages get a CSP that allows the whole Google login flow', async () => {
        const response = await worker.fetch(page('/profile.html'));
        eq(response.status, 200, 'passes the origin status through');
        const csp = response.headers.get('Content-Security-Policy') || '';
        assert(csp.length > 0, 'a CSP is set');
        assert(/script-src[^;]*https:\/\/accounts\.google\.com/.test(csp),
            'allows Google Identity Services');
        assert(/script-src[^;]*https:\/\/script\.google\.com/.test(csp),
            'allows the Auth.gs JSONP session check');
        assert(/connect-src[^;]*https:\/\/oauth2\.googleapis\.com/.test(csp),
            'allows ID-token verification');
        assert(/img-src[^;]*https:\/\/lh3\.googleusercontent\.com/.test(csp),
            'allows Google profile photos');
        assert(/frame-src[^;]*https:\/\/accounts\.google\.com/.test(csp),
            'allows the Google iframe');
        assert(csp.indexOf("'unsafe-eval'") === -1, 'never allows eval');
        assert(/object-src 'none'/.test(csp), 'blocks plugins');
        assert(/frame-ancestors 'self'/.test(csp), 'no click-jacking from other sites');
        assert(/upgrade-insecure-requests/.test(csp), 'upgrades insecure subresources');
        eq(response.headers.get('Content-Security-Policy-Report-Only'), null,
            'enforced, not report-only, by default');
    });

    await test('HTML pages get HSTS, nosniff, referrer and popup-safe COOP', async () => {
        const response = await worker.fetch(page('/index.html'));
        eq(response.headers.get('X-Content-Type-Options'), 'nosniff', 'nosniff');
        eq(response.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin',
            'referrer policy keeps the domain, drops the path');
        eq(response.headers.get('X-Frame-Options'), 'SAMEORIGIN', 'X-Frame-Options');
        eq(response.headers.get('Cross-Origin-Opener-Policy'), 'same-origin-allow-popups',
            "COOP keeps Google's popup able to talk to the page");
        assert(/max-age=31536000/.test(
            String(response.headers.get('Strict-Transport-Security'))), 'HSTS for a year');
        assert(/geolocation=\(\)/.test(
            String(response.headers.get('Permissions-Policy'))),
            'sensitive browser features off');
    });

    await test('assets get the transport headers but no CSP', async () => {
        originReply = function () {
            return new Response('window.NEON_AUTH = {};', {
                status: 200,
                headers: { 'content-type': 'application/javascript' }
            });
        };
        const response = await worker.fetch(page('/auth.js'));
        eq(response.headers.get('Content-Security-Policy'), null, 'no CSP on JS');
        eq(response.headers.get('X-Content-Type-Options'), 'nosniff', 'still nosniff');
        assert(response.headers.get('Strict-Transport-Security'), 'still HSTS');
        originReply = htmlReply;
    });

    await test('paths that should never be public are blocked', async () => {
        const blocked = ['/.git/config', '/.GIT/HEAD', '/.env', '/.DS_Store',
            '/apps-script/test/google-auth.test.js', '/auth.js.map'];
        for (const path of blocked) {
            const response = await worker.fetch(page(path));
            eq(response.status, 404, path + ' is blocked');
            eq(await response.text(), 'Not found', path + ' leaks nothing');
        }
        const traversal = await worker.fetch(page('/%2e%2e%2f%2e%2e%2fetc%2fpasswd'));
        eq(traversal.status, 404, 'encoded traversal blocked');
        const real = await worker.fetch(page('/profile.html'));
        eq(real.status, 200, 'normal pages still work');
    });

    await test('a 304 keeps its headers and has no body', async () => {
        originReply = function () {
            return new Response(null, { status: 304, headers: { etag: '"abc"' } });
        };
        const response = await worker.fetch(page('/main.css'));
        eq(response.status, 304, '304 passed through');
        eq(await response.text(), '', 'no body on a 304');
        eq(response.headers.get('etag'), '"abc"', 'origin headers preserved');
        eq(response.headers.get('X-Content-Type-Options'), 'nosniff',
            'security headers still added');
        originReply = htmlReply;
    });

    // GitHub Pages reports https_enforced:false for this repo, so the Worker
    // has to close the plain-http hole itself.
    await test('plain http is redirected to https before the origin is touched', async () => {
        const before = originCalls;
        const response = await worker.fetch(new Request(
            'http://www.neonlegacies.co.za/index.html?utm_source=flyer#top'));
        eq(originCalls, before, 'the insecure request never reaches GitHub Pages');
        eq(response.status, 301, 'permanent redirect for a navigation');
        eq(response.headers.get('Location'),
            'https://www.neonlegacies.co.za/index.html?utm_source=flyer#top',
            'scheme upgraded, path, query and fragment kept');
        assert(/max-age=31536000/.test(
            String(response.headers.get('Strict-Transport-Security'))),
            'HSTS starts on the very first http hit');
        eq(response.headers.get('Cache-Control'), 'no-store',
            'the redirect is not cached as a page');
        eq(await response.text(), '', 'redirect has no body');
    });

    await test('an http POST keeps its method (308, not 301)', async () => {
        const response = await worker.fetch(new Request(
            'http://www.neonlegacies.co.za/api/auth/login',
            { method: 'POST', body: 'x=1' }));
        eq(response.status, 308, '308 preserves the verb and body');
        eq(response.headers.get('Location'),
            'https://www.neonlegacies.co.za/api/auth/login', 'same path over https');
    });

    await test('Cloudflare\'s CF-Visitor decides the scheme, not the Worker URL', async () => {
        // Inside Cloudflare the Worker only ever sees https — the visitor's real
        // scheme arrives in CF-Visitor.
        const insecure = await worker.fetch(new Request(
            'https://www.neonlegacies.co.za/profile.html',
            { headers: { 'cf-visitor': '{"scheme":"http"}' } }));
        eq(insecure.status, 301, 'an http visitor is redirected');
        eq(insecure.headers.get('Location'),
            'https://www.neonlegacies.co.za/profile.html', 'to the same page');

        const secure = await worker.fetch(new Request(
            'https://www.neonlegacies.co.za/profile.html',
            { headers: { 'cf-visitor': '{"scheme":"https"}' } }));
        eq(secure.status, 200, 'https visitors pass through');
        eq(secure.headers.get('Location'), null, 'no redirect on https');
    });

    await test('an https request is never redirected', async () => {
        const response = await worker.fetch(page('/about.html'));
        eq(response.status, 200, 'served normally');
        eq(response.headers.get('Location'), null, 'no Location header');
    });

    await test(':80 is dropped from the redirect target', async () => {
        const response = await worker.fetch(
            new Request('http://www.neonlegacies.co.za:80/a.html'));
        eq(response.headers.get('Location'), 'https://www.neonlegacies.co.za/a.html',
            'never emits https://host:80');
    });

    console.log('\n' + tests + ' tests, ' + assertions + ' assertions');
    if (failures.length) {
        console.log('\nFAILURES (' + failures.length + '):');
        failures.forEach(function (failure) { console.log('  - ' + failure); });
        process.exit(1);
    }
    console.log('All green.');
})();
