"""All state is temporary. Simulate the public page, proposals, counts and hypothetical prices."""

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from contextlib import nullcontext
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_business as b
import francis_models as models
import francis_bolt_tools as tools
from orb_message_store import OrbMessages

SAMPLE = dict(
    name="Quiet Handoff",
    buyer="Software consultants",
    problem="Evidence is scattered across notes.",
    offer="A concise launch handoff.",
    test="Test the preview with ten reviewers.",
    success="Two buyers request a trial this week.",
)
CLOSED = dict(signup="closed", checkout="closed", download="closed", price="30", target="2027-01-01")


class Operations(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(b, "ROOT", self.root / "ops"))
        self.enterContext(patch.object(models, "STATE_DIR", self.root / "m"))
        self.enterContext(patch.object(chat, "STOP", self.root / "stop"))
        self.enterContext(patch.object(chat, "HERE", self.root))
        self.store = OrbMessages(self.root / "runtime")
        for obj, method in (
            (tools, "Bridge"),
            (chat.public_web, "answer"),
            (models, "PrivateModel"),
            (models.bolt, "generate"),
        ):
            self.enterContext(patch.object(obj, method, side_effect=AssertionError(method)))
        self.net = self.enterContext(patch.object(b.atom, "check", return_value=CLOSED))
        self.engine = Mock()
        self.lease = self.enterContext(
            patch.object(chat.warm, "lease", side_effect=lambda k, *args: nullcontext(chat.warm.Turn(self.engine, k)))
        )
        self.engine.generate.return_value = {
            "choices": [{"message": {"role": "assistant", "content": json.dumps(SAMPLE)}, "finish_reason": "stop"}]
        }
        self.enterContext(
            patch.object(
                chat.adapter,
                "prepare_turn",
                side_effect=lambda txt, *args: dict(
                    api_text="Test" + chat.companion._SPLIT + chat.companion.bubble_body(txt)
                ),
            )
        )

    def send(self, body, extra=None):
        item = self.store.post_human(body)
        result = chat.respond(
            chat.companion.BUBBLE + body,
            extra,
            chat.context(self.store.rows()),
            lambda phase: None,
            input_id=item["input_id"],
            keep_warm=True,
        )
        self.assertEqual(result["orb_tools_completed"], [])
        text = result["text"]
        self.assertLessEqual(len(text), 4000)
        self.store.settle(item["id"], reply=text)
        return text

    def test_check_requires_current_explicit_request(self):
        self.assertIn("ATOM", self.send("/business"))
        self.net.assert_not_called()
        report = self.send("/business check")
        self.assertIn("checkout closed", report)
        self.assertIn("January 1, 2027", report)
        self.assertIn("$30/month", report)
        self.assertIn("signup closed", self.send("/business"))
        self.net.assert_called_once()
        self.engine.generate.assert_not_called()

    def test_failed_site_check_does_not_imply_checkout_is_working(self):
        self.net.side_effect = RuntimeError("missing")
        self.assertIn("couldn’t verify", self.send("/business check"))
        self.assertNotIn("signup closed", self.send("/business"))

    def test_cohort_prioritizes_gaps_and_validates_counts(self):
        old = (date.today() - timedelta(days=4)).isoformat()
        today = date.today().isoformat()
        self.assertIn("activate", self.send(f"/business cohort {today} 14 9 3 0 0"))
        self.assertIn("no more people", self.send(f"/business cohort {today} 22 9 5 7 6"))
        self.assertIn("predates", self.send(f"/business cohort {old} 22 9 5 3 1"))
        self.assertIn("14 visits", self.send("/business"))
        self.assertIn("signups to paid", self.send(f"/business cohort {today} 14 9 2 2 2"))
        self.assertIn("another build", self.send(f"/business cohort {today} 14 14 14 14 14"))
        self.net.assert_not_called()

    def test_manual_override_and_preview(self):
        models.command("/model bolt")
        self.assertIn("Saved draft #1", self.send("/venture new testing releases"))
        self.assertEqual(models.read("last"), "bolt")
        self.assertTrue((b.ROOT / "offer-1.html").is_file())
        self.assertEqual((b.ROOT / "offer-1.html").stat().st_mode & 0o777, 0o600)
        self.assertIn("Quiet Handoff", self.send("/venture show 1"))
        self.assertIn("Existing draft", self.send("/venture new testing releases"))
        self.assertIn("Recorded", self.send("/venture log 1 10 3"))
        self.assertEqual(self.engine.generate.call_count, 2)
        self.net.assert_not_called()

    def test_venture_does_not_inherit_transcript_or_permissions(self):
        self.store.settle(self.store.post_human("A private topic")["id"], reply="Previous private answer")
        self.send("/venture new")
        args = self.engine.generate.call_args
        self.assertNotIn("private topic", str(args.args))
        self.assertNotIn("Previous private answer", str(args.args))
        self.assertNotIn("tools", args.kwargs)
        self.assertEqual(args.kwargs["response_format"], b.FORMAT)

    def test_discard_invalid_model_response(self):
        self.engine.generate.return_value["choices"][0]["message"]["content"] = '{"name":"x"}'
        self.assertIn("couldn’t verify", self.send("/venture new"))
        self.assertFalse((b.ROOT / "ventures.sqlite3").exists())

    def test_business_and_simulations_stay_out_of_ordinary_inference(self):
        self.send("/business check")
        self.send("/paper new Fiction 900")
        self.send("/paper buy Fiction SIM-RED 4 12 1")
        self.assertIn("net P&L", self.send("/paper compare"))
        self.send("/venture new")
        self.assertFalse(chat.context(self.store.rows()))
        self.engine.generate.return_value["choices"][0]["message"]["content"] = "Ready."
        self.assertEqual(self.send("Tell me more about design."), "Ready.")
        text = str(self.engine.generate.call_args.args)
        for term in ("Fiction", "/paper", "Quiet Handoff", "checkout closed", "900", "SIM-RED"):
            self.assertNotIn(term, text)
        self.net.assert_called_once()

    def test_never_execute_from_question_or_quote(self):
        self.engine.generate.return_value["choices"][0]["message"]["content"] = "Message only."
        self.send("/business check", {"question": "blocked"})
        self.send('Explain "/business check" to me.')
        self.send("/venture new", {"question": "blocked"})
        self.send("/paper new Test 300", {"question": "blocked"})
        self.net.assert_not_called()
        self.assertFalse(b.ROOT.exists())

    def test_untrusted_folder_is_refused(self):
        destination = self.root / "elsewhere"
        destination.mkdir(mode=0o700)
        b.ROOT.symlink_to(destination)
        self.assertIn("couldn’t verify", self.send("/business"))
        self.assertFalse(list(destination.iterdir()))

    def test_private_priority_changes_with_the_observed_bottleneck(self):
        self.assertIn("signup", b.priority())
        self.assertFalse(b.ROOT.exists())
        self.send("/business cohort " + date.today().isoformat() + " 12 7 3 0 0")
        self.assertIn("activate", b.priority())
        b.observe(CLOSED)
        self.assertIn("signup", b.priority())
        b.observe(dict(CLOSED, signup="unknown"))
        self.assertIn("subscription", b.priority())
        self.net.assert_not_called()
        self.lease.assert_not_called()

    def test_idle_review_pauses_and_does_not_generate_or_call_out(self):
        state = b.LocalReview()
        pool = Mock()
        pool.submit.return_value.result.return_value = "Next verification"
        self.assertIsNone(state.poll(pool, now=0, enabled=True, busy=True))
        pool.submit.assert_not_called()
        state.poll(pool, now=1, enabled=True, busy=False)
        self.assertEqual(state.poll(pool, now=3, enabled=True, busy=False), "Next verification")
        state.poll(pool, now=62, enabled=True, busy=False)
        pool.submit.assert_called_once_with(b.priority)
        state.poll(pool, now=64, enabled=True, busy=False)
        self.assertTrue(state.job)
        self.assertIsNone(state.poll(pool, now=65, enabled=False, busy=False))
        pool.submit.return_value.cancel.assert_called_once()
        self.net.assert_not_called()
        self.lease.assert_not_called()

    def test_no_saved_action_on_stop(self):
        chat.STOP.touch()
        with self.assertRaises(ValueError):
            self.send("/business check")
        self.net.assert_not_called()
        self.assertFalse(b.ROOT.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
