"""Only retained evidence can carry a proposed check."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_life as life
import francis_life_state as state


def reply(**fields):
    return dict(choices=[dict(finish_reason="stop", message=dict(role="assistant", content=json.dumps(fields)))])


FACT = dict(
    key="private-source", kind="review", day="2026-01-01", fact="I reviewed ATOM signup and access.", outcome=""
)
QUESTION = "Could a public signup notice leave existing access unclear?"
CHECK = "Compare the signup notice with the documented access policy."


def choice():
    return reply(possibility=QUESTION)


def lesson():
    return reply(check=CHECK)


class Life(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(chat.activity, "ROOT", home / "activity"))
        for module in (life, chat):
            self.enterContext(patch.object(module, "STOP", home / "STOP"))
        self.enterContext(patch.object(life.pm, "_available", return_value=123456))
        self.mode = self.enterContext(patch.object(life.models, "read", return_value="auto"))
        self.records = [FACT.copy()]
        self.enterContext(patch.object(state.sources, "read", side_effect=lambda: [dict(r) for r in self.records]))
        self.model = Mock()
        self.launch = self.enterContext(patch.object(life.pm, "PrivateModel", return_value=nullcontext(self.model)))
        self.model.generate.side_effect = [choice(), lesson()]
        self.path = state.ROOT / "life.json"

    def test_no_work_before_enabled_and_exact_commands_only(self):
        self.assertIsNone(state.view())
        self.assertFalse(life.due())
        self.assertFalse(life.step())
        for prompt in ("repeat /life start", "/lifestyle", "What do you think of life?", "pause my life"):
            self.assertIsNone(life.handle(prompt))
        self.assertIn("/life", life.handle("/life start\n/goal"))
        self.assertFalse(state.ROOT.exists())
        self.launch.assert_not_called()

    def test_worker_lock_reflects_liveness_and_does_not_start_the_clock(self):
        fd = life.watch_lock()
        try:
            self.assertTrue(state.watching())
            self.assertIsNone(state.view())
            self.assertIn("waiting", life.handle("/life start"))
            self.assertTrue(life.due())
        finally:
            os.close(fd)
        self.assertEqual(state.view()["phase"], "offline")

    def test_generations_never_set_facts_or_send_identifiers(self):
        life.handle("/life start")
        phases = []

        def generate(messages, **params):
            self.assertNotIn("tools", params)
            self.assertNotIn("private-source", str(messages))
            self.assertIn(FACT["fact"], str(messages))
            phase = state.view()["phase"]
            phases.append(phase)
            return choice() if phase == "choosing" else lesson()

        self.model.generate.side_effect = generate
        self.assertTrue(life.step())
        self.assertEqual(phases, ["choosing", "reflecting"])
        self.assertEqual(self.launch.call_args.args[0], "qwen")
        report = life.handle("/journal")
        self.assertLess(report.index("Recorded"), report.index("What if"))
        self.assertIn(QUESTION, report)
        self.assertIn(CHECK, report)
        self.assertNotIn(FACT["fact"], self.path.read_text())
        self.assertNotIn(FACT["key"], self.path.read_text())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(state.ROOT.stat().st_mode), 0o700)

    def test_empty_or_generic_reply_never_launches_inference(self):
        self.records.clear()
        life.handle("/life start")
        self.assertFalse(life.step())
        self.records.append(dict(FACT, kind="reply", day="", fact="I answered a message in Reply."))
        self.assertIn("Time unavailable", life.handle("/journal"))
        self.assertFalse(life.step())
        self.launch.assert_not_called()

    def test_completed_record_is_never_treated_as_an_open_question(self):
        life.handle("/life start")
        self.model.generate.side_effect = [reply(possibility="Could the review be incomplete?")]
        self.assertFalse(life.step())
        self.model.generate.side_effect = [choice(), reply(check="Look for an entry in the signup log.")]
        self.assertFalse(life.step())
        self.assertEqual(state.read()["history"], [])

    def test_pause_while_choosing_discards_turn(self):
        life.handle("/life start")

        def interrupt(*args, **kwargs):
            self.assertFalse(life.due())
            self.assertIn("paused", life.handle("/life pause"))
            return choice()

        self.model.generate.side_effect = interrupt
        self.assertFalse(life.step())
        self.assertTrue(life.paused())
        self.assertEqual(state.read()["history"], [])
        self.assertIsNone(state.read()["turn"])
        self.assertIn("paused", life.handle("/life next"))
        life.handle("/life resume")
        self.assertTrue(life.due())
        life.STOP.touch()
        self.assertFalse(life.due())

    def test_resume_keeps_review_clock_and_does_not_freeze_local_time(self):
        with patch.object(state.time, "time", return_value=10000):
            life.handle("/life start")
        with patch.object(state.time, "time", return_value=10600):
            life.handle("/life pause")
            previous = state.view()
        with patch.object(state.time, "time", return_value=13600):
            life.handle("/life pause")
            self.assertNotEqual(previous["local_time"], state.view()["local_time"])
            life.handle("/life resume")
            self.assertEqual(previous["sim_time"], state.view()["sim_time"])

    def test_7x_cadence_no_repeat_no_catchup_when_evidence_runs_out(self):
        with patch.object(state.time, "time", return_value=2000):
            life.handle("/life start")
            self.assertTrue(life.step())
            self.records[0]["outcome"] = "The prediction was confirmed."
            self.assertFalse(life.due())
        with patch.object(state.time, "time", return_value=2000 + 86400):
            self.assertTrue(life.due())
            self.mode.return_value = "bolt"
            self.model.generate.side_effect = [choice(), lesson()]
            self.assertTrue(life.step())
            self.assertEqual(state.read()["slot"], 28)
            self.assertEqual(self.launch.call_args.args[0], "bolt")
        with patch.object(state.time, "time", return_value=2000 + 2 * 86400):
            self.assertFalse(life.due())
            self.assertIn("new evidence", life.handle("/life next"))
            self.assertEqual(len(state.read()["history"]), 2)

    def test_changed_or_deleted_record_cannot_support_a_stale_proposal(self):
        life.handle("/life start")
        self.assertTrue(life.step())
        self.records[0]["outcome"] = "You reported that the test was unclear."
        self.assertNotIn(QUESTION, life.handle("/journal"))
        self.records.clear()
        self.assertNotIn(FACT["fact"], life.handle("/journal"))
        self.assertEqual(state.view(fresh=True)["entries"], [])

    def test_recheck_before_commit(self):
        life.handle("/life start")

        def change(*args, **kwargs):
            if state.view()["phase"] == "choosing":
                return choice()
            self.records.clear()
            return lesson()

        self.model.generate.side_effect = change
        self.assertFalse(life.step())
        self.assertFalse(state.read()["history"])

    def test_forget_pauses_and_clears_proposals_only(self):
        life.handle("/life start")
        self.assertTrue(life.step())
        life.handle("/life forget")
        self.assertTrue(life.paused())
        self.assertFalse(state.read()["history"])
        self.assertIn(FACT["fact"], life.handle("/journal"))
        self.assertNotIn(CHECK, life.handle("/journal"))

    def test_no_scores_invented_measurements_action_claims_or_calls(self):
        life.handle("/life start")
        before = state.read()
        tool = lesson()
        tool["choices"][0]["message"]["tool_calls"] = [{"name": "unexpected"}]
        for bad in (
            reply(check="Verify 99% accuracy."),
            reply(check="I ran the test."),
            reply(check="Check $7."),
            tool,
            dict(choices=[]),
        ):
            self.model.generate.side_effect = [choice(), bad]
            self.assertFalse(life.step())
            self.assertEqual(state.read(), before)
        self.model.generate.side_effect = [reply(possibility="The test is complete.")]
        self.assertFalse(life.step())

    def test_unavailable_model_and_dead_process_do_not_light_the_map(self):
        life.handle("/life start")
        self.launch.side_effect = life.pm.PrivateUnavailable()
        self.assertFalse(life.step())
        self.assertTrue(life.due())
        with state.edit() as data:
            data["turn"] = dict(pid=os.getpid(), start=0, at=state.time.time(), phase="choosing", engine="qwen")
        self.assertTrue(life.due())
        self.assertNotIn(state.view()["phase"], state.PHASES)

    def test_readers_ignore_shared_or_linked_journals(self):
        life.handle("/life start")
        original = self.path.read_bytes()
        self.path.chmod(0o644)
        self.assertIsNone(state.view())
        self.path.chmod(0o600)
        target = self.path.with_name("elsewhere")
        self.path.rename(target)
        self.path.symlink_to(target)
        self.assertFalse(life.due())
        life.handle("/life pause")
        self.assertEqual(target.read_bytes(), original)

    def test_direct_chat_lookup_no_model_tools_or_history_crossover(self):
        self.records[0]["day"] = state.time.strftime("%Y-%m-%d")
        life.handle("/life start")
        with patch.object(chat.models, "choose", side_effect=AssertionError("model")):
            for prompt in ("/life", "/journal", "/life journal", "How was your day?", "Tell me about your life"):
                result = chat.respond(chat.companion.BUBBLE + prompt, None, [])
                self.assertEqual(result["orb_tools_completed"], [])
                self.assertIn(FACT["fact"], result["text"])
                self.assertEqual(chat.continuity._select([(prompt, "old record")], "What else?"), [])


if __name__ == "__main__":
    unittest.main()
