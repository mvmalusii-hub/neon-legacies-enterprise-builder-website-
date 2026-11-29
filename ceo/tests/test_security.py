"""Security tests: the scanner must catch real leaks and stay quiet on noise.

These matter most, because a check that cries wolf gets ignored and one that
misses a live key gets you robbed. Everything here is deterministic - no model,
no network.
"""
import json
import os
import shutil
import stat
import tempfile
import unittest

from ceo import security

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Assembled at runtime so this test file never contains a literal key - the
# scanner reads it too, and a real one committed here must still be caught.
FAKE_KEY = "sk-" + "test" + "0123456789abcdefghijkl"


def sandbox() -> str:
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "cloudflare"), exist_ok=True)
    with open(os.path.join(root, ".gitignore"), "w", encoding="utf-8") as handle:
        handle.write(".env\n.env.*\n*.db\nceo/var/\n")
    with open(os.path.join(root, "_config.yml"), "w", encoding="utf-8") as handle:
        handle.write("exclude:\n  - apps-script\n  - cloudflare\n  - ceo\n"
                     "  - packs\n  - neon_agents\n  - config.yml\n"
                     "  - .htaccess\n  - layouts\n  - tools\n")
    with open(os.path.join(root, "cloudflare", "security-headers.worker.js"), "w",
              encoding="utf-8") as handle:
        handle.write("Content-Security-Policy: default-src 'self'; frame-ancestors 'self'\n"
                     "Strict-Transport-Security: max-age=31536000\n"
                     "X-Content-Type-Options: nosniff\n")
    return root


class SecretTest(unittest.TestCase):
    def setUp(self):
        self.root = sandbox()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def plant(self, name: str, body: str) -> None:
        with open(os.path.join(self.root, name), "w", encoding="utf-8") as handle:
            handle.write(body)

    def test_a_real_looking_key_is_critical(self):
        self.plant("app.js", 'const key = "' + FAKE_KEY + '";\n')
        found = security.check_secrets(self.root)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].severity, "critical")
        self.assertIn("app.js:1", found[0].evidence)

    def test_a_documented_placeholder_is_not_a_finding(self):
        self.plant("README.md", "export DEEPSEEK_API_KEY=sk-...\n"
                                "api_key: <your-key-here>\n"
                                "token = os.getenv('TOKEN')\n")
        self.assertEqual(security.check_secrets(self.root), [])

    def test_private_key_block_is_caught(self):
        self.plant("id_rsa", "-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n")
        found = security.check_secrets(self.root)
        self.assertEqual(found[0].severity, "critical")

    def test_the_secret_value_is_never_echoed_in_full(self):
        self.plant("leak.py", 'key = "' + FAKE_KEY + '"\n')
        finding = security.check_secrets(self.root)[0]
        self.assertNotIn(FAKE_KEY, finding.evidence)
        self.assertIn(FAKE_KEY[:6], finding.evidence)


class ExposureTest(unittest.TestCase):
    def setUp(self):
        self.root = sandbox()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_a_missing_exclude_is_an_exposure(self):
        with open(os.path.join(self.root, "_config.yml"), "w", encoding="utf-8") as handle:
            handle.write("exclude:\n  - cloudflare\n")
        found = security.check_published_surface(self.root)
        titles = [f.title for f in found]
        self.assertTrue(any("apps-script" in t for t in titles))
        self.assertTrue(all(f.severity == "high" for f in found))

    def test_a_complete_exclude_list_is_quiet(self):
        self.assertEqual(security.check_published_surface(self.root), [])

    def test_missing_config_is_high(self):
        os.remove(os.path.join(self.root, "_config.yml"))
        self.assertEqual(security.check_published_surface(self.root)[0].severity, "high")


class PermissionTest(unittest.TestCase):
    def setUp(self):
        self.root = sandbox()
        self.var = os.path.join(self.root, "ceo", "var")
        os.makedirs(self.var, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_world_readable_ledger_is_flagged(self):
        path = os.path.join(self.var, "ceo.db")
        open(path, "w").close()
        os.chmod(path, 0o644)
        found = security.check_permissions(self.root)
        self.assertTrue(any("world-readable" in f.title for f in found))

    def test_owner_only_ledger_is_quiet(self):
        path = os.path.join(self.var, "ceo.db")
        open(path, "w").close()
        os.chmod(path, 0o600)
        self.assertEqual(security.check_permissions(self.root), [])

    def test_world_writable_is_high(self):
        path = os.path.join(self.var, "x.txt")
        open(path, "w").close()
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IWOTH)
        found = security.check_permissions(self.root)
        self.assertTrue(any(f.severity == "high" for f in found))


