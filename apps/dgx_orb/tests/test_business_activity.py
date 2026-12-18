"""Business map signals follow local evidence writes and never carry record contents."""

from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_business as b
import francis_judgment as judgment

DRAFT = json.dumps(
    dict(
        name="PRIVATE handoffs",
        buyer="Software consultants",
        problem="Release notes are scattered.",
        offer="A concise delivery report.",
        test="Show the prototype to ten consultants.",
        success="Two people request another use.",
    )
)
CLOSED = dict(signup="closed", checkout="closed", download="closed", price="30", target="2027-01-01")


class BusinessActivity(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(b, "ROOT", root / "operations"))
        self.enterContext(patch.object(judgment, "STOP", root / "stop"))
        self.enterContext(patch.object(b.activity, "ROOT", root / "activity"))
        self.emit = self.enterContext(patch.object(b.activity, "emit", wraps=b.activity.emit))
        self.net = self.enterContext(patch.object(b.atom, "check", return_value=CLOSED))

    def expect(self, *phases):
        actual = [entry for entry in self.emit.call_args_list if entry.args[0] == "business"]
        self.assertEqual([event.args[1] for event in actual], list(phases))
        for event in actual:
            self.assertIn(event.kwargs["focus"], b.activity.FOCUS)
            self.assertEqual(event.kwargs, actual[0].kwargs)
        self.emit.reset_mock()

    def test_site_reading_then_success_only_after_save(self):
        def check():
            self.assertEqual(b.activity.read()[0]["phase"], "reading")
            return CLOSED

        self.net.side_effect = check
        self.assertIn("signup closed", b.local("/business check"))
        self.expect("reading", "saved")
        self.net.side_effect = OSError("PRIVATE network failure")
        self.assertIn("couldn’t verify", b.local("/business check"))
        self.expect("reading", "unavailable")
        self.assertEqual(self.net.call_count, 2)

    def test_cohort_and_invalid_counts_or_storage_failure(self):
        prefix = f"/business cohort {date.today().isoformat()} "
        b.local(prefix + "10 10 4 2 1")
        self.expect("comparing", "saved")
        b.local(prefix + "1 2 3 4 5")
        self.expect("comparing", "unavailable")
        with patch.object(b, "_save", side_effect=OSError("PRIVATE")):
            b.local(prefix + "11 10 4 2 1")
        self.expect("comparing", "unavailable")

    def test_draft_and_counts_distinguish_unchanged_and_rejected(self):
        for raw, result in ((DRAFT, "saved"), (DRAFT, "complete"), ("{}", "unavailable")):
            b.finish(raw)
            self.expect("drafting", result)
        for command, state in (
            ("log 1 10 2", "saved"),
            ("log 1 10 2", "complete"),
            ("log 1 5 9", "unavailable"),
            ("pause 1", "saved"),
            ("log 1 12 4", "unavailable"),
            ("resume 1", "saved"),
            ("resume 999", "unavailable"),
        ):
            b.local("/venture " + command)
            self.expect("comparing", state)
        self.assertNotIn("PRIVATE", (b.activity.ROOT / "business.json").read_text())

    def test_only_successful_simulations_claim_saved(self):
        for action in (
            "new PRIVATE 90",
            "fund PRIVATE 10",
            "buy PRIVATE SIM-A 2 2",
            "mark PRIVATE SIM-A 4",
            "sell PRIVATE SIM-A 1 4",
        ):
            b.local("/paper " + action)
            self.expect("simulating", "saved")
        b.local("/paper sell PRIVATE SIM-A 2 4")
        self.expect("simulating", "unavailable")
        saved = (b.activity.ROOT / "business.json").read_text()
        self.assertNotIn("PRIVATE", saved)
        self.assertNotIn("SIM-A", saved)

    def test_no_status_or_periodic_noise(self):
        b.priority()
        b.status()
        for item in (
            "/business",
            "/venture",
            "/paper help",
            "/paper show demo",
            "/venture list",
            "Explain /business check",
        ):
            b.local(item)
        self.net.assert_not_called()
        self.expect()

    def test_activity_failure_cannot_block_a_write_or_trigger_a_retry(self):
        self.emit.side_effect = OSError("no status display")
        self.assertIn("Created a simulated portfolio.", b.local("/paper new PRIVATE 10"))
        self.assertIn("Added $2.00", b.local("/paper fund PRIVATE 2"))
        self.assertIn("value $12.00", b.local("/paper show PRIVATE"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
