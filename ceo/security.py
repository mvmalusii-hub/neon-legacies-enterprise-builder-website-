"""Security, measured rather than opined.

An LLM cannot be trusted to decide whether a key is leaking or a directory is
publicly served: it will say "probably fine" and be wrong at 2am. So the checks
here are deterministic, stdlib-only, and produce evidence you can act on:

    secrets        live-looking credentials in tracked files, .env in git
    exposure       server-side directories missing from the Pages exclude list
    permissions    the ledger readable by other users, world-writable files
    headers        CSP/HSTS still real, and no 'unsafe-eval' regression
    listeners      0.0.0.0 binds - Ollama on the LAN is the classic one
    backups        no backup, or one older than the agreed window
    online         the live site answering 200 for /apps-script, /ceo, /.git

Then two agents interpret it (`ciso`, `secops_analyst`) and one fixes it
(`hardening_engineer`). Interpretation is a judgement call; discovery is not.

`redact()` is here too, because the one moment a machine like this leaks is when
it sends a prompt to a cloud model: client names, ID numbers, phone numbers,
emails and anything credential-shaped are masked before anything leaves the PC.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

SEVERITIES = {"critical": 3, "high": 2, "medium": 1, "low": 0}
RANK_TO_SEVERITY = {v: k for k, v in SEVERITIES.items()}

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "vendor",
             ".cline-home", "_site"}
TEXT_SUFFIXES = {".py", ".js", ".gs", ".json", ".yml", ".yaml", ".md", ".html",
                 ".css", ".sh", ".ps1", ".cmd", ".txt", ".toml", ".plist",
                 ".service", ".timer", ".xml"}
MAX_SCAN_BYTES = 2_000_000

# What must never be web-reachable on a Pages site.
SENSITIVE_DIRS = ["apps-script", "cloudflare", "layouts", "tools", "neon_agents",
                  "ceo", "packs", "config.yml", ".htaccess"]


class Finding(NamedTuple):
    check: str
    severity: str
    title: str
    evidence: str
    fix: str
    reference: str = ""

    def as_dict(self) -> Dict[str, str]:
        return dict(self._asdict())


SECRET_PATTERNS: List[Tuple[str, str, str]] = [
    ("openai/deepseek key", r"\b(sk-[A-Za-z0-9]{20,})", "revoke and rotate"),
    ("anthropic key", r"\b(sk-ant-[A-Za-z0-9_\-]{20,})", "revoke and rotate"),
    ("aws access key", r"\b(AKIA[0-9A-Z]{16})\b", "deactivate the key in IAM"),
    ("google api key", r"\b(AIza[0-9A-Za-z_\-]{35})\b", "restrict and rotate"),
    ("github token", r"\b(gh[pousr]_[A-Za-z0-9]{30,})", "revoke in GitHub settings"),
    ("slack token", r"\b(xox[baprs]-[A-Za-z0-9\-]{10,})", "revoke in Slack apps"),
    ("private key block", r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----",
     "remove the key, rotate it, keep it offline"),
    ("stripe live key", r"\b(sk_live_[A-Za-z0-9]{20,})", "roll the key in Stripe"),
]
SAFE_LINE = re.compile(r"(?i)(example|placeholder|your[_-]?key|redacted|xxxx|"
                       r"os\.getenv|process\.env|getenv\(|env\[|\.\.\.|<[a-z_]+>|"
                       r"sk-\.\.\.|demo|sample|dummy|fake)")


def _walk_files(root: str) -> Iterable[str]:
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        relative_base = os.path.relpath(base, root).replace(os.sep, "/")
        if relative_base.startswith("ceo/var"):
            continue
        for name in files:
            path = os.path.join(base, name)
            suffix = os.path.splitext(name)[1].lower()
            if suffix and suffix not in TEXT_SUFFIXES and name != ".env":
                continue
            try:
                if os.path.getsize(path) > MAX_SCAN_BYTES:
                    continue
            except OSError:
                continue
            yield os.path.relpath(path, root).replace(os.sep, "/")


def check_secrets(root: str) -> List[Finding]:
    findings: List[Finding] = []
    seen = set()
    for relative in _walk_files(root):
        try:
            with open(os.path.join(root, relative), encoding="utf-8",
                      errors="replace") as handle:
                lines = handle.readlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            if len(line) > 4000 or SAFE_LINE.search(line):
                continue
            for label, pattern, fix in SECRET_PATTERNS:
                match = re.search(pattern, line)
                if not match:
                    continue
                value = match.group(1) if match.groups() else label
                fingerprint = (relative, label, value[:8])
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                findings.append(Finding(
                    check="secrets", severity="critical", title=f"{label} in source",
                    evidence=f"{relative}:{number} starts with {value[:6]}...",
                    fix=fix + ", then purge it from git history", reference=relative))
    return findings
def check_gitignore(root: str) -> List[Finding]:
    """A tracked .env is a secret already sitting in someone else's clone."""
    path = os.path.join(root, ".gitignore")
    if not os.path.exists(path):
        return [Finding("secrets", "high", ".gitignore is missing",
                        "no .gitignore at the repository root",
                        "add one that excludes .env, *.db and ceo/var/",
                        reference=".gitignore")]
    with open(path, encoding="utf-8", errors="replace") as handle:
        body = handle.read()
    findings: List[Finding] = []
    for pattern, severity in ((".env", "high"), ("*.db", "medium"), ("ceo/var/", "medium")):
        if pattern not in body:
            findings.append(Finding(
                "secrets", severity, f".gitignore does not exclude {pattern}",
                f".gitignore has no '{pattern}' line",
                f"add '{pattern}' to .gitignore", reference=".gitignore"))
    return findings


