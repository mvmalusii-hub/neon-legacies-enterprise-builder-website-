"""Backup tests: the only thing that matters is that a restore actually works.

Every test here answers a question an operator will ask at the worst possible
moment: "is there a copy, what is in it, and does it open?"
"""
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timedelta

from ceo import backup, security
from ceo.state import Ledger


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, "ceo", "var", "outbox", "2026-03-10"),
                    exist_ok=True)
        with open(os.path.join(self.root, "ceo", "var", "outbox", "2026-03-10",
                               "developer-t1.md"), "w", encoding="utf-8") as handle:
            handle.write("# a draft the client is paying for\n")
        self.ledger = Ledger(os.path.join(self.root, "ceo", "var", "ceo.db"))
        self.ledger.enqueue(agent="developer", division="engineering", title="real work")
        self.config = {"backup_path": "ceo/var/backups", "backup_keep_days": 14}

    def tearDown(self):
        self.ledger.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_archive_contains_the_ledger_artifacts_and_instructions(self):
        result = backup.create(self.root, self.ledger, self.config)
        self.assertTrue(result["ok"])
        with zipfile.ZipFile(result["archive"]) as bundle:
            names = bundle.namelist()
        self.assertIn("ceo.db", names)
        self.assertIn("MANIFEST.json", names)
        self.assertIn("RESTORE.txt", names)
        self.assertTrue(any(n.startswith("artifacts/outbox/") for n in names))
        self.assertEqual(result["artifacts"], 1)
        self.assertEqual(result["counts"]["tasks"], 1)

    def test_the_archive_is_owner_only(self):
        if os.name == "nt":
            self.skipTest("POSIX permissions")
        result = backup.create(self.root, self.ledger, self.config)
        self.assertEqual(os.stat(result["archive"]).st_mode & 0o077, 0)

    def test_verify_proves_the_restore(self):
        result = backup.create(self.root, self.ledger, self.config)
        verdict = backup.verify(result["archive"])
        self.assertTrue(verdict["ok"], verdict.get("reason"))
        self.assertEqual(verdict["counts"]["tasks"], 1)

    def test_verify_rejects_an_archive_whose_database_was_swapped(self):
        result = backup.create(self.root, self.ledger, self.config)
        tampered = result["archive"].replace(".zip", "-tampered.zip")
        with zipfile.ZipFile(result["archive"]) as source, \
                zipfile.ZipFile(tampered, "w") as target:
            for item in source.infolist():
                data = source.read(item.filename)
                if item.filename == "ceo.db":
                    data = b"SQLite format 3\x00" + b"\x00" * 200
                target.writestr(item.filename, data)
        verdict = backup.verify(tampered)
        self.assertFalse(verdict["ok"])
        self.assertIn("hash", verdict["reason"])

    def test_verify_rejects_a_file_that_is_not_a_zip(self):
        path = os.path.join(self.root, "not-a-backup.zip")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("definitely not a backup")
        self.assertFalse(backup.verify(path)["ok"])

    def test_rotation_removes_only_old_archives(self):
        directory = os.path.join(self.root, "ceo", "var", "backups")
        os.makedirs(directory, exist_ok=True)
        old = os.path.join(directory, "neon-ceo-2020-01-01.zip")
        fresh = os.path.join(directory, "neon-ceo-2026-03-10.zip")
        for path in (old, fresh):
            open(path, "w").close()
        ancient = (datetime.now() - timedelta(days=30)).timestamp()
        os.utime(old, (ancient, ancient))
        removed = backup.rotate(directory, keep_days=14)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(fresh))


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.mirror_dir = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.root, "ceo", "var", "ceo.db"))
        self.config = {"backup_path": "ceo/var/backups", "backup_mirror": self.mirror_dir}

    def tearDown(self):
        self.ledger.close()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.mirror_dir, ignore_errors=True)

    def test_a_configured_mirror_is_written_by_the_daily_job(self):
        result = backup.create(self.root, self.ledger, self.config)
        self.assertTrue(result["mirrored"])
        self.assertTrue(os.path.exists(result["mirrored"]))
        self.assertEqual(os.path.dirname(result["mirrored"]), self.mirror_dir)

    def test_status_reports_off_machine_state(self):
        backup.create(self.root, self.ledger, self.config)
        state = backup.status(self.root, self.config)
        self.assertTrue(state["off_machine"])
        self.assertIsNotNone(state["mirror_archive"])
        self.assertLess(state["age_hours"], 1)

    def test_mirror_creates_the_folder_if_the_drive_appears(self):
        target = os.path.join(self.mirror_dir, "new-drive")
        result = backup.create(self.root, self.ledger, dict(self.config, backup_mirror=target))
        self.assertTrue(os.path.isdir(target))
        self.assertTrue(os.path.exists(result["mirrored"]))