class HeaderTest(unittest.TestCase):
    def setUp(self):
        self.root = sandbox()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def worker(self, body: str) -> None:
        with open(os.path.join(self.root, "cloudflare", "security-headers.worker.js"),
                  "w", encoding="utf-8") as handle:
            handle.write(body)

    def test_a_removed_csp_is_high(self):
        self.worker("Strict-Transport-Security: max-age=31536000\n"
                    "X-Content-Type-Options: nosniff\n")
        found = security.check_headers(self.root)
        self.assertTrue(any("Content-Security-Policy" in f.title for f in found))

    def test_unsafe_eval_is_high(self):
        self.worker("Content-Security-Policy: default-src 'self'; "
                    "script-src 'unsafe-eval'; frame-ancestors 'self'\n"
                    "Strict-Transport-Security: max-age=1\n"
                    "X-Content-Type-Options: nosniff\n")
        found = security.check_headers(self.root)
        self.assertTrue(any("unsafe-eval" in f.title for f in found))


class RedactionTest(unittest.TestCase):
    def test_personal_data_is_masked(self):
        text = ("Client: thabo@example.co.za, ID 9001015800083, "
                "phone 072 152 3293, card 4111111111111111")
        clean, hits = security.redact(text)
        self.assertGreaterEqual(hits, 4)
        self.assertNotIn("thabo@example.co.za", clean)
        self.assertNotIn("9001015800083", clean)
        self.assertNotIn("072 152 3293", clean)
        self.assertNotIn("4111111111111111", clean)
        self.assertIn("[EMAIL-REDACTED]", clean)

    def test_credentials_are_masked(self):
        secret = "Bearer " + FAKE_KEY
        clean, _ = security.redact("Authorization: " + secret)
        self.assertNotIn(FAKE_KEY, clean)
        self.assertIn("[KEY-REDACTED]", clean)

    def test_normal_business_text_survives(self):
        text = "Roadmap for Construction: 84 documents, R950 - R1,200."
        clean, hits = security.redact(text)
        self.assertEqual(hits, 0)
        self.assertEqual(clean, text)

    def test_messages_are_redacted_per_role(self):
        messages = [{"role": "system", "content": "you are the ciso"},
                    {"role": "user", "content": "call 072 152 3293"}]
        clean, hits = security.redact_messages(messages)
        self.assertEqual(hits, 1)
        self.assertEqual(clean[0]["content"], "you are the ciso")
        self.assertNotIn("072", clean[1]["content"])


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.root = sandbox()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_scan_is_json_safe_and_sorted_by_severity(self):
        with open(os.path.join(self.root, "leak.py"), "w", encoding="utf-8") as handle:
            handle.write('key = "' + FAKE_KEY + '"\n')
        result = security.scan(self.root, {"backup_path": ""})
        self.assertIn("secrets", result["checks"])
        self.assertEqual(result["worst"], "critical")
        json.dumps(result)  # must serialise
        severities = [security.SEVERITIES[f["severity"]] for f in result["findings"]]
        self.assertEqual(severities, sorted(severities, reverse=True))

    def test_a_crashing_check_does_not_hide_the_others(self):
        original = security.check_headers
        security.check_headers = lambda root: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            result = security.scan(self.root, {})
        finally:
            security.check_headers = original
        self.assertTrue(any("crashed" in f["title"] for f in result["findings"]))
        self.assertIn("secrets", result["checks"])

    def test_clean_repo_reports_no_critical(self):
        result = security.scan(self.root, {"backup_path": self.root})
        self.assertEqual(result["totals"]["critical"], 0)

    def test_online_probe_is_off_by_default(self):
        result = security.scan(self.root, {})
        self.assertNotIn("online", result["checks"])