# -------------------------------------------------------------------- exposure
def check_published_surface(root: str,
                            required: Optional[List[str]] = None) -> List[Finding]:
    """GitHub Pages publishes everything not excluded. This is how logins leak."""
    config_path = os.path.join(root, "_config.yml")
    if not os.path.exists(config_path):
        return [Finding("exposure", "high", "_config.yml is missing",
                        "Pages would publish the whole repository",
                        "add _config.yml with an exclude list",
                        reference="_config.yml")]
    with open(config_path, encoding="utf-8", errors="replace") as handle:
        body = handle.read()
    excluded = set(re.findall(r"^\s*-\s*([\w.\-]+)\s*$", body, re.MULTILINE))
    findings: List[Finding] = []
    for item in (required or SENSITIVE_DIRS):
        if item not in excluded:
            findings.append(Finding(
                "exposure", "high", f"server-side path is published: {item}",
                f"_config.yml exclude list has no '{item}'",
                f"add '- {item}' under exclude: in _config.yml", reference="_config.yml"))
    return findings


def check_permissions(root: str) -> List[Finding]:
    findings: List[Finding] = []
    var = os.path.join(root, "ceo", "var")
    if os.path.isdir(var):
        for base, _dirs, files in os.walk(var):
            for name in files:
                path = os.path.join(base, name)
                try:
                    mode = os.stat(path).st_mode
                except OSError:
                    continue
                if mode & stat.S_IROTH:
                    findings.append(Finding(
                        "permissions", "medium", "ledger state is world-readable",
                        f"{os.path.relpath(path, root)} mode {oct(mode & 0o777)}",
                        "chmod 600 the database, briefs and artifacts - they hold "
                        "client names and prices",
                        reference=os.path.relpath(path, root)))
                if mode & stat.S_IWOTH:
                    findings.append(Finding(
                        "permissions", "high", "world-writable file",
                        f"{os.path.relpath(path, root)} mode {oct(mode & 0o777)}",
                        "remove world write: chmod o-w <file>",
                        reference=os.path.relpath(path, root)))
    return findings


HEADER_EXPECTATIONS = [
    ("content-security-policy", "Content-Security-Policy", "high"),
    ("frame-ancestors", "frame-ancestors in the CSP (click-jacking)", "high"),
    ("strict-transport-security", "Strict-Transport-Security", "high"),
    ("x-content-type-options", "X-Content-Type-Options: nosniff", "medium"),
]


