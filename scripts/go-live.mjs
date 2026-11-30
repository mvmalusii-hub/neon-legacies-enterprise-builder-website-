#!/usr/bin/env node
/**
 * One-command go-live for the members backend + HTTPS.
 *
 *   node scripts/go-live.mjs                 # dry run: prints exactly what it would do
 *   DATABASE_URL=… VERCEL_TOKEN=… \
 *   CLOUDFLARE_API_TOKEN=… ZONE_ID=… ACCOUNT_ID=… \
 *   CRON_SECRET=… RESEND_API_KEY=… \
 *     node scripts/go-live.mjs --apply       # do it
 *
 * Every step is skipped when its credential is missing, and the run ends with
 * the exact list of what is still needed. Nothing destructive happens without
 * --apply, and the DNS switch also needs --switch-dns.
 */
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const FLAGS = new Set(process.argv.slice(2));
const DRY = !FLAGS.has('--apply');
const env = process.env;

const done = [];
const pending = [];

function step(title) { console.log('\n▶ ' + title); }
function ok(message) { console.log('  ✓ ' + message); done.push(message); }
function skip(message, needs) {
    console.log('  – skipped: ' + message + (needs ? '  [needs ' + needs + ']' : ''));
    pending.push({ message, needs });
}

function run(command, args, options) {
    const opts = options || {};
    if (DRY) {
        console.log('  $ ' + [command].concat(args).join(' '));
        return Promise.resolve(0);
    }
    return new Promise(function (resolve, reject) {
        const child = spawn(command, args, {
            cwd: ROOT,
            stdio: opts.input ? ['pipe', 'inherit', 'inherit'] : 'inherit',
            env: Object.assign({}, env, opts.env || {})
        });
        if (opts.input) { child.stdin.end(opts.input); }
        child.on('error', reject);
        child.on('exit', function (code) {
            if (code === 0) { resolve(0); }
            else { reject(new Error(command + ' ' + args.join(' ') + ' exited ' + code)); }
        });
    });
}

async function cloudflare(method, endpoint, body) {
    const url = 'https://api.cloudflare.com/client/v4' + endpoint;
    if (DRY) {
        console.log('  ' + method + ' ' + url + (body ? ' ' + JSON.stringify(body) : ''));
        return { result: [] };
    }
    const response = await fetch(url, {
        method: method,
        headers: {
            authorization: 'Bearer ' + env.CLOUDFLARE_API_TOKEN,
            'content-type': 'application/json'
        },
        body: body ? JSON.stringify(body) : undefined
    });
    const text = await response.text();
    let data = null;
    try { data = JSON.parse(text); } catch (err) { data = null; }
    if (!response.ok || (data && data.success === false)) {
        throw new Error('Cloudflare ' + method + ' ' + endpoint + ' failed: HTTP ' +
            response.status + ' ' + text.slice(0, 300));
    }
    return data || { result: [] };
}

