"""Local evidence, retained outcomes and privacy checks for nightly learning."""

from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_nightly as nightly
from orb_message_store import OrbMessages


_DAY = date(2026, 5, 21)
_TOMORROW = _DAY + timedelta(days=1)
_BAD_ANSWER = ("Calculate 181 * 7.", "The answer is 991.")
_BAD_JSON = ("Return only valid JSON. Give one color.", "{color: 'blue'}")
_WIN = dict(base="10" * 6, scope="11" * 6, source="01" * 6, check="10" * 6, transfer="11" * 6)


class LearningProgress(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inbox = OrbMessages(root / "runtime")
        self.prefs = nightly.Initiative(self.inbox.file.parent)
        self.prefs.configure(chat_context=True)
        for module, name, path in (
            (nightly, "STOP", root / "STOP"),
            (nightly.state, "ROOT", root / "journal"),
            (nightly.state.sources, "CHAT", self.inbox.file),
            (nightly.routes, "CHAT", self.inbox.file),
        ):
            self.enterContext(patch.object(module, name, path))
        self.enterContext(patch.object(nightly, "_misses", return_value=0))
        self.today = self.enterContext(patch.object(nightly, "date", wraps=date)).today
        self.today.return_value = _DAY
        with nightly.state.edit() as journal:
            journal.update(paused_at=0, work_enabled=True)
        nightly.configure(True)

    def send(self, question, reply, *, settle=True):
        item = self.inbox.post_human(question)
        nightly.observe(question, [], reply, item["input_id"])
        if settle:
            self.inbox.settle(item["id"], reply=reply)
        return item

    def test_narrow_checks_skip_ambiguous_results_examples_and_boundaries(self):
        signal = nightly.signals.signal
        for body, answer in (
            ("What is 8+3?", "11"),
            ("Calculate 4 × 4.", "4 × 4 = 16."),
            ("What is 4 - 6?", "The result is -2."),
            ("What is 12 / 7?", "2"),
            ("10-11", "3"),
            ("Suppose 2+2?", "3"),
            ("Calculate 5+1", "5+2 = 7"),
            ("Compute 2*3", "4 or maybe 6"),
            ("Return only valid JSON. Give one color.", '{"color":"red"}'),
            ("Return only JSON. Give a balance.", "I cannot access this account."),
            ("Return only JSON. Give one color.", "I don't know."),
            ("Explain this JSON.", "{bad}"),
        ):
            self.assertIsNone(signal(body, [], answer), body)
        self.assertEqual(signal("What is 8+3?", [], "8+3 = 14."), ("numbers", "mismatch"))
        self.assertEqual(signal(_BAD_JSON[0], [], _BAD_JSON[1]), ("constraints", "mismatch"))

    def test_settlement_edit_and_deletion_rechecked_before_selection(self):
        item = self.send(*_BAD_ANSWER, settle=False)
        self.assertFalse(nightly.progress()["topic"])
        self.inbox.settle(item["id"], reply=_BAD_ANSWER[1])
        self.assertEqual(nightly.progress()["topic"], "numbers")
        with self.inbox._transaction() as db:
            db.execute("UPDATE message SET body='1267' WHERE reply_to=?", (item["id"],))
        self.assertFalse(nightly.progress()["topic"])
        second = self.send(*_BAD_JSON)
        self.assertEqual(nightly.progress()["topic"], "constraints")
        with self.inbox._transaction() as db:
            db.execute(
                "DELETE FROM message WHERE reply_to=? OR id=?",
                (second["id"], second["id"]),
            )
        self.assertFalse(nightly.progress()["topic"])
        self.assertEqual(nightly.begin(_TOMORROW)["reason"], "rotation")

    def test_recurring_issue_wins_tie_only_with_fresh_evidence(self):
        self.send(*_BAD_ANSWER)
        first = nightly.begin(_TOMORROW)
        self.assertEqual((first["topic"], first["reason"]), ("numbers", "mismatch"))
        self.assertIn("arithmetic error", nightly.report(first))
        self.today.return_value = _TOMORROW
        self.assertFalse(nightly.progress()["topic"])
        self.send(*_BAD_ANSWER)
        self.send(*_BAD_JSON)
        next_day = _TOMORROW + timedelta(days=1)
        item = nightly.progress()
        self.assertEqual((item["topic"], item["count"], item["days"]), ("numbers", 1, 2))
        self.assertEqual(nightly.begin(next_day)["topic"], "numbers")
        self.today.return_value = next_day
        self.send(*_BAD_JSON)
        self.assertEqual(nightly.progress()["topic"], "constraints")

    def test_scores_are_held_out_and_regressions_never_become_a_method(self):
        self.send(*_BAD_ANSWER)
        run = nightly.begin(_TOMORROW)
        self.today.return_value = _TOMORROW
        run["scores"]["qwen"] = _WIN
        run["scores"]["bolt"] = dict(base="10" * 6)
        nightly.save_run(run)
        self.assertEqual(nightly.progress()["history"][0]["scores"], (("qwen", 6, 12, True),))
        run["scores"]["bolt"] = dict(_WIN, transfer="01" + "11" * 5)
        run["posted"] = True
        nightly.save_run(run)
        row = nightly.progress()["history"][0]
        self.assertTrue(row["posted"])
        self.assertIn(("bolt", 6, 11, False), row["scores"])
        self.assertTrue(nightly.guidance("qwen", _BAD_ANSWER[0], []))
        self.assertFalse(nightly.guidance("bolt", _BAD_ANSWER[0], []))

    def test_preview_does_not_commit_or_disclose_a_conversation(self):
        self.assertFalse(nightly.progress()["topic"])
        token = self.send(*_BAD_ANSWER)["input_id"]
        self.send(*_BAD_ANSWER)
        before = nightly.read()
        preview = nightly.progress()
        self.assertEqual(
            (preview["topic"], preview["basis"], preview["count"]),
            ("numbers", "mismatch", 2),
        )
        self.assertEqual(before, nightly.read())
        self.assertFalse(preview["history"])
        for text in (*_BAD_ANSWER, token, nightly.routes._hash(token)):
            self.assertNotIn(text, json.dumps(preview))
        with patch.object(nightly.routes, "_verified", side_effect=OSError):
            self.assertTrue(nightly.progress()["limited"])
            self.assertFalse(nightly.progress()["topic"])
        self.prefs.configure(muted=True)
        self.assertIsNone(nightly.progress())
        self.prefs.configure(muted=False)
        nightly.STOP.touch()
        self.assertIsNone(nightly.progress())
        nightly.STOP.unlink()
        nightly.configure(False)
        self.assertIsNone(nightly.progress())
        nightly.forget()
        self.assertIsNone(nightly.progress())

    def test_trial_is_distinct_from_recurring_history(self):
        nightly.practice.enroll(_DAY)
        (row,) = nightly.progress()["history"]
        self.assertEqual(row["basis"], "trial")
        self.assertFalse(row["scores"])
        nightly.begin(_TOMORROW)
        (row,) = nightly.progress(_TOMORROW)["history"]
        self.assertEqual(row["basis"], "rotation")
        self.assertFalse(nightly.progress(_TOMORROW)["topic"])


if __name__ == "__main__":
    unittest.main()
