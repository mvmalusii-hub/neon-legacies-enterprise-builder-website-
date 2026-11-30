#!/usr/bin/env node
/**
 * Build the static bundle Vercel serves (`public/`).
 *
 * Why a build step at all: a "no framework" Vercel project publishes the whole
 * repository as static files, which would hand out api/_lib/*.js, db/schema.sql
 * and the tests. This copies only what belongs on a website, so the published
 * surface is provable (see scripts/check-published.mjs).
 *
 * GitHub Pages keeps publishing from the repository root using _config.yml's
 * exclude list; the two lists must stay in agreement.
 */
import { copyFile, mkdir, readdir, rm } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const OUT = path.join(ROOT, 'public');

/** Server code, tooling, agent layers and VCS data: never published. */
const DENY_DIRS = new Set([
    'api', 'db', 'scripts', 'tests', 'docs', 'node_modules', 'vendor',
    '.git', '.github', '.cline-home', '.data', '.vercel', 'public',
    'ceo', 'neon_agents', 'apps-script', 'cloudflare', 'layouts', 'tools',
    'orchestration'
]);

/** Build files and repo metadata that must not be downloadable. */
const DENY_FILES = new Set([
    'package.json', 'package-lock.json', 'vercel.json', 'Gemfile',
    'Gemfile.lock', 'CNAME', 'README.md', 'WEBSITE_TEST_REPORT.md',
    '_config.yml', 'config.yml', '.gitignore', '.htaccess',
    'results_onboard_review.json',
    // Neon CLI config + Functions: server-side, not web assets.
    'neon.ts', 'hello.ts', 'health.ts', 'skills-lock.json', 'requirements.txt'
]);

async function copyTree(from, to) {
    await mkdir(to, { recursive: true });
    const entries = await readdir(from, { withFileTypes: true });
    for (const entry of entries) {
        if (entry.name.startsWith('.') && entry.isFile()) { continue; }
        const src = path.join(from, entry.name);
        const dest = path.join(to, entry.name);
        if (entry.isDirectory()) {
            await copyTree(src, dest);
        } else if (entry.isFile()) {
            await copyFile(src, dest);
        }
    }
}

await rm(OUT, { recursive: true, force: true });
await mkdir(OUT, { recursive: true });

let directories = 0;
for (const entry of await readdir(ROOT, { withFileTypes: true })) {
    if (entry.name.startsWith('.')) { continue; }
    const from = path.join(ROOT, entry.name);
    const to = path.join(OUT, entry.name);
    if (entry.isDirectory()) {
        if (DENY_DIRS.has(entry.name)) { continue; }
        await copyTree(from, to);
        directories += 1;
    } else if (entry.isFile()) {
        if (DENY_FILES.has(entry.name)) { continue; }
        await copyFile(from, to);
    }
}

console.log('Static bundle written to public/ (' + directories + ' directories).');
console.log('Server code stays out: api/, db/, scripts/, tests/, docs/, ceo/, neon_agents/.');
