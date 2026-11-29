"""Backups that can be restored, not merely created.

The first version of this copied `ceo.db` into `ceo/var/backups/` once a day. That
is worth having - it survives a bad `DELETE`, a corrupted file and a half-written
WAL - but it is not a backup strategy, for three reasons this module fixes:

1. **It only backed up the ledger.** The ledger points at artifacts
   (`ceo/var/outbox/...`) that are the actual client work and are *not* in git.
   Losing the disk would leave a beautifully intact index to nothing. So the
   archive now contains the database, the artifacts, the briefs and the security
   reports, plus a manifest and restore instructions.

2. **Nobody had ever restored one.** A backup you have not restored is a
   hypothesis. `verify()` extracts the newest archive into a temp folder, runs
   SQLite's own `PRAGMA integrity_check`, re-hashes the database against the
   manifest and counts the rows. The daemon does this weekly.

3. **Same disk is not off-site.** No credential-free tool can fix that. What it
   can do is make the gap explicit (a medium finding) and make the fix one
   command: `ceo backup to <folder>` copies the newest archive somewhere else -
   a USB stick, a synced folder, another drive. Configure `backup_mirror` and the
   daily job mirrors automatically, then the scanner checks the copy is fresh.

Everything here is standard library: `zipfile`, `hashlib`, `sqlite3`, `tempfile`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_PREFIX = "neon-ceo-"

RESTORE_TEXT = """\
NEON LEGACIES CEO - BACKUP

What is in this archive
    ceo.db            the ledger: tasks, runs, handoffs, approvals, decisions
    artifacts/        the work itself: outbox, briefs, security reports
    MANIFEST.json     counts, hashes, when and where it was made
    RESTORE.txt       this file

To restore on this machine
    1. Stop the daemon:            systemctl --user stop neon-ceo
       (Windows: schtasks /End /TN NeonCEO; macOS: launchctl unload ...)
    2. Keep the broken copy:       mv ceo/var ceo/var.broken
    3. Unzip this archive into the repository root, so that
       ceo/var/ceo.db and ceo/var/outbox/ land back in place.
    4. Fix ownership/permissions:  chmod 700 ceo/var && chmod 600 ceo/var/ceo.db
    5. Prove it opens:
           python3 -c "import sqlite3;c=sqlite3.connect('ceo/var/ceo.db');"
           python3 -m ceo.cli status
    6. Start the daemon again and check `python3 -m ceo.cli status --strict`.

The database is a snapshot taken with SQLite's backup API, so it is consistent
even if it was copied while the daemon was running.

