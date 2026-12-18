"""Exercise the private worksheet against disposable, committed Reply exchanges."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_direction as direction  # noqa: E402
import francis_goal_work as work  # noqa: E402
import francis_journal_sources as sources  # noqa: E402

FIELDS = dict(
    aim="keep the selected item visible",
    reason="The current position may obscure the selection",
    first="compare two placements in a sketch",
    success="the selection stays visible for 3 changes",
)
AIM = direction.render(json.dumps(FIELDS))


class GoalWork(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.chat = self.root / "messages.sqlite3"
        self.enterContext(patch.object(sources, "CHAT", self.chat))
        self.enterContext(patch.object(sources, "REVIEWS", self.root / "unused"))
        self.chat.touch(mode=0o600)
        self.db = self.enterContext(closing(sqlite3.connect(self.chat)))
        self.db.execute("""CREATE TABLE message(
            id INTEGER PRIMARY KEY, author TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
            reply_to INTEGER, expires REAL, input_id TEXT UNIQUE)""")

    def pair(self, question="/goal new", response=AIM):
        token = uuid.uuid4().hex
        with self.db:
            ident = self.db.execute(
                "INSERT INTO message VALUES(NULL,'You',?,'complete',NULL,NULL,?)", (question, token)
            ).lastrowid
            answer = self.db.execute(
                "INSERT INTO message VALUES(NULL,'Francis',?,'ready',?,NULL,NULL)", (response, ident)
            ).lastrowid
        return dict(kind="goal", key=sources._key("reply", ident, token, answer))

    def test_private_draft_has_a_specific_trial_and_no_raw_prompt_or_claim(self):
        row = self.pair("I keep losing my place when PRIVATE changes.")
        before = self.chat.read_bytes()
        result = "\n".join(work.worksheet(row))
        for text in (*FIELDS.values(), "Constraint", "Acceptance test", "Unverified", "targets", "Private trial"):
            self.assertIn(text, result)
        self.assertNotIn("PRIVATE", result)
        self.assertEqual(self.chat.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.chat])
        for item in (None, {}, dict(row, kind="reply"), dict(row, key="a" * 64)):
            self.assertEqual(work.worksheet(item), [])

    def test_status_echo_resolves_to_original_and_never_recovers_deleted_source(self):
        row = self.pair()
        for prompt in ("/goal", "What’s your goal?"):
            echo = self.pair(prompt)
            self.assertEqual(work.worksheet(echo), [])
            self.assertTrue(work.worksheet(row))
        with self.db:
            self.db.execute("DELETE FROM message WHERE id IN (1,2)")
        self.assertEqual(work.worksheet(row), [])
        self.assertEqual(work.worksheet(echo), [])

    def test_corrected_constraint_is_escaped_and_only_the_latest_proposal_survives(self):
        original = self.pair()
        prompt = "Actually, keep [selection] **visible** <only>."
        response = direction.render(json.dumps(FIELDS), correction=prompt)
        corrected = self.pair(prompt, response)
        self.assertFalse(work.worksheet(original))
        text = "\n".join(work.worksheet(corrected))
        self.assertIn(r"\[selection\] \*\*visible\*\* &lt;only&gt;", text)
        self.assertNotIn(prompt, text)
        impostor = self.pair("/goal rethink", response)
        self.assertFalse(work.worksheet(impostor))
        self.assertFalse(work.worksheet(corrected))

    def test_done_clear_rethink_and_malformed_proposals(self):
        for command, message in (("/goal done", direction.FINISHED), ("Drop that goal", direction.CLEARED)):
            previous = self.pair()
            active = self.pair("/goal rethink")
            self.assertFalse(work.worksheet(previous))
            self.assertTrue(work.worksheet(active))
            self.pair(command, message)
            self.assertFalse(work.worksheet(active))
        self.assertFalse(work.worksheet(self.pair("Quote this", AIM)))
        self.assertFalse(work.worksheet(self.pair(response=AIM + " untrusted tail")))
        self.assertFalse(work.worksheet(self.pair(response=AIM.replace("sketch", "sketch at example.test"))))

    def test_private_snapshot_must_be_stable_unambiguous_and_current(self):
        row = self.pair()
        with patch.object(sources, "_snapshot", side_effect=[1, 1, 2]):
            self.assertFalse(work.worksheet(row))
        self.chat.chmod(0o644)
        self.assertFalse(work.worksheet(row))
        self.chat.chmod(0o600)
        with self.db:
            self.db.execute("INSERT INTO message VALUES(NULL,'Francis','duplicate','ready',1,NULL,NULL)")
        self.assertFalse(work.worksheet(row))
        self.chat.unlink()
        self.assertFalse(work.worksheet(row))
        self.assertFalse(self.chat.exists())


if __name__ == "__main__":
    unittest.main()
