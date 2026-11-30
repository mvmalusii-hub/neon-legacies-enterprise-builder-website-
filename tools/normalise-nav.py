#!/usr/bin/env python3
"""Make the header navigation identical on every page.

Canonical header (8 entries = 7 + My account):
    Home · About · Industries · Pricing · My account · Services(9) · Policies · Contact
Canonical Services dropdown (the nine from liquor-licence.html):
    d3D Floor Plans, Emergency Evacuation Plans, FDS & Roadmaps, Personal
    Services, Business Support, Marketing Services, Spaza Shop Compliance,
    Liquor Licence Application, Order Documents

The item set never changes with the active page - only `class="active"` and
`aria-current` move. Idempotent: running it twice changes nothing.

    python3 tools/normalise-nav.py            # report only
    python3 tools/normalise-nav.py --apply    # rewrite
"""
from __future__ import annotations

import glob
import re
import sys

SERVICES_GROUPS = [
    ("Documents", [
        ("3d-floor-plans.html", "🏗️ 3D Floor Plans"),
        ("emergency-evacuation-plans.html", "🚨 Emergency Evacuation Plans"),
        ("fds-roadmap-one-pager.html", "📁 FDS &amp; Roadmaps"),
        ("order-documents.html", "📋 Order Documents"),
        ("personal-services.html", "🧑 Personal Services"),
    ]),
    ("Business", [
        ("business-support.html", "📊 Business Support"),
        ("marketing-services.html", "🎨 Marketing Services"),
        ("hire-admin.html", "👨‍💼 Hire Admin"),
        ("artist-profile-service.html", "🎤 Artist Profiles"),
        ("epk-studio.html", "🎬 EPK Studio"),
        ("cv-coverletter-service.html", "📄 CV &amp; Cover Letter"),
    ]),
    ("Compliance", [
        ("spaza-compliance.html", "🏪 Spaza Shop Compliance"),
        ("liquor-licence.html", "🍷 Liquor Licence Application"),
        ("id-passport-service.html", "🪪 ID / Passport"),
        ("police-clearance-service.html", "👮 Police Clearance"),
        ("uif-service.html", "📑 UIF Registration"),
        ("sassa-grant-service.html", "🤝 SASSA Grant Support"),
    ]),
]

SERVICES = [item for _, items in SERVICES_GROUPS for item in items]

TOP_LEVEL = [
    ("index.html", "Home"),
    ("about.html", "About"),
    ("industries.html", "Industries"),
    ("pricing.html", "Pricing"),
    ("dashboard.html", "My account"),
    ("policies.html", "Policies"),
    ("#contact", "Contact"),
]

OPEN_RE = re.compile(r"<(nav|div)\b[^>]*>", re.I)
DIV_OPEN = re.compile(r"<div\b", re.I)
DIV_CLOSE = re.compile(r"</div\s*>", re.I)


def find_nav(html: str):
    """Return (start, end) of the element carrying class="top-nav".

    Pages use either <nav class="top-nav"> or <div class="top-nav">, and the div
    form contains nested divs (the dropdown), so the close tag is balanced.
    """
    for match in OPEN_RE.finditer(html):
        opening = match.group(0)
        if "top-nav" not in opening:
            continue
        tag = match.group(1).lower()
        if tag == "nav":
            end = html.find("</nav>", match.end())
            return match.start(), end + len("</nav>")
        depth = 1
        pos = match.end()
        while depth:
            nxt_open = DIV_OPEN.search(html, pos)
            nxt_close = DIV_CLOSE.search(html, pos)
            if nxt_close is None:
                return None
            if nxt_open is not None and nxt_open.start() < nxt_close.start():
                depth += 1
                pos = nxt_open.end()
            else:
                depth -= 1
                pos = nxt_close.end()
        return match.start(), pos
    return None


def active_attr(href: str, current: str) -> str:
    if href == current:
        return ' class="active" aria-current="page"'
    return ""


def render(current: str) -> str:
    lines = ['<nav class="top-nav" id="topNav">']
    for index, (href, label) in enumerate(TOP_LEVEL):
        indent = "            "
        lines.append(f'{indent}<a href="{href}"{active_attr(href, current)}>{label}</a>')
        if href == "dashboard.html":
            lines.append(f"{indent}<div class=\"dropdown\">")
            lines.append(f'{indent}    <button class="dropbtn">Services '
                         '<i class="fas fa-chevron-down"></i></button>')
            lines.append(f'{indent}    <div class="dropdown-content">')
            for group_name, items in SERVICES_GROUPS:
                lines.append(f'{indent}        <div class="dropdown-group-label">'
                             f'{group_name}</div>')
                for service_href, service_label in items:
                    lines.append(f'{indent}        <a href="{service_href}"'
                                 f'{active_attr(service_href, current)}>{service_label}</a>')
            lines.append(f"{indent}    </div>")
            lines.append(f"{indent}</div>")
    lines.append("        </nav>")
    return "\n".join(lines)


def main() -> int:
    apply = "--apply" in sys.argv
    changed, same, skipped = [], [], []
    for path in sorted(glob.glob("*.html")):
        html = open(path, encoding="utf-8").read()
        match = find_nav(html)
        if not match:
            skipped.append(path)
            continue
        replacement = render(path)
        start, end = match
        if html[start:end] == replacement:
            same.append(path)
            continue
        changed.append(path)
        if apply:
            open(path, "w", encoding="utf-8").write(
                html[:start] + replacement + html[end:])

    print(f"{'updated' if apply else 'would update'}: {len(changed)}")
    print(f"already canonical: {len(same)}")
    if skipped:
        print("no <nav class=\"top-nav\"> found (needs a manual look):")
        for path in skipped:
            print("  -", path)
    if changed and not apply:
        print("run with --apply to rewrite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