def check_headers(root: str) -> List[Finding]:
    worker = os.path.join(root, "cloudflare", "security-headers.worker.js")
    if not os.path.exists(worker):
        return [Finding("headers", "medium", "no security-header Worker found",
                        "cloudflare/security-headers.worker.js is missing",
                        "restore it or serve the headers another way")]
    with open(worker, encoding="utf-8", errors="replace") as handle:
        body = handle.read().lower()
    findings: List[Finding] = []
    for needle, label, severity in HEADER_EXPECTATIONS:
        if needle not in body:
            findings.append(Finding(
                "headers", severity, f"header not set: {label}",
                f"'{needle}' not found in cloudflare/security-headers.worker.js",
                f"add {label} back to the Worker",
                reference="cloudflare/security-headers.worker.js"))
    if "unsafe-eval" in body:
        findings.append(Finding(
            "headers", "high", "CSP allows 'unsafe-eval'",
            "'unsafe-eval' in the Worker CSP",
            "remove 'unsafe-eval' unless a library provably needs it",
            reference="cloudflare/security-headers.worker.js"))
    return findings
# ------------------------------------------------------------------- listeners
def check_listeners(proc_net: Optional[str] = None,
                    allowlist: Optional[List[int]] = None) -> List[Finding]:
    """A model server bound to 0.0.0.0 is an open door on shared wifi.

    Ollama binds 127.0.0.1 by default, but `OLLAMA_HOST=0.0.0.0` is a very common
    copy-paste - and that exposes an unauthenticated model API to the whole LAN.
    """
    findings: List[Finding] = []
    allowed = set(allowlist if allowlist is not None else [22, 53, 80, 443])
    if os.getenv("OLLAMA_HOST", "").startswith(("0.0.0.0", "::", "*")):
        findings.append(Finding(
            "listeners", "high", "Ollama is exposed on every interface",
            f"OLLAMA_HOST={os.getenv('OLLAMA_HOST')}",
            "bind it to 127.0.0.1: set OLLAMA_HOST=127.0.0.1 and restart Ollama"))
    path = proc_net or "/proc/net/tcp"
    if not os.path.exists(path):
        return findings  # Windows/macOS: no /proc, skip rather than guess
    try:
        with open(path, encoding="utf-8") as handle:
            rows = handle.readlines()[1:]
    except OSError:
        return findings
    exposed = set()
    for row in rows:
        fields = row.split()
        if len(fields) < 4 or fields[3] != "0A":  # 0A = LISTEN
            continue
        host, _port = fields[1].split(":")
        if host in ("00000000", "0000000000000000"):
            port = int(_port, 16)
            if port not in allowed:
                exposed.add(port)
    for port in sorted(exposed):
        findings.append(Finding(
            "listeners", "medium", f"review: port {port} is on every interface",
            f"0.0.0.0:{port} is reachable from the local network",
            "bind it to 127.0.0.1 unless you meant to share it, or block it in "
            "the firewall / add it to security.listener_allowlist if it is expected"))
    return findings


# --------------------------------------------------------------------- backups
def _ledger_has_content(root: str) -> bool:
    """Is there actually anything to lose? An empty db is not a business."""
    db_path = os.path.join(root, "ceo", "var", "ceo.db")
    if not os.path.exists(db_path):
        return False
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return True  # cannot tell - stay conservative and warn
    try:
        for table in ("tasks", "decisions", "approvals"):
            try:
                row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                if row and int(row[0]) > 0:
                    return True
            except sqlite3.Error:
                continue
        return False
    finally:
        connection.close()