class SecuritySeverityTest(unittest.TestCase):
    """The finding must be loud only when there is something to lose."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.path = "ceo/var/backups"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def severities(self, **kwargs):
        return [f.severity for f in security.check_backups(
            self.root, self.path, 7, kwargs.get("mirror"))]

    def make_ledger(self, with_work: bool = True):
        os.makedirs(os.path.join(self.root, "ceo", "var"), exist_ok=True)
        ledger = Ledger(os.path.join(self.root, "ceo", "var", "ceo.db"))
        if with_work:
            ledger.enqueue(agent="developer", division="engineering",
                           title="something worth losing")
        ledger.close()

    def make_archive(self, age_days: float = 0.0):
        directory = os.path.join(self.root, self.path)
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "neon-ceo-recent.zip")
        open(path, "w").close()
        if age_days:
            stamp = time.time() - age_days * 86400
            os.utime(path, (stamp, stamp))
        return path

    def test_a_fresh_install_is_not_shouted_at(self):
        self.assertEqual(self.severities(), ["low"])

    def test_an_empty_ledger_is_not_a_business_yet(self):
        self.make_ledger(with_work=False)
        self.assertEqual(self.severities(), ["low"])

    def test_the_scan_does_not_create_the_state_it_reports_on(self):
        before = os.path.exists(os.path.join(self.root, "ceo", "var"))
        security.scan(self.root, {"backup_path": self.path})
        after = os.path.exists(os.path.join(self.root, "ceo", "var"))
        self.assertEqual(before, after)

    def test_data_with_no_archive_is_high(self):
        self.make_ledger()
        self.assertIn("high", self.severities())

    def test_a_fresh_archive_clears_the_high(self):
        self.make_ledger()
        self.make_archive()
        self.assertNotIn("high", self.severities())

    def test_a_stale_archive_is_high(self):
        self.make_ledger()
        self.make_archive(age_days=9)
        self.assertIn("high", self.severities())

    def test_no_off_machine_copy_is_medium_and_explained(self):
        self.make_ledger()
        self.make_archive()
        findings = security.check_backups(self.root, self.path, 7, None)
        self.assertEqual([f.severity for f in findings], ["medium"])
        self.assertIn("never leave this machine", findings[0].title)
        self.assertIn("disk failure", findings[0].evidence)

    def test_a_configured_but_empty_mirror_is_high(self):
        self.make_ledger()
        self.make_archive()
        empty = tempfile.mkdtemp()
        try:
            self.assertIn("high", self.severities(mirror=empty))
        finally:
            shutil.rmtree(empty, ignore_errors=True)

    def test_a_fresh_mirror_is_quiet(self):
        self.make_ledger()
        self.make_archive()
        mirror_dir = tempfile.mkdtemp()
        try:
            open(os.path.join(mirror_dir, "neon-ceo-recent.zip"), "w").close()
            self.assertEqual(self.severities(mirror=mirror_dir), [])
        finally:
            shutil.rmtree(mirror_dir, ignore_errors=True)


class DaemonBackupTest(unittest.TestCase):
    def setUp(self):
        from ceo.tests.test_daemon import StubRouter, make_repo
        from ceo.daemon import Daemon
        self.root = make_repo(quiet_hours={},
                              security={"scan_daily": False,
                                        "backup_path": "ceo/var/backups",
                                        "backup_keep_days": 14,
                                        "verify_weekly": True})
        self.daemon = Daemon(root=self.root, router=StubRouter())

    def tearDown(self):
        self.daemon.ledger.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_a_tick_leaves_an_archive_behind(self):
        from datetime import datetime, timezone
        moment = datetime(2026, 3, 10, 9, tzinfo=timezone.utc).astimezone()
        self.daemon.tick(now=moment)
        directory = os.path.join(self.root, "ceo", "var", "backups")
        self.assertIsNotNone(backup.newest(directory))

    def test_one_archive_a_day_no_matter_how_often_it_ticks(self):
        first = self.daemon.backup_if_due()
        self.assertTrue(first.endswith(".zip"))
        self.assertEqual(self.daemon.backup_if_due(), "")

    def test_the_weekly_restore_test_runs_and_records_its_verdict(self):
        self.daemon.backup_if_due()
        stored = [row for row in self.daemon.ledger.query(
            "SELECT key, value FROM kv WHERE key LIKE 'backup-verify:%'")]
        self.assertEqual(len(stored), 1)
        self.assertTrue(json.loads(stored[0]["value"])["ok"])

    def test_a_failed_restore_becomes_urgent_work_and_an_approval(self):
        original = backup.verify
        backup.verify = lambda archive: {"ok": False, "reason": "simulated corruption",
                                        "archive": archive}
        try:
            self.daemon.backup_if_due()
        finally:
            backup.verify = original
        tasks = self.daemon.ledger.query(
            "SELECT * FROM tasks WHERE agent='hardening_engineer'")
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["priority"], 9)
        self.assertIn("restore test", tasks[0]["title"].lower())
        self.assertEqual(len(self.daemon.ledger.open_approvals()), 1)


if __name__ == "__main__":
    unittest.main()

