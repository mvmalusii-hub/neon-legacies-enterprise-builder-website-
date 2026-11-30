#!/usr/bin/env python3
"""Version main.css with a content hash so browsers cannot serve a stale copy.

GitHub Pages/Cloudflare send `cache-control: max-age=14400` for main.css, so a
CSS fix can be correct on the server and invisible in a visitor's browser for
four hours. A `?v=<sha256[:10]>` query changes the URL whenever the file changes,
which is how auth.js is handled too (tools/version-assets.sh).

    python3 tools/version-css.py            # rewrite the pages
    python3 tools/version-css.py --check    # exit 1 if any page is behind
"""
from __future__ import annotations

import hashlib
import pathlib
import re
import sys

CSS = pathlib.Path("main.css")
PATTERN = re.compile(r'href="main\.css(?:\?v=[0-9a-f]+)?"')


def main() -> int:
    if not CSS.exists():
        print("main.css not found - run from the repo root", file=sys.stderr)
        return 2
    digest = hashlib.sha256(CSS.read_bytes()).hexdigest()[:10]
    want = f'href="main.css?v={digest}"'
    check = "--check" in sys.argv

    changed, stale, skipped = 0, [], 0
    for page in sorted(pathlib.Path(".").glob("*.html")):
        text = page.read_text(encoding="utf-8")
        if "main.css" not in text:
            skipped += 1
            continue
        updated = PATTERN.sub(want, text)
        if updated == text:
            continue
        changed += 1
        if check:
            stale.append(page.name)
        else:
            page.write_text(updated, encoding="utf-8")

    if check:
        if stale:
            print(f"{len(stale)} page(s) reference an old main.css hash: "
                  + ", ".join(stale[:8]))
            return 1
        print(f"main.css?v={digest} referenced by every page that loads it")
        return 0

    print(f"main.css?v={digest} written to {changed} page(s); "
          f"{skipped} page(s) do not load main.css")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