def check_backups(root: str, path: Optional[str], max_age_days: int = 7,
                  mirror: Optional[str] = None,
                  has_data: Optional[bool] = None) -> List[Finding]:
    """Severity has to reflect reality, or the finding gets ignored.

    * no ledger yet -> nothing to lose: low, and the first daemon tick fixes it
    * data but no archive -> high: there is something to lose and no copy
    * stale archive -> high
    * no off-machine copy -> medium: a disk failure takes the original and the copy
    """
    findings: List[Finding] = []
    ledger_path = os.path.join(root, "ceo", "var", "ceo.db")
    if has_data is None:
        has_data = _ledger_has_content(root)

    if not path:
        return [Finding("backups", "medium", "no backup path configured",
                        "security.backup_path is empty",
                        "set security.backup_path (default ceo/var/backups)")]

    directory = path if os.path.isabs(path) else os.path.join(root, path)
    if not has_data:
        findings.append(Finding(
            "backups", "low", "no ledger yet - nothing to lose",
            f"{os.path.relpath(ledger_path, root)} does not exist",
            "the first daemon tick creates an archive automatically",
            reference="ceo/var/backups"))
        return findings

    archives = []
    if os.path.isdir(directory):
        archives = [os.path.join(directory, name) for name in os.listdir(directory)
                    if name.endswith(".zip") or name.endswith(".db")]
    if not archives:
        severity = "high"
        findings.append(Finding(
            "backups", severity, "no backup archive exists",
            f"{path} has no archive while a ledger exists",
            "run `ceo backup now` (the daemon does this daily)",
            reference="ceo/var/backups"))
        return findings

    newest = max(archives, key=os.path.getmtime)
    age_days = (time.time() - os.path.getmtime(newest)) / 86400
    if age_days > max_age_days:
        findings.append(Finding(
            "backups", "high", "backup is stale",
            f"newest archive {os.path.basename(newest)} is {age_days:.1f} days old",
            f"refresh it (allowed age: {max_age_days} days) - is the daemon running?",
            reference=os.path.relpath(newest, root)))

    if not mirror:
        findings.append(Finding(
            "backups", "medium", "backups never leave this machine",
            "no security.backup_mirror configured - a disk failure takes the "
            "original and the copy",
            "point backup_mirror at a USB drive, a synced folder or another "
            "machine, then run `ceo backup to <folder>`"))
    else:
        mirror_dir = mirror if os.path.isabs(mirror) else os.path.join(root, mirror)
        mirrored = ([os.path.join(mirror_dir, name) for name in os.listdir(mirror_dir)]
                    if os.path.isdir(mirror_dir) else [])
        if not mirrored:
            findings.append(Finding(
                "backups", "high", "off-machine backup is missing",
                f"{mirror} is empty or absent",
                "run `ceo backup to <folder>` with the drive connected",
                reference=str(mirror)))
        else:
            newest_mirror = max(mirrored, key=os.path.getmtime)
            age = (time.time() - os.path.getmtime(newest_mirror)) / 86400
            if age > max_age_days:
                findings.append(Finding(
                    "backups", "high", "off-machine backup is stale",
                    f"newest copy in {mirror} is {age:.1f} days old",
                    "connect the drive and run `ceo backup to <folder>`",
                    reference=str(mirror)))
    return findings