async function main() {
    console.log('Neon Legacies — go-live' + (DRY ? '  (DRY RUN — nothing changes)' : ''));

    // 1. Database --------------------------------------------------------
    if (!env.DATABASE_URL) {
        skip('apply db/schema.sql', 'DATABASE_URL');
    } else {
        step('Database: apply db/schema.sql (idempotent)');
        await run(process.execPath, ['db/migrate.mjs']);
        ok('schema applied');
    }

    // 2. Vercel ----------------------------------------------------------
    if (!env.VERCEL_TOKEN) {
        skip('deploy the site + API to Vercel', 'VERCEL_TOKEN');
    } else {
        step('Vercel: link project, set env vars, deploy production');
        await run('npx', ['--yes', 'vercel@latest', 'link', '--yes',
            '--project', env.VERCEL_PROJECT || 'neon-legacies-site',
            '--token', env.VERCEL_TOKEN]);
        const variables = ['DATABASE_URL', 'APP_URL', 'CRON_SECRET',
            'RESEND_API_KEY', 'MAIL_FROM', 'ADMIN_EMAILS'];
        for (const name of variables) {
            if (!env[name]) { continue; }
            await run('npx', ['--yes', 'vercel@latest', 'env', 'add', name,
                'production', '--force', '--token', env.VERCEL_TOKEN], { input: env[name] });
        }
        await run('npx', ['--yes', 'vercel@latest', 'deploy', '--prod', '--yes',
            '--token', env.VERCEL_TOKEN]);
        ok('Vercel deployment created');
    }

    // 3. GitHub Pages: Enforce HTTPS (needs a PAT with pages:write) ------
    if (!env.GH_PAGES_TOKEN) {
        skip('GitHub Pages "Enforce HTTPS"', 'GH_PAGES_TOKEN (pages:write)');
    } else {
        step('GitHub Pages: set https_enforced = true');
        if (DRY) {
            console.log('  PUT https://api.github.com/repos/' +
                (env.GITHUB_REPOSITORY || 'OWNER/REPO') + '/pages {"https_enforced":true}');
            ok('Pages will redirect http -> https');
        } else {
            const repo = env.GITHUB_REPOSITORY ||
                'mvmalusii-hub/neon-legacies-enterprise-builder-website-';
            const response = await fetch('https://api.github.com/repos/' + repo + '/pages', {
                method: 'PUT',
                headers: {
                    authorization: 'Bearer ' + env.GH_PAGES_TOKEN,
                    accept: 'application/vnd.github+json',
                    'content-type': 'application/json',
                    'user-agent': 'neon-legacies-go-live'
                },
                body: JSON.stringify({ https_enforced: true })
            });
            const text = await response.text();
            if (response.ok) {
                ok('Pages will redirect http -> https');
            } else if (response.status === 400 || response.status === 422) {
                console.log('  ! GitHub is not ready yet (certificate state): ' +
                    text.slice(0, 200));
                pending.push({ message: 'retry Pages "Enforce HTTPS" once the certificate is approved',
                    needs: 'GH_PAGES_TOKEN' });
            } else {
                throw new Error('GitHub Pages update failed: HTTP ' + response.status +
                    ' ' + text.slice(0, 200) + ' (the token needs pages:write on this repo)');
            }
        }
    }

    // 4. Cloudflare: HTTPS + security headers ----------------------------
    if (!env.CLOUDFLARE_API_TOKEN) {
        skip('Cloudflare "Always Use HTTPS" + security-headers Worker',
            'CLOUDFLARE_API_TOKEN');
    } else {
        if (env.ZONE_ID) {
            step('Cloudflare: Always Use HTTPS = on');
            await cloudflare('PATCH',
                '/zones/' + env.ZONE_ID + '/settings/always_use_https', { value: 'on' });
            ok('http:// now redirects to https');
        } else {
            skip('Cloudflare "Always Use HTTPS"', 'ZONE_ID');
        }

        step('Cloudflare: deploy cloudflare/security-headers.worker.js');
        await run('npx', ['--yes', 'wrangler@latest', 'deploy',
            '--config', 'cloudflare/wrangler.toml'], {
            env: env.ACCOUNT_ID ? { CLOUDFLARE_ACCOUNT_ID: env.ACCOUNT_ID } : {}
        });
        ok('Worker deployed on www.neonlegacies.co.za/* (CSP, HSTS, https redirect)');
    }

    // 5. DNS switch (deliberate, opt-in) ---------------------------------
    if (!FLAGS.has('--switch-dns')) {
        skip('point www at Vercel (rerun with --switch-dns)', 'deliberate choice');
    } else if (!env.CLOUDFLARE_API_TOKEN || !env.ZONE_ID) {
        skip('point www at Vercel', 'CLOUDFLARE_API_TOKEN + ZONE_ID');
    } else {
        step('Cloudflare: www CNAME -> cname.vercel-dns.com (proxied)');
        const records = await cloudflare('GET',
            '/zones/' + env.ZONE_ID + '/dns_records?name=www.neonlegacies.co.za');
        const record = (records.result || [])[0];
        if (!record) {
            console.log('  ! no www record found in this zone; add it in the dashboard');
            pending.push({ message: 'add the www CNAME', needs: 'dashboard' });
        } else {
            await cloudflare('PATCH', '/zones/' + env.ZONE_ID + '/dns_records/' + record.id, {
                type: 'CNAME',
                name: 'www',
                content: 'cname.vercel-dns.com',
                proxied: true
            });
            ok('www now points at Vercel');
        }
    }

    // Report --------------------------------------------------------------
    console.log('\n────────────────────────────────────────');
    if (done.length) {
        console.log('Done (' + done.length + '):');
        done.forEach(function (item) { console.log('  ✓ ' + item); });
    }
    if (pending.length) {
        console.log('\nStill needed:');
        pending.forEach(function (item) {
            console.log('  • ' + item.message + (item.needs ? '   [' + item.needs + ']' : ''));
        });
        console.log('\n  VERCEL_TOKEN          https://vercel.com/account/tokens');
        console.log('  CLOUDFLARE_API_TOKEN  Workers Scripts:Edit + Zone:Edit + Zone Settings:Edit');
        console.log('  ZONE_ID / ACCOUNT_ID  from the Cloudflare dashboard URL');
        console.log('  DATABASE_URL          Neon dashboard → Connection string (pooled)');
        console.log('  GH_PAGES_TOKEN        classic PAT with "repo" (for Enforce HTTPS)');
        process.exitCode = DRY ? 0 : 1;
    } else {
        console.log('\nEverything requested was applied. Verify with:');
        console.log('  curl -sI https://www.neonlegacies.co.za/api/health');
        console.log('  ./cloudflare/verify.sh');
    }
}

main().catch(function (err) {
    console.error('\nFAILED: ' + err.message);
    process.exit(1);
});
