"""Synthetic observations only. No profile, web call, model or GUI."""

from contextlib import nullcontext
from datetime import date
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_business as b
import francis_judgment as j
import francis_models as models
import francis_ventures as v


PROPOSAL = dict(
    source="0",
    question="Could signup be closed by design?",
    hypothesis="I suspect a private pilot was planned.",
    alternative="The published notice may be out of date.",
    test="Compare the release plan with the current public wording.",
    reversal="An open launch plan would shift my attention to testing an account.",
)
RAW = json.dumps(PROPOSAL)


class Judgment(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for obj, k, path in (
            (b, "ROOT", "ops"),
            (j.activity, "ROOT", "activity"),
            (models, "STATE_DIR", "mode"),
            (j, "STOP", "stop"),
            (chat, "STOP", "stop"),
            (chat, "HERE", "app"),
        ):
            self.enterContext(patch.object(obj, k, self.root / path))
        self.enterContext(patch.object(b.atom, "check", side_effect=AssertionError("web")))
        self.enterContext(patch.object(chat.public_web, "answer", side_effect=AssertionError("web")))
        self.engine = Mock()
        self.engine.generate.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": RAW}}]
        }
        self.lease = self.enterContext(
            patch.object(chat.warm, "lease", side_effect=lambda k, *a: nullcontext(chat.warm.Turn(self.engine, k)))
        )
        self.enterContext(patch.object(chat.warm, "prepare"))
        self.path = b.ROOT / "judgment.json"

    def send(self, text, *, extra=None, history=None):
        answer = chat.respond(chat.companion.BUBBLE + text, extra, history or [], lambda _: None, keep_warm=True)
        self.assertEqual(answer["orb_tools_completed"], [])
        self.assertLessEqual(len(answer["text"]), 4000)
        return answer["text"]

    def evidence(self):
        b.observe(dict(signup="closed", checkout="closed", download="closed", price="unknown", target="unknown"))
        v.add(b.folder(), {k: "Private description " + k for k in v.FIELDS})

    def test_continuity_revision_and_actual_competitor(self):
        self.evidence()
        first = self.send("/judgment")
        self.assertIn("intentional", first)
        self.send("/model flash")
        self.assertEqual(self.send("What changed your mind?"), first)
        self.assertEqual(self.send("What are you curious about?"), first)
        self.assertEqual(j._load()["serial"], 1)
        self.send("/venture log 1 12 10")
        self.assertIn("draft #1", self.send("/judgment"))
        self.assertIn("previously", self.send("/judgment"))
        revised = self.send("/judgment result 2 refuted")
        self.assertIn("refuted", revised)
        self.assertIn("signup", revised)
        self.assertIn("already", self.send("/judgment result 2 supported"))
        self.assertIn("refuted", self.send("/judgment show 2"))
        self.assertIn("refuted", j.hint())
        self.assertNotIn("Private description", self.path.read_text())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.lease.assert_not_called()

    def test_unavailable_rejected_and_missing_samples(self):
        self.assertIn("first recorded", self.send("/judgment"))
        self.assertIn("different explanation", self.send("/judgment result 1 refuted"))
        self.assertIn("no testable", self.send("/judgment predictions"))
        self.assertIn("can’t find", self.send("/judgment show 123456"))
        self.assertIn("Use /judgment", self.send("/judgment result 2 sold"))
        self.assertEqual(j._load()["serial"], 2)

    def test_model_reconsideration_and_boundaries(self):
        self.evidence()
        self.send("/model bolt")
        answer = self.send("/challenge", history=[("prior private", "discard")])
        self.assertIn(PROPOSAL["question"], answer)
        self.assertIn(PROPOSAL["alternative"], answer)
        self.assertEqual(self.lease.call_args.args[0], "bolt")
        self.assertEqual(self.send("/judgment"), answer)
        args = self.engine.generate.call_args
        self.assertNotIn("tools", args.kwargs)
        self.assertNotIn("prior private", str(args.args))
        self.assertNotIn("Private description", str(args.args))
        self.assertIn("ATOM", str(args.args))
        self.assertIsNone(j.prepare_idle())
        self.assertEqual(j._load()["serial"], 1)

    def test_explicit_premise_is_separate(self):
        self.evidence()
        text = "/challenge Assume more features always improve adoption."
        self.send(text)
        messages = self.engine.generate.call_args.args[0]
        self.assertIn("more features", str(messages))
        self.assertNotIn("public notice", str(messages))
        self.assertFalse(self.path.exists())
        self.assertTrue(b.is_command(text))
        self.assertFalse(j.is_command("Explain /judgment forget."))
        self.assertIsNone(j.handle('Please say "/judgment pause"'))

    def test_malformed_or_unbound_proposal_cannot_change_judgment(self):
        self.evidence()
        self.send("/judgment")
        old = self.path.read_bytes()
        for raw in ("{}", json.dumps(dict(PROPOSAL, source=5)), RAW + " garbage"):
            self.assertIn("couldn’t verify", j.finish(j.handle("/challenge"), raw))
        self.assertEqual(old, self.path.read_bytes())
        request = j.prepare_idle()
        self.send("/venture log 1 12 9")
        self.assertIn("discarded", j.finish_idle(request, RAW))
        self.assertEqual(old, self.path.read_bytes())

    def test_cancel_stop_forget_and_no_resurrection(self):
        self.evidence()
        request = j.prepare_idle()
        self.assertIn("paused", self.send("/judgment pause"))
        self.assertIsNone(j.prepare_idle())
        self.assertIn("discarded", j.finish_idle(request, RAW))
        self.assertIn("resumed", self.send("/judgment resume"))
        self.send("/judgment")
        pending = j.prepare_idle()
        self.send("/judgment forget")
        self.send("/judgment resume")
        self.assertIn("discarded", j.finish_idle(pending, RAW))
        self.assertEqual(j._load()["events"], [])
        self.assertIn("#2", self.send("/judgment"))
        p = j.prepare_idle()
        j.STOP.touch()
        self.assertIsNone(j.prepare_idle())
        self.assertIn("couldn’t verify", j.finish_idle(p, RAW))
        self.assertEqual(j._load()["serial"], 2)

    def test_same_day_cap_and_untested_proposal(self):
        self.evidence()
        req = j.prepare_idle()
        self.assertIn("My hypothesis", j.finish_idle(req, RAW))
        self.assertIsNone(j.prepare_idle())
        self.send("/venture log 1 20 18")
        self.assertIsNone(j.prepare_idle())
        self.assertIn("draft #1", self.send("/judgment"))
        self.assertEqual(j._load()["serial"], 2)
        self.assertIn("prior", j.handle("/challenge")[-1]["content"])

    def test_map_has_no_questions_and_forget_clears_review_numbers(self):
        self.evidence()
        self.send("/challenge")
        current = next(row for row in j.activity.read() if row["lane"] == "review")
        self.assertEqual((current["ref"], current["phase"]), (1, "saved"))
        self.assertNotIn(PROPOSAL["question"], (j.activity.ROOT / "review.json").read_text())
        before = (j.activity.ROOT / "review.json").read_bytes()
        j.priority()
        self.assertEqual(before, (j.activity.ROOT / "review.json").read_bytes())
        self.send("/judgment pause")
        self.assertIn("paused", [r["phase"] for r in j.activity.read()])
        self.send("/judgment resume")
        self.assertIn("waiting", [r["phase"] for r in j.activity.read()])
        j.activity.emit("prediction", "confirmed", ref=1)
        self.send("/judgment forget")
        self.assertFalse(any(r["ref"] for r in j.activity.read()))

    def test_no_reported_save_on_failure(self):
        self.evidence()
        with patch.object(j, "_save", side_effect=OSError):
            self.send("/judgment")
        self.assertEqual([r["phase"] for r in j.activity.read() if r["lane"] == "review"], ["unavailable"])
        self.assertFalse(any(r["live"] for r in j.activity.read()))

    def test_missed_forecast_is_reported_only_once(self):
        self.evidence()
        self.send("/venture log 1 10 8")
        self.send("/judgment")
        self.assertIn("1 pending", self.send("/judgment predictions"))
        self.send("/challenge")
        self.assertIn("1 pending", self.send("/judgment predictions"))
        self.send("/venture log 1 20 9")
        self.assertIn("missed", self.send("/judgment"))
        self.assertIn("1 missed", self.send("/judgment predictions"))
        outcome = next(r for r in j.activity.read() if r["lane"] == "prediction")
        self.assertEqual((outcome["ref"], outcome["phase"], outcome["focus"]), (1, "missed", "venture"))
        self.send("/venture log 1 30 19")
        self.assertIn("missed", self.send("/judgment show 1"))
        # All ten additional requests could have come from the original group.
        self.assertIn("1 inconclusive", self.send("/judgment predictions"))
        self.send("/venture log 1 50 39")
        self.assertIn("1 confirmed", self.send("/judgment predictions"))

    def test_date_changes_can_reopen_an_old_observation(self):
        self.evidence()
        first = self.send("/judgment")
        from datetime import timedelta

        with patch.object(j, "date", wraps=date) as clock:
            clock.today.return_value = date.today() + timedelta(days=4)
            second = self.send("/judgment")
            self.assertNotEqual(first, second)
            self.assertIn("freshness", second)

    def test_malformed_notebook_and_symlinks_are_never_replaced(self):
        b.folder()
        self.path.write_text('{"events":[]}')
        self.path.chmod(0o600)
        self.assertIn("couldn’t verify", self.send("/judgment"))
        self.path.unlink()
        destination = self.root / "private"
        destination.write_text("unchanged")
        self.path.symlink_to(destination)
        self.assertIn("couldn’t verify", self.send("/judgment"))
        self.assertEqual(destination.read_text(), "unchanged")

    def test_launch_target_leaves_intent_unverified(self):
        b.observe(dict(signup="closed", checkout="closed", download="closed", price="30", target="2027-01-01"))
        answer = self.send("/judgment")
        self.assertIn("2027-01-01", answer)
        self.assertIn("unverified", answer)
        req = j.prepare_idle()
        for bad in ("The notice explicitly states it is intentional.", "I would assume a technical failure."):
            raw = json.dumps(dict(PROPOSAL, hypothesis=bad))
            self.assertIn("too much", j.finish_idle(req, raw))
        self.assertEqual(j._load()["serial"], 1)

    def test_history_stays_bounded(self):
        with patch.object(j, "_LIMIT", 3):
            first = self.send("/judgment")
            self.assertIn("first recorded", first)
            for i in range(4):
                self.send("/business cohort " + date.today().isoformat() + f" {30 + i} 12 8 5 1")
                self.send("/judgment")
            self.assertEqual(len(j._load()["events"]), 3)
            self.assertIn("can’t find", self.send("/judgment show 1"))
            self.assertLessEqual(len(self.send("/judgment history")), 3600)


if __name__ == "__main__":
    unittest.main(verbosity=2)