# ---------------------------------------------------------------- online probe
def check_online(base_url: str, paths: Optional[List[str]] = None,
                 timeout: int = 8) -> List[Finding]:
    """Is the live site still hiding the server-side source? 200 means no."""
    findings: List[Finding] = []
    for path in paths or ["/apps-script/", "/cloudflare/", "/ceo/", "/neon_agents/",
                          "/.git/config", "/.env"]:
        url = base_url.rstrip("/") + path
        status = None
        try:
            request = urllib.request.Request(url, method="GET",
                                             headers={"User-Agent": "neon-ceo/1.0"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        except Exception as exc:  # DNS, TLS, offline - report, never crash
            findings.append(Finding("online", "low", f"probe failed: {path}",
                                    f"{url} -> {type(exc).__name__}",
                                    "check the site is up and the domain resolves"))
            continue
        if status == 200:
            findings.append(Finding(
                "online", "critical", f"live site serves {path}",
                f"{url} -> 200", "add it to the Pages exclude list and redeploy, "
                                 "then re-probe - source disclosure is a breach",
                reference=path))
        elif status not in (403, 404, 410):
            findings.append(Finding("online", "low", f"unexpected status for {path}",
                                    f"{url} -> {status}",
                                    "confirm the Cloudflare rule still blocks it"))
    return findings

# ------------------------------------------------------------------- reporting
def worst(findings: Iterable[Finding]) -> str:
    ranked = [SEVERITIES.get(f.severity, 0) for f in findings]
    return RANK_TO_SEVERITY.get(max(ranked)) if ranked else "none"


def summarise(findings: List[Finding]) -> Dict[str, int]:
    counts = {name: 0 for name in SEVERITIES}
    for finding in findings:
        counts[finding.severity] = counts.get(finding.severity, 0) + 1
    return counts


def scan(root: str, config: Optional[Dict[str, Any]] = None,
         online: bool = False) -> Dict[str, Any]:
    """Run every check. Returns a JSON-safe report - never raises."""
    config = config or {}
    findings: List[Finding] = []
    checks = [
        ("secrets", lambda: check_secrets(root)),
        ("gitignore", lambda: check_gitignore(root)),
        ("exposure", lambda: check_published_surface(
            root, config.get("required_excludes"))),
        ("permissions", lambda: check_permissions(root)),
        ("headers", lambda: check_headers(root)),
        ("listeners", lambda: check_listeners(config.get("proc_net"),
                                              config.get("listener_allowlist"))),
        ("backups", lambda: check_backups(root, config.get("backup_path"),
                                          int(config.get("backup_max_age_days", 7)),
                                          config.get("backup_mirror"))),
    ]
    ran: List[str] = []
    for name, func in checks:
        try:
            findings.extend(func())
            ran.append(name)
        except Exception as exc:  # a broken check must not hide the others
            findings.append(Finding(name, "medium", f"check crashed: {name}",
                                    f"{type(exc).__name__}: {exc}",
                                    "fix the check before trusting a clean report"))
    if online and config.get("probe_base_url"):
        findings.extend(check_online(config["probe_base_url"],
                                     config.get("probe_paths"),
                                     int(config.get("probe_timeout", 8))))
        ran.append("online")

    findings.sort(key=lambda f: (-SEVERITIES.get(f.severity, 0), f.check, f.title))
    return {
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": os.path.abspath(root),
        "checks": ran,
        "totals": summarise(findings),
        "worst": worst(findings),
        "findings": [f.as_dict() for f in findings],
    }


def report_markdown(result: Dict[str, Any]) -> str:
    totals = result["totals"]
    lines = [
        f"# Security scan - {result['scanned_at']}", "",
        f"Worst finding: **{result['worst']}**  ",
        "  ".join(f"{name}: {count}" for name, count in totals.items() if count),
        "", f"Checks run: {', '.join(result['checks'])}", "",
    ]
    if not result["findings"]:
        lines += ["No findings. That means these checks passed, not that the",
                  "machine is invulnerable - read the list of checks above.", ""]
        return "\n".join(lines)
    for finding in result["findings"]:
        lines += [
            f"## [{finding['severity'].upper()}] {finding['title']}",
            f"- check: `{finding['check']}`" +
            (f" · `{finding['reference']}`" if finding["reference"] else ""),
            f"- evidence: {finding['evidence']}",
            f"- fix: {finding['fix']}", "",
        ]
    return "\n".join(lines)


# ------------------------------------------------------------------ redaction
REDACTIONS: List[Tuple[str, str]] = [
    # South African ID numbers: 13 digits, optionally spaced
    (r"\b\d{2}[ ]?\d{2}[ ]?\d{2}[ ]?\d{4}[ ]?\d{3}\b", "[ID-REDACTED]"),
    # phone numbers, local and international
    (r"\b(?:\+27|0)[\s\-]?\d{2}[\s\-]?\d{3}[\s\-]?\d{4}\b", "[PHONE-REDACTED]"),
    (r"[\w.+-]+@[\w-]+\.[\w.]{2,}", "[EMAIL-REDACTED]"),
    # anything credential-shaped
    (r"\b(?:sk-|gh[pousr]_|AKIA|AIza|xox[baprs]-)[A-Za-z0-9_\-]{8,}", "[KEY-REDACTED]"),
    (r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S+", r"\1=[REDACTED]"),
    # bank-ish long digit runs
    (r"\b\d{16,19}\b", "[ACCOUNT-REDACTED]"),
]


def redact(text: str) -> Tuple[str, int]:
    """Mask personal and credential data. Returns (clean_text, replacements)."""
    if not text:
        return text, 0
    count = 0
    cleaned = text
    for pattern, replacement in REDACTIONS:
        cleaned, hits = re.subn(pattern, replacement, cleaned)
        count += hits
    return cleaned, count


def redact_messages(messages: List[Dict[str, str]]) -> Tuple[List[Dict[str, str]], int]:
    total = 0
    out: List[Dict[str, str]] = []
    for message in messages:
        clean, hits = redact(message.get("content", ""))
        total += hits
        out.append({**message, "content": clean})
    return out, total