No credentials or API keys are stored in the ledger. If you had a .env file, it
is NOT in this archive on purpose - keep it in your password manager.
"""


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _backup_dir(root: str, config: Dict[str, Any]) -> str:
    folder = (config or {}).get("backup_path") or "ceo/var/backups"
    return folder if os.path.isabs(folder) else os.path.join(root, folder)


def _counts(db_path: str) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return counts
    try:
        for table in ("tasks", "runs", "handoffs", "approvals", "decisions"):
            try:
                row = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                counts[table] = int(row[0]) if row else 0
            except sqlite3.Error:
                continue
    finally:
        connection.close()
    return counts


def _artifact_files(root: str) -> List[tuple]:
    """(absolute path, name inside the archive) for everything worth keeping."""
    wanted = []
    for name in ("outbox", "briefs", "security"):
        folder = os.path.join(root, "ceo", "var", name)
        if not os.path.isdir(folder):
            continue
        for base, _dirs, files in os.walk(folder):
            for filename in files:
                path = os.path.join(base, filename)
                if os.path.getsize(path) > 5_000_000:
                    continue
                relative = os.path.relpath(path, os.path.join(root, "ceo", "var"))
                wanted.append((path, os.path.join("artifacts", relative)))
    return wanted
def create(root: str, ledger, config: Optional[Dict[str, Any]] = None,
           when: Optional[datetime] = None) -> Dict[str, Any]:
    """One archive: consistent db snapshot + artifacts + manifest + restore notes."""
    config = config or {}
    moment = when or datetime.now()
    day = moment.strftime("%Y-%m-%d")
    directory = _backup_dir(root, config)
    os.makedirs(directory, exist_ok=True)
    for private in (directory,):
        try:
            os.chmod(private, 0o700)
        except OSError:
            pass

    archive = os.path.join(directory, f"{ARCHIVE_PREFIX}{day}.zip")
    temp_dir = tempfile.mkdtemp(prefix="ceo-backup-")
    snapshot = os.path.join(temp_dir, "ceo.db")
    try:
        ledger.backup_to(snapshot)
        counts = _counts(snapshot)
        manifest = {
            "created_at": moment.isoformat(timespec="seconds"),
            "root": os.path.abspath(root),
            "database_sha256": _sha256(snapshot),
            "counts": counts,
            "archive": os.path.basename(archive),
            "kept_days": int(config.get("backup_keep_days", 14)),
        }
        artifacts = _artifact_files(root)
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(snapshot, "ceo.db")
            for path, name in artifacts:
                try:
                    bundle.write(path, name)
                except OSError:
                    continue
            bundle.writestr("MANIFEST.json",
                            json.dumps(manifest, indent=2) + "\n")
            bundle.writestr("RESTORE.txt", RESTORE_TEXT)
        try:
            os.chmod(archive, 0o600)
        except OSError:
            pass
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    kept = rotate(directory, int(config.get("backup_keep_days", 14)), moment)
    mirrored = None
    mirror_path = config.get("backup_mirror")
    if mirror_path:
        target = mirror_path if os.path.isabs(mirror_path) else os.path.join(root, mirror_path)
        mirrored = mirror(archive, target)

    return {"ok": True, "archive": archive, "bytes": os.path.getsize(archive),
            "artifacts": len(artifacts), "counts": counts, "kept": kept,
            "mirrored": mirrored}


def rotate(directory: str, keep_days: int, now: Optional[datetime] = None) -> int:
    """Delete archives older than the window. Returns how many were removed."""
    moment = now or datetime.now()
    cutoff = moment.timestamp() - max(1, keep_days) * 86400
    removed = 0
    if not os.path.isdir(directory):
        return 0
    for name in sorted(os.listdir(directory)):
        if not (name.startswith(ARCHIVE_PREFIX) or name.startswith("ceo-")):
            continue
        path = os.path.join(directory, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError:
            continue
    return removed


def newest(directory: str) -> Optional[str]:
    if not os.path.isdir(directory):
        return None
    archives = [os.path.join(directory, name) for name in os.listdir(directory)
                if name.startswith(ARCHIVE_PREFIX) and name.endswith(".zip")]
    if not archives:
        return None
    return max(archives, key=os.path.getmtime)


def status(root: str, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    config = config or {}
    directory = _backup_dir(root, config)
    archive = newest(directory)
    mirror_path = config.get("backup_mirror")
    mirror_dir = None
    mirror_archive = None
    if mirror_path:
        mirror_dir = mirror_path if os.path.isabs(mirror_path) else os.path.join(root, mirror_path)
        mirror_archive = newest(mirror_dir)
    now = time.time()
    return {
        "folder": directory,
        "archive": archive,
        "age_hours": round((now - os.path.getmtime(archive)) / 3600, 1) if archive else None,
        "size_mb": round(os.path.getsize(archive) / 1024 / 1024, 2) if archive else None,
        "mirror_folder": mirror_dir,
        "mirror_archive": mirror_archive,
        "mirror_age_hours": (round((now - os.path.getmtime(mirror_archive)) / 3600, 1)
                             if mirror_archive else None),
        "off_machine": bool(mirror_archive),
    }


def verify(archive: Optional[str]) -> Dict[str, Any]:
    """Restore it into a temp folder and prove it works. The only real test."""
    if not archive or not os.path.exists(archive):
        return {"ok": False, "reason": "no archive to verify", "archive": archive}
    temp_dir = tempfile.mkdtemp(prefix="ceo-verify-")
    try:
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
            if "ceo.db" not in names:
                return {"ok": False, "reason": "archive has no ceo.db",
                        "archive": archive}
            bundle.extract("ceo.db", temp_dir)
            manifest = {}
            if "MANIFEST.json" in names:
                try:
                    manifest = json.loads(bundle.read("MANIFEST.json").decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    manifest = {}
        db_path = os.path.join(temp_dir, "ceo.db")

        digest = _sha256(db_path)
        expected = manifest.get("database_sha256")
        if expected and digest != expected:
            return {"ok": False, "archive": archive,
                    "reason": "database hash does not match the manifest "
                              "(the archive is damaged or was tampered with)"}

        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            counts = _counts(db_path)
        finally:
            connection.close()
        if str(integrity).lower() != "ok":
            return {"ok": False, "archive": archive,
                    "reason": f"integrity_check said {integrity!r}"}

        return {"ok": True, "archive": archive, "counts": counts,
                "artifacts": sum(1 for n in names if n.startswith("artifacts/")),
                "created_at": manifest.get("created_at"), "bytes": os.path.getsize(archive)}
    except zipfile.BadZipFile as exc:
        return {"ok": False, "archive": archive, "reason": f"not a zip: {exc}"}
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
# --- CONTINUE ---


def mirror(archive: str, target_dir: str) -> str:
    """Copy the newest archive somewhere else - USB, synced folder, second drive.

    Nothing here can invent an off-machine location, but once the operator names
    one, the daily job keeps it current and the scanner checks it is fresh.
    """
    os.makedirs(target_dir, exist_ok=True)
    destination = os.path.join(target_dir, os.path.basename(archive))
    shutil.copy2(archive, destination)
    for path in (target_dir, destination):
        try:
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
        except OSError:
            pass
    return destination
