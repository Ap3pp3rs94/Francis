"""Only temporary local records are used here."""

from datetime import date, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_business as business
from francis_inquiry import collect
import francis_ventures as ventures


class Inquiry(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(business, "ROOT", self.root))
        self.enterContext(patch.object(business.atom, "check", side_effect=AssertionError("No network checks")))
        self.today = date.today()

    def notice(self, **edits):
        data = dict(signup="closed", checkout="closed", download="closed", price="unknown", target="unknown")
        data.update(edits)
        business.observe(data)

    def group(self, *counts):
        business._save("cohort.json", dict(start=self.today.isoformat(), counts=counts))

    def offer(self, number, reviews=0, interested=0):
        fields = {k: f"Private content {k} {number}" for k in ventures.FIELDS}
        self.assertIn("Saved draft", ventures.add(self.root, fields))
        if reviews:
            self.assertIn("Recorded", ventures.reply(f"/venture log {number} {reviews} {interested}", self.root))

    def findings(self, days=0):
        results = collect(self.root, today=self.today + timedelta(days=days))
        self.assertEqual(len(set(f.key for f in results)), len(results))
        self.assertTrue(1 <= len(results) <= 6)
        self.assertEqual(results, sorted(results, key=lambda f: -f.score))
        for f in results:
            self.assertRegex(f.key, "^[a-z0-9_-]+$")
            self.assertTrue(0 <= f.score <= 100)
            self.assertTrue(f.focus[0].islower())
            for text in (f.focus, f.evidence, f.test, f.reversal, f.alternative):
                self.assertNotIn("Private content", text)
                self.assertTrue(text.isprintable() and 0 < len(text) <= 200, text)
        return results

    def test_no_record_creation(self):
        path = self.root / "absent"
        self.assertEqual(collect(path, today=self.today)[0].key, "baseline")
        self.assertEqual(self.findings()[0].key, "baseline")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_compare_closed_notice_to_usage(self):
        self.notice()
        self.assertEqual(self.findings()[0].key, "atom_access")
        self.group(20, 11, 4, 0, 0)
        top, alternative = self.findings()
        self.assertEqual(top.key, "atom_conflict")
        self.assertIn("11 signed up", top.evidence)
        self.assertIn("activate", alternative.focus)
        self.notice(signup="unknown")
        self.assertIn("subscription", self.findings()[0].focus)
        self.notice(signup="unknown", checkout="unknown")
        self.assertNotIn("atom_conflict", [f.key for f in self.findings()])

    def test_unverified_or_old_public_status_does_not_mask_other_evidence(self):
        self.notice()
        self.group(10, 5, 2, 2, 1)
        self.assertEqual(self.findings(2)[0].key, "atom_cohort")
        self.assertIn("baseline", self.findings(31)[0].focus)
        self.notice(signup="unknown", checkout="unknown", download="unknown")
        self.assertEqual(self.findings()[0].key, "atom_cohort")

    def test_small_sample_and_larger_absolute_drop(self):
        self.group(4, 2, 0, 0, 0)
        item = self.findings()[0]
        self.assertIn("Only 2", item.alternative)
        self.group(100, 40, 10, 0, 0)
        large = self.findings()[0]
        self.assertIn("activate", large.focus)
        self.assertIn("60 people", large.alternative)
        self.assertLess(item.score, large.score)
        self.group(0, 0, 0, 0, 0)
        self.assertIn("baseline", self.findings()[0].focus)
        self.group(*([10**9] * 5))
        self.assertEqual(self.findings()[0].key, "atom_repeat")

    def test_venture_can_displace_an_atom_assumption(self):
        self.notice()
        self.offer(1, 3, 3)
        self.assertEqual(self.findings()[0].key, "atom_access")
        self.offer(2, 10, 6)
        self.offer(3, 30, 1)
        self.offer(4)
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        first = self.findings()[0]
        self.assertEqual(first.key, "venture_2")
        self.assertIn("6 of 10", first.evidence)
        self.assertIn("Draft #3", first.evidence)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})
        self.assertIn("recheck", self.findings(31)[1].focus)
        self.assertIn("Paused", ventures.reply("/venture pause 2", self.root))
        self.assertNotIn("venture_2", [f.key for f in self.findings()])
        self.assertEqual(self.findings()[0].key, "atom_access")

    def test_malformed_evidence_never_produces_a_recommendation(self):
        for counts in ((False, 0, 0, 0, 0), (8, 9, 0, 0, 0), (1, 2), (10, 2, 0, 0, -1)):
            self.group(*counts)
            with self.assertRaises(ValueError):
                self.findings()
        self.group(20, 5, 2, 1, 1)
        self.notice()
        with self.assertRaises(ValueError):
            self.findings(-1)
        for text in ('{"status":{},"status":null}', "{}", json.dumps(dict(status=None)), " " * 9000):
            (self.root / "public.json").write_text(text)
            with self.assertRaises(ValueError):
                self.findings()
        (self.root / "public.json").unlink()
        self.offer(1)
        (self.root / "ventures.sqlite3").write_bytes(b"invalid")
        with self.assertRaises(ValueError):
            self.findings()

    def test_untrusted_records_refused(self):
        self.notice()
        (self.root / "cohort.json").symlink_to(self.root / "public.json")
        with self.assertRaises(OSError):
            self.findings()
        (self.root / "cohort.json").unlink()
        (self.root / "public.json").chmod(0o644)
        with self.assertRaises(OSError):
            self.findings()
        (self.root / "public.json").unlink()
        self.root.chmod(0o755)
        with self.assertRaises(OSError):
            self.findings()


if __name__ == "__main__":
    unittest.main(verbosity=2)
