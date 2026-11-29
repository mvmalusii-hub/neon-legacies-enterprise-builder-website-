"""Pack tests: the published count is a promise, and this is what enforces it.

The failure these tests exist for is specific: the website sells "84 documents",
someone edits a list, the client receives 83, and the trust that took a year to
build is gone in one email. So counts, duplicates, statuses, claims and sector
licences are all checked before a pack is allowed out of the building.
"""
import json
import os
import shutil
import tempfile
import unittest

from ceo import packs

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DELIVERED = ["Construction", "Healthcare", "Retail"]


class DeliveredPacksTest(unittest.TestCase):
    def test_every_delivered_pack_matches_its_published_count(self):
        data = packs.load_industries()
        for industry in DELIVERED:
            rows, meta = packs.pack_rows(industry, data)
            self.assertEqual(len(rows), meta["roadmap_size"], industry)

    def test_every_delivered_pack_validates_clean(self):
        for industry in DELIVERED:
            self.assertEqual(packs.validate(industry), [], industry)

    def test_the_core_eighteen_are_in_every_pack(self):
        core = packs.load_industries()["document_names"]
        for industry in DELIVERED:
            docs = {row.document for row in packs.pack_rows(industry)[0]}
            for name in core:
                self.assertIn(name, docs, f"{industry} is missing core {name}")

    def test_categories_are_real_and_not_one_bucket(self):
        for industry in DELIVERED:
            rows = packs.pack_rows(industry)[0]
            self.assertGreaterEqual(len({row.category for row in rows}), 7, industry)

    def test_the_professional_items_are_a_minority_but_present(self):
        for industry in DELIVERED:
            rows = packs.pack_rows(industry)[0]
            pro = [row for row in rows if row.status == "pro"]
            self.assertGreater(len(pro), 0, industry)
            self.assertLess(len(pro), len(rows) / 2, industry)

    def test_no_pack_promises_compliance(self):
        for industry in DELIVERED:
            for row in packs.pack_rows(industry)[0]:
                self.assertIsNone(packs.FORBIDDEN.search(row.document), row.document)


class ValidateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.data = packs.load_industries()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        packs.PACKS = os.path.join(ROOT, "packs")

    def use_packs(self, extra_lines):
        packs.PACKS = self.dir
        os.makedirs(os.path.join(self.dir, "retail"), exist_ok=True)
        with open(os.path.join(self.dir, "retail", "documents.tsv"), "w",
                  encoding="utf-8") as handle:
            handle.write("\n".join(extra_lines) + "\n")

    def test_a_short_roadmap_is_refused(self):
        self.use_packs(["Ops\tOne document\tpolicy\tdraft"])
        problems = packs.validate("Retail", self.data)
        self.assertTrue(any("add 57" in p for p in problems), problems)

    def test_a_duplicate_is_refused(self):
        lines = [f"Ops\tDoc {n}\tpolicy\tdraft" for n in range(1, 59)]
        lines[-1] = lines[0]
        self.use_packs(lines)
        problems = packs.validate("Retail", self.data)
        self.assertTrue(any("duplicate" in p for p in problems), problems)

    def test_an_unknown_status_is_refused(self):
        lines = [f"Ops\tDoc {n}\tpolicy\tdraft" for n in range(1, 59)] + [
            "Ops\tExtra\tpolicy\tprobably-fine"]
        self.use_packs(lines)
        problems = packs.validate("Retail", self.data)
        self.assertTrue(any("unknown status" in p for p in problems), problems)

    def test_a_claim_we_cannot_support_is_refused(self):
        lines = [f"Ops\tDoc {n}\tpolicy\tdraft" for n in range(1, 59)]
        lines[0] = "Ops\tGuaranteed compliance certificate\tpolicy\tdraft"
        self.use_packs(lines)
        problems = packs.validate("Retail", self.data)
        self.assertTrue(any("claim" in p for p in problems), problems)

    def test_an_unrepresented_sector_licence_is_refused(self):
        self.use_packs([f"Ops\tDoc {n}\tpolicy\tdraft" for n in range(1, 59)])
        problems = packs.validate("Retail", self.data)
        self.assertTrue(any("municipal" in p.lower() for p in problems), problems)

    def test_an_unwritten_pack_is_not_a_failure(self):
        packs.PACKS = self.dir
        self.assertFalse(packs.has_data("Finance"))
        self.assertIn("add 70", " ".join(packs.validate("Finance", self.data)))


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    def test_build_writes_the_four_deliverables(self):
        result = packs.build("Construction", out_dir=self.out)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 84)
        for name in ("00-COVER-AND-SCOPE.md", "01-DOCUMENT-ROADMAP.md",
                     "02-FILE-STRUCTURE.md", "03-INDEX.csv"):
            self.assertTrue(os.path.exists(os.path.join(self.out, name)), name)

    def test_the_roadmap_lists_every_document_once(self):
        packs.build("Healthcare", out_dir=self.out, force=True)
        with open(os.path.join(self.out, "01-DOCUMENT-ROADMAP.md"),
                  encoding="utf-8") as handle:
            body = handle.read()
        for row in packs.pack_rows("Healthcare")[0]:
            self.assertEqual(body.count(f"| {row.document} |"), 1, row.document)

    def test_the_index_is_valid_csv_with_every_row(self):
        import csv
        packs.build("Retail", out_dir=self.out, force=True)
        with open(os.path.join(self.out, "03-INDEX.csv"), encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 76)
        self.assertEqual(rows[0]["status"], "pro")

    def test_the_cover_states_the_honest_professional_count(self):
        packs.build("Retail", out_dir=self.out, force=True)
        with open(os.path.join(self.out, "00-COVER-AND-SCOPE.md"),
                  encoding="utf-8") as handle:
            body = handle.read()
        self.assertIn("need a professional", body)
        self.assertIn("not a promise of compliance", body)
        self.assertIn("administrative and", body)

    def test_build_refuses_a_broken_pack(self):
        original = packs.validate
        packs.validate = lambda industry, data=None: ["broken on purpose"]
        try:
            result = packs.build("Construction", out_dir=self.out)
        finally:
            packs.validate = original
        self.assertFalse(result["ok"])
        self.assertEqual(os.listdir(self.out), [])


class RegistryTest(unittest.TestCase):
    def test_slugs_resolve_from_the_shell(self):
        for name in ("Construction", "Healthcare", "Retail"):
            self.assertEqual(packs.resolve_industry(packs.slugify(name)), name)

    def test_an_unknown_industry_says_what_is_available(self):
        with self.assertRaises(SystemExit):
            packs.resolve_industry("underwater-basket-weaving")

    def test_slugs_are_filesystem_safe(self):
        for name in packs.load_industries()["industries"]:
            slug = packs.slugify(name)
            self.assertRegex(slug, r"^[a-z0-9-]+$", name)


if __name__ == "__main__":
    unittest.main()

