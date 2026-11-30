#!/usr/bin/env node
/**
 * Prove the build did not publish anything private.
 *
 *   npm run build:verify      -> build + this check
 *
 * Fails (exit 1) if server code, SQL, env files or the agent layers ended up
 * in public/. Run it after every change to the build script or to the root
 * of the repository.
 */
import { readdir, readFile, stat } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(fileURLToPath(new URL('..', import.meta.url)));
const OUT = path.join(ROOT, 'public');

const problems = [];

async function exists(target) {
    try {
        await stat(target);
        return true;
    } catch (err) {
        return false;
    }
}

async function walk(dir, onFile) {
    const entries = await readdir(dir, { withFileTypes: true });
    for (const entry of entries) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
            await walk(full, onFile);
        } else if (entry.isFile()) {
            await onFile(full);
        }
    }
}

if (!(await exists(OUT))) {
    console.error('public/ does not exist. Run: npm run build');
    process.exit(1);
}

for (const required of ['index.html', 'dashboard.html', 'main.css', 'auth.js', 'app.js']) {
    if (!(await exists(path.join(OUT, required)))) {
        problems.push('missing from the site: ' + required);
    }
}

for (const forbidden of ['api', 'db', 'scripts', 'tests', 'docs', 'ceo', 'neon_agents',
    'apps-script', 'cloudflare', 'layouts', 'tools', 'package.json', 'vercel.json',
    'README.md', '_config.yml', 'config.yml', '.htaccess', 'neon.ts', 'hello.ts',
    'skills-lock.json', '.agents', '.neon', 'orchestration', 'requirements.txt']) {
    if (await exists(path.join(OUT, forbidden))) {
        problems.push('published but should not be: ' + forbidden);
    }
}

const BAD_EXTENSIONS = ['.sql', '.gs', '.mjs', '.test.js', '.map', '.ts', '.tsx', '.py'];
let files = 0;
await walk(OUT, function (file) {
    files += 1;
    if (path.basename(file).startsWith('.env')) {
        problems.push('published secret file: ' + path.relative(OUT, file));
    }
    if (BAD_EXTENSIONS.some(function (ext) { return file.endsWith(ext); })) {
        problems.push('published source file: ' + path.relative(OUT, file));
    }
});

const html = await readdir(OUT);
const pageCount = html.filter(function (name) { return name.endsWith('.html'); }).length;

// Cache-busting: every page that loads main.css must reference its current
// content hash, otherwise a stylesheet fix stays invisible for up to 4 hours
// (GitHub Pages sends max-age=14400). Regenerate with tools/version-css.py.
const cssPath = path.join(OUT, 'main.css');
if (await exists(cssPath)) {
    const digest = createHash('sha256').update(await readFile(cssPath))
        .digest('hex').slice(0, 10);
    const expected = 'href="main.css?v=' + digest + '"';
    const linkPattern = /href="main\.css(\?v=[0-9a-f]+)?"/;
    for (const name of html.filter(function (file) { return file.endsWith('.html'); })) {
        const source = await readFile(path.join(OUT, name), 'utf8');
        const link = source.match(linkPattern);
        if (!link) { continue; }  // page has its own inline styles
        if (link[0] !== expected) {
            problems.push(name + ' links ' + link[0] + ' instead of ' + expected);
        }
    }
}

if (problems.length) {
    console.error('Publish check FAILED (' + problems.length + '):');
    problems.forEach(function (problem) { console.error('  - ' + problem); });
    process.exit(1);
}

console.log('Publish check passed: ' + files + ' files, ' + pageCount +
    ' pages at the root, no server source, no secrets.');
