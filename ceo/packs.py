"""Industry packs: the thing a client actually receives.

`admin_manager` is measured on one number - "document counts match the published
roadmap" - so the pack is generated from the same table the website publishes
(`neon_agents/agents/neon_industries.json`). If the count in that table changes,
`validate` fails until the pack is brought back in line. No pack can quietly
become 83 documents while the site sells 84.

A pack is four files a client can use without asking a question:

    00-COVER-AND-SCOPE.md   what is included, what is not, what needs a signature
    01-DOCUMENT-ROADMAP.md  every document, numbered, grouped, with who owns it
    02-FILE-STRUCTURE.md    the folder tree and the naming convention
    03-INDEX.csv            the same list as a spreadsheet for the client's tracker

Statuses are the honesty mechanism, because we draft documents - we do not
certify them:

    draft     Neon Legacies drafts it
    form      blank template the client fills in
    register  a log the client keeps running
    sign      needs the client's signature or stamp
    pro       needs a lawyer, accountant, engineer, doctor or other professional
    evidence  the client must supply the certificate/licence itself
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "neon_agents", "agents", "neon_industries.json")
PACKS = os.path.join(ROOT, "packs")

KINDS = ("policy", "plan", "procedure", "register", "form", "report",
         "certificate", "letter", "manual")
STATUSES = ("draft", "form", "register", "sign", "pro", "evidence")
FORBIDDEN = re.compile(r"(?i)\b(guaranteed|approved by us|certified by neon|"
                       r"legally binding advice|100% compliant)\b")

DISCLAIMER = """\
> **Scope.** Neon Legacies Enterprise Builder provides administrative and
> documentation support only. This pack is a document roadmap, a filing structure
> and drafting support - it is not legal, accounting, tax, engineering or clinical
> advice. Items marked **PRO** must be completed or reviewed by a registered
> professional. Government filing fees, licences and registrations are paid
> directly by the client. Regulations and municipal requirements change: confirm
> the current version of any Act, regulation or by-law before relying on it.
> Nothing is submitted on the client's behalf without written approval.
"""


class Row(NamedTuple):
    category: str
    document: str
    kind: str
    status: str

    def as_dict(self) -> Dict[str, str]:
        return dict(self._asdict())


CORE_KIND: Dict[str, Tuple[str, str]] = {
    "CIPC CoR14.1": ("form", "pro"),
    "MOI": ("form", "pro"),
    "CIPC CoR14.3": ("form", "pro"),
    "SARS tax registration": ("form", "evidence"),
    "Tax Compliance Status (TCS)": ("certificate", "evidence"),
    "EMP501": ("form", "pro"),
    "IRP6 provisional tax": ("form", "pro"),
    "VAT registration": ("form", "evidence"),
    "COIDA registration": ("certificate", "evidence"),
    "Letter of Good Standing (LOGS)": ("certificate", "evidence"),
    "UIF registration": ("form", "evidence"),
    "ROE submission": ("form", "pro"),
    "B-BBEE affidavit": ("certificate", "pro"),
    "B-BBEE certificate": ("certificate", "pro"),
    "POPIA documentation": ("policy", "draft"),
    "employment contracts": ("form", "pro"),
    "risk assessment": ("form", "draft"),
    "insurance certificate": ("certificate", "evidence"),
}


def load_industries(path: str = DATA) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return {"early-childhood-development-ecd": "ecd"}.get(slug, slug)


def core_rows(data: Dict[str, Any]) -> List[Row]:
    rows: List[Row] = []
    for name in data.get("document_names", []):
        kind, status = CORE_KIND.get(name, ("policy", "draft"))
        rows.append(Row("Core compliance", name, kind, status))
    return rows
def read_tsv(path: str) -> List[Row]:
    rows: List[Row] = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [part.strip() for part in line.split("\t")]
            if len(parts) < 2:
                raise ValueError(f"{os.path.basename(path)}:{number} needs at least "
                                 "category<TAB>document")
            category, document = parts[0], parts[1]
            kind = parts[2] if len(parts) > 2 and parts[2] else "policy"
            status = parts[3] if len(parts) > 3 and parts[3] else "draft"
            rows.append(Row(category, document, kind, status))
    return rows


def has_data(industry: str) -> bool:
    """False when only the 18 core documents exist - i.e. not written yet."""
    return os.path.exists(os.path.join(PACKS, slugify(industry), "documents.tsv"))


def pack_rows(industry: str, data: Optional[Dict[str, Any]] = None
              ) -> Tuple[List[Row], Dict[str, Any]]:
    data = data or load_industries()
    meta = data["industries"][industry]
    extras_path = os.path.join(PACKS, slugify(industry), "documents.tsv")
    extras = read_tsv(extras_path) if os.path.exists(extras_path) else []
    return core_rows(data) + extras, meta


def validate(industry: str, data: Optional[Dict[str, Any]] = None) -> List[str]:
    """Every reason a pack must not be delivered - empty list means safe."""
    data = data or load_industries()
    problems: List[str] = []
    rows, meta = pack_rows(industry, data)
    published = int(meta["roadmap_size"])

    if len(rows) != published:
        delta = published - len(rows)
        problems.append(f"{industry}: {len(rows)} documents, published roadmap is "
                        f"{published} ({'add' if delta > 0 else 'remove'} {abs(delta)})")

    seen: Dict[str, int] = {}
    for row in rows:
        seen[row.document.lower()] = seen.get(row.document.lower(), 0) + 1
    for document, count in sorted(seen.items()):
        if count > 1:
            problems.append(f"{industry}: duplicate document '{document}' x{count}")

    for row in rows:
        if row.kind not in KINDS:
            problems.append(f"{industry}: '{row.document}' has unknown kind "
                            f"'{row.kind}' (use {', '.join(KINDS)})")
        if row.status not in STATUSES:
            problems.append(f"{industry}: '{row.document}' has unknown status "
                            f"'{row.status}' (use {', '.join(STATUSES)})")
        if FORBIDDEN.search(row.document):
            problems.append(f"{industry}: '{row.document}' makes a claim we cannot "
                            "support")
        if not row.category:
            problems.append(f"{industry}: '{row.document}' has no category")

    haystack = " ".join(f"{row.category} {row.document}".lower() for row in rows)
    for licence in meta.get("sector_licences", []):
        if not _represented(licence, haystack):
            problems.append(f"{industry}: sector licence '{licence}' is not "
                            "represented in the roadmap")
    return problems


# Words that appear in almost every roadmap, so matching on them would pass a
# licence that no document actually covers.
LICENCE_NOISE = {"licence", "license", "registration", "certificate", "permit",
                 "compliance", "approval", "council", "department", "facility",
                 "practitioner", "goods", "consumer"}


def _represented(licence: str, haystack: str) -> bool:
    """At least one distinctive word of the licence appears in the roadmap."""
    tokens = [t for t in re.split(r"[^a-z0-9]+", licence.lower())
              if len(t) >= 4 and t not in LICENCE_NOISE]
    for token in tokens:
        if token in haystack or (token.endswith("s") and token[:-1] in haystack):
            return True
    return False


STATUS_LEGEND = {
    "draft": "Neon Legacies drafts it",
    "form": "blank template, client completes",
    "register": "log the client keeps running",
    "sign": "needs the client's signature or stamp",
    "pro": "needs a registered professional",
    "evidence": "client supplies the certificate/licence",
}

PRICE_HINT = {
    "file_structure": "R600 - R800 (file directory structure)",
    "roadmap": "R950 - R1,200 (roadmap + policy pack)",
    "compliance": "R6,000 (full compliance pack, one-off)",
}


def _by_category(rows: List[Row]) -> Dict[str, List[Row]]:
    grouped: Dict[str, List[Row]] = {}
    for row in rows:
        grouped.setdefault(row.category, []).append(row)
    return grouped


def render_cover(industry: str, rows: List[Row], meta: Dict[str, Any]) -> str:
    grouped = _by_category(rows)
    counts = {status: 0 for status in STATUSES}
    for row in rows:
        counts[row.status] += 1
    licences = meta.get("sector_licences", [])
    lines = [
        f"# {industry} document pack",
        "",
        f"**{len(rows)} documents** in {len(grouped)} categories, prepared by Neon "
        "Legacies Enterprise Builder (Pty) Ltd.",
        "",
        "## What you are getting",
        "",
        "1. `01-DOCUMENT-ROADMAP.md` - every document you need, numbered, grouped, "
        "with the owner of each step.",
        "2. `02-FILE-STRUCTURE.md` - the folder tree and naming convention to file "
        "them so an auditor or funder can find anything in under a minute.",
        "3. `03-INDEX.csv` - the same list as a spreadsheet for your tracker.",
        "",
        "## How to read the status column",
        "",
    ]
    lines += [f"- **{status}** - {text} ({counts[status]})"
              for status, text in STATUS_LEGEND.items()]
    lines += [
        "",
        f"**{counts['pro']} of {len(rows)} items need a professional or a body.** "
        "That is the honest number, and it is why this pack is documentation support "
        "and not a promise of compliance.",
        "",
        "## Sector licences that sit outside this pack",
        "",
    ]
    lines += [f"- {licence}" for licence in licences] or ["- none recorded for this sector"]
    lines += [
        "",
        "## Price",
        "",
        f"- This roadmap plus the filing structure: {PRICE_HINT['roadmap']}",
        f"- File directory structure on its own: {PRICE_HINT['file_structure']}",
        f"- Full compliance pack (all documents drafted): {PRICE_HINT['compliance']}",
        "",
        "Government filing fees are paid directly by the client. No hourly billing.",
        "",
        "## What is not included",
        "",
        "- No submission to CIPC, SARS, the Department of Health, CIDB, NHBRC, a "
        "municipality or any regulator on your behalf.",
        "- No legal, accounting, tax, engineering or clinical opinion.",
        "- No signature, stamp or certification - those stay with you and your "
        "professional.",
        "",
        DISCLAIMER,
    ]
    return "\n".join(lines) + "\n"


def render_roadmap(industry: str, rows: List[Row], meta: Dict[str, Any]) -> str:
    grouped = _by_category(rows)
    lines = [
        f"# {industry} - document roadmap ({len(rows)} documents)",
        "",
        "Work top to bottom. Items marked **pro** or **sign** block delivery to a "
        "client or a funder until they are done; **evidence** items are yours to "
        "obtain and keep current.",
        "",
    ]
    number = 0
    for category, entries in grouped.items():
        lines += ["", f"### {category}", "", "| # | Document | Kind | Status |",
                  "|---|---|---|---|"]
        for row in entries:
            number += 1
            lines.append(f"| {number} | {row.document} | {row.kind} | {row.status} |")
    lines += ["", f"**Total: {number} documents.**", ""]
    return "\n".join(lines)


def _short(text: str, limit: int = 55) -> str:
    """A folder name short enough to survive a Windows path, still readable."""
    slug = slugify(text)
    if len(slug) <= limit:
        return slug
    return slug[:limit].rsplit("-", 1)[0]


def render_file_structure(industry: str, rows: List[Row], meta: Dict[str, Any]) -> str:
    grouped = _by_category(rows)
    slug = slugify(industry)
    lines = [
        f"# {industry} - file directory structure",
        "",
        "Create this once, then every document has exactly one home. Numbered "
        "folders keep the order stable on Windows, macOS, Google Drive and a "
        "server, and the client can hand the whole folder to an auditor.",
        "",
        "```",
        f"{industry.replace(' ', '-')}-compliance/",
    ]
    for index, (category, entries) in enumerate(grouped.items(), 1):
        lines.append(f"  {index:02d}-{slugify(category)}/")
        for row in entries[:2]:
            name = _short(row.document)
            lines.append(f"    {name}/"
                         f"{slugify(industry)}-{name}-YYYY-MM-DD.pdf")
        if len(entries) > 2:
            lines.append(f"    ... {len(entries) - 2} more")
    lines += [
        "  99-archive/",
        "  _INDEX/",
        "    document-register.csv",
        "```",
        "",
        "## Naming convention",
        "",
        "```",
        "<industry>-<document>-<YYYY-MM-DD>-<version>.<ext>",
        f"{slug}-health-and-safety-policy-2026-03-10-v1.pdf",
        f"{slug}-site-diary-2026-03-10-v1.xlsx",
        "```",
        "",
        "- **lowercase, hyphens, no spaces** - survives email, Drive and every script",
        "- **date is the issue date, not the upload date**",
        "- **bump the version, never overwrite** a signed document",
        "- one document = one file; a scan and its original live in the same folder",
        "",
        "## Register",
        "",
        "Keep `_INDEX/document-register.csv` updated - it is the file an auditor "
        "asks for first, and the same list is supplied as `03-INDEX.csv`.",
        "",
        DISCLAIMER,
    ]
    return "\n".join(lines) + "\n"


def render_index(rows: List[Row]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["no", "category", "document", "kind", "status", "owner_note"])
    for number, row in enumerate(rows, 1):
        writer.writerow([number, row.category, row.document, row.kind, row.status,
                         STATUS_LEGEND.get(row.status, "")])
    return buffer.getvalue()


def resolve_industry(name: str, data: Optional[Dict[str, Any]] = None) -> str:
    """Accept 'Construction', 'construction' or 'construction-' from the shell."""
    data = data or load_industries()
    industries = data["industries"]
    if name in industries:
        return name
    wanted = slugify(name)
    for candidate in industries:
        if slugify(candidate) == wanted:
            return candidate
    raise SystemExit(f"unknown industry '{name}'. Try: "
                     + ", ".join(slugify(i) for i in industries))


def cli(args) -> int:
    """`ceo packs list|validate|build` - kept here so packs work without the daemon."""
    data = load_industries()
    names = list(data["industries"]) if getattr(args, "all", False) else \
        [resolve_industry(args.industry, data)]

    if args.action == "list":
        for name in names:
            rows, meta = pack_rows(name, data)
            problems = validate(name, data)
            state = ("ready" if not problems
                     else "not started" if not has_data(name)
                     else f"{len(problems)} problem(s)")
            print(f"{slugify(name):<22} {len(rows):>3}/{meta['roadmap_size']:<3} "
                  f"{len(_by_category(rows)):>2} categories  {state}")
        return 0

    if args.action == "validate":
        failed = 0
        for name in names:
            problems = validate(name, data)
            rows, meta = pack_rows(name, data)
            if not has_data(name):
                print(f"todo {name}: no industry documents yet - core 18 only, "
                      f"published roadmap is {meta['roadmap_size']}")
                continue
            if problems:
                failed += 1
                print(f"FAIL {name} ({len(rows)}/{meta['roadmap_size']})")
                for problem in problems:
                    print(f"  - {problem}")
            else:
                print(f"ok   {name}: {len(rows)} documents, {meta['roadmap_size']} "
                      "published, sector licences covered")
        return 0 if failed == 0 else 1

    failed = 0
    for name in names:
        result = build(name, getattr(args, "out", None), getattr(args, "force", False))
        if result["ok"]:
            print(f"built {name}: {result['count']} documents, "
                  f"{result['categories']} categories -> {result['out']}")
        else:
            failed += 1
            print(f"REFUSED {name} - fix the roadmap before delivering it:")
            for problem in result["problems"]:
                print(f"  - {problem}")
    return 0 if failed == 0 else 1


def build(industry: str, out_dir: Optional[str] = None, force: bool = False
          ) -> Dict[str, Any]:
    """Validate, then write the four deliverables. Refuses to ship a bad pack."""
    problems = validate(industry)
    if problems:
        return {"ok": False, "industry": industry, "problems": problems}
    rows, meta = pack_rows(industry)
    target = out_dir or os.path.join(PACKS, slugify(industry), "build")
    os.makedirs(target, exist_ok=True)
    files = {
        "00-COVER-AND-SCOPE.md": render_cover(industry, rows, meta),
        "01-DOCUMENT-ROADMAP.md": render_roadmap(industry, rows, meta),
        "02-FILE-STRUCTURE.md": render_file_structure(industry, rows, meta),
        "03-INDEX.csv": render_index(rows),
    }
    written = []
    for name, content in files.items():
        path = os.path.join(target, name)
        if os.path.exists(path) and not force:
            with open(path, encoding="utf-8") as handle:
                if handle.read() == content:
                    written.append(path)
                    continue
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        written.append(path)
    return {"ok": True, "industry": industry, "count": len(rows),
            "categories": len(_by_category(rows)), "out": target, "files": written}