class DaemonSecurityTest(unittest.TestCase):
    """A finding must become work, and a critical one must become an approval."""

    def setUp(self):
        from ceo.tests.test_daemon import StubRouter, make_repo
        self.make_repo = make_repo
        self.root = make_repo(quiet_hours={},
                              security={"scan_daily": True,
                                        "backup_path": "ceo/var/backups",
                                        "backup_keep_days": 14})
        from ceo.daemon import Daemon
        self.daemon = Daemon(root=self.root, router=StubRouter())

    def tearDown(self):
        self.daemon.ledger.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_daily_backup_is_owner_only(self):
        path = self.daemon.backup_if_due()
        self.assertTrue(os.path.exists(path))
        mode = os.stat(path).st_mode & 0o777
        self.assertEqual(mode & stat.S_IROTH, 0, "backup must not be world-readable")

    def test_backup_runs_once_a_day(self):
        first = self.daemon.backup_if_due()
        self.assertTrue(first)
        self.assertEqual(self.daemon.backup_if_due(), "")

    def test_a_planted_secret_becomes_a_hardening_task(self):
        with open(os.path.join(self.root, "leak.js"), "w", encoding="utf-8") as handle:
            handle.write('const k = "' + FAKE_KEY + '";\n')
        result = self.daemon.security_if_due()
        self.assertEqual(result["worst"], "critical")
        tasks = self.daemon.ledger.query(
            "SELECT * FROM tasks WHERE agent='hardening_engineer'")
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["priority"], 9)
        approvals = self.daemon.ledger.open_approvals()
        self.assertEqual(len(approvals), 1)
        self.assertIn("CRITICAL", approvals[0]["reason"])

    def test_the_scan_runs_once_a_day(self):
        self.daemon.security_if_due()
        self.assertIn("skipped", self.daemon.security_if_due())

    def test_a_clean_report_creates_no_work(self):
        # sandbox the checks so the repo's real state cannot influence this
        original = security.scan
        security.scan = lambda *a, **k: {"scanned_at": "now", "root": self.root,
                                         "checks": ["secrets"], "totals": {},
                                         "worst": "none", "findings": []}
        try:
            result = self.daemon.security_if_due()
        finally:
            security.scan = original
        self.assertEqual(result["remediation_tasks"], 0)
        self.assertEqual(self.daemon.ledger.open_approvals(), [])

    def test_security_report_is_written_and_private(self):
        self.daemon.security_if_due()
        directory = os.path.join(self.root, "ceo", "var", "security")
        files = sorted(os.listdir(directory))
        self.assertTrue(any(name.endswith(".md") for name in files))
        self.assertTrue(any(name.endswith(".json") for name in files))
        for name in files:
            mode = os.stat(os.path.join(directory, name)).st_mode & 0o777
            self.assertEqual(mode & stat.S_IROTH, 0, f"{name} is world-readable")

    def test_the_brief_reports_security_posture(self):
        self.daemon.security_if_due()
        path = os.path.join(self.root, self.daemon.write_brief(force=True))
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        self.assertIn("## Security", body)
        self.assertIn("worst:", body)


class AddCommandTest(unittest.TestCase):
    """The front door: `ceo add` must queue work without touching Python."""

    def setUp(self):
        from ceo.tests.test_daemon import make_repo
        self.root = make_repo()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_add_queues_a_task(self):
        from ceo.cli import main
        code = main(["--root", self.root, "add", "admin_manager",
                     "Fulfil order #1 - Construction roadmap",
                     "--payload", "industry=Construction", "--priority", "9"])
        self.assertEqual(code, 0)
        from ceo.state import Ledger
        ledger = Ledger(os.path.join(self.root, "ceo", "var", "ceo.db"))
        row = ledger.query("SELECT * FROM tasks")[0]
        self.assertEqual(row["agent"], "admin_manager")
        self.assertEqual(row["priority"], 9)
        self.assertIn("Construction", row["payload"])
        ledger.close()

    def test_add_rejects_an_unknown_agent(self):
        from ceo.cli import main
        self.assertEqual(main(["--root", self.root, "add", "nobody", "x"]), 2)

    def test_add_can_force_the_approval_gate(self):
        from ceo.cli import main
        main(["--root", self.root, "add", "brand_director", "post the case study",
              "--kind", "publish"])
        from ceo.state import Ledger
        ledger = Ledger(os.path.join(self.root, "ceo", "var", "ceo.db"))
        self.assertEqual(ledger.query("SELECT kind FROM tasks")[0]["kind"], "publish")
        ledger.close()


if __name__ == "__main__":
    unittest.main()

