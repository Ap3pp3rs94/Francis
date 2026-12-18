"""The journal receives only controlled facts from disposable test sources."""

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
import francis_journal_sources as sources  # noqa: E402


class JournalSources(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.chat = self.root / "messages.sqlite3"
        self.reviews = self.root / "judgment.json"
        self.enterContext(patch.object(sources, "CHAT", self.chat))
        self.enterContext(patch.object(sources, "REVIEWS", self.reviews))

    def store(self):
        self.chat.touch(mode=0o600)
        self.db = self.enterContext(closing(sqlite3.connect(self.chat)))
        self.db.execute("""CREATE TABLE message(
            id INTEGER PRIMARY KEY, author TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL,
            reply_to INTEGER, expires REAL, input_id TEXT UNIQUE)""")

    def pair(self, question="PRIVATE QUESTION", response="PRIVATE ANSWER", status="complete"):
        token = uuid.uuid4().hex
        with self.db:
            row = self.db.execute(
                "INSERT INTO message VALUES(NULL,'You',?,?,NULL,NULL,?)", (question, status, token)
            ).lastrowid
            if response:
                self.db.execute("INSERT INTO message VALUES(NULL,'Francis',?,'ready',?,NULL,NULL)", (response, row))
        return row

    def notebook(self, count=1):
        rows = []
        for i in range(1, count + 1):
            rows.append(
                dict(
                    id=i,
                    kind="review",
                    day="2025-02-18",
                    key="atom_access",
                    snapshot=f"{i:064x}",
                    result="",
                    prediction=None,
                    scorecard="",
                    focus="PRIVATE FOCUS",
                    why="PRIVATE REASON",
                )
            )
        self.data = dict(events=rows, paused=False, serial=count, last_idle="")
        self.save()
        return rows

    def save(self):
        self.reviews.touch(mode=0o600)
        self.reviews.write_text(json.dumps(self.data))

    def test_missing_sources_are_never_created(self):
        self.assertEqual(sources.read(), [])
        self.assertFalse(list(self.root.iterdir()))

    def test_only_verified_notice_category_and_date_cross_the_boundary(self):
        row = self.notebook()[0]
        row["evidence"] = "ATOM’s public notice on 2025-02-17 lists signup as closed. PRIVATE REASON"
        self.save()
        (item,) = sources.read()
        self.assertIn("listed signup as closed on 2025-02-17", item["fact"])
        self.assertNotIn("PRIVATE", str(item))
        row["evidence"] = row["evidence"].replace("02-17", "02-19")
        self.save()
        self.assertNotIn("listed signup", sources.read()[0]["fact"])

    def test_actual_pair_goal_and_deletion_with_no_text_or_side_effects(self):
        self.store()
        first = self.pair()
        self.pair(
            "/goal new",
            "My aim is to improve PRIVATE. A trial will help.\n\nFirst, I’d try it. I’ll know it’s working when it passes.",
        )
        before = self.chat.read_bytes()
        rows = sources.read()
        self.assertEqual([x["kind"] for x in rows], ["goal", "reply"])
        self.assertNotIn("PRIVATE", str(rows))
        for row in rows:
            self.assertEqual(set(row), {"key", "day", "kind", "fact", "outcome"})
            self.assertRegex(row["key"], r"^[0-9a-f]{64}$")
            self.assertEqual((row["day"], row["outcome"]), ("", ""))
        self.assertEqual(self.chat.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.chat])
        with self.db:
            self.db.execute("DELETE FROM message WHERE id=? OR reply_to=?", (first, first))
        self.assertEqual(sources.read(), rows[:1])

    def test_incomplete_ambiguous_or_unattributed_turns_are_excluded(self):
        self.store()
        self.pair(status="sending")
        self.pair(status="unconfirmed")
        self.pair(response=None)
        duplicate = self.pair()
        invalid = self.pair()
        with self.db:
            self.db.execute("INSERT INTO message VALUES(NULL,'Francis','other','ready',?,NULL,NULL)", (duplicate,))
            self.db.execute("UPDATE message SET input_id=NULL WHERE id=?", (invalid,))
        self.assertEqual(sources.read(), [])
        self.pair()
        self.db.execute("UPDATE message SET status='sending' WHERE author='You'")
        self.assertEqual(sources.read(), [])
        self.db.rollback()
        self.assertEqual(len(sources.read()), 1)

    def test_commands_old_simulation_and_journal_questions_cannot_feed_the_journal(self):
        self.store()
        for text in (
            "/journal",
            "/life time",
            "/judgment",
            "What did you do today?",
            "What are you considering?",
            "Show me your life",
            "How was your simulated day?",
            "What happened in Linden Quay?",
            "Hey Francis, what time is it?",
            "What’s today's date?",
        ):
            self.pair(text)
        self.pair("And then?", "In Linden Quay, something happened.")
        self.assertEqual(sources.read(), [])

    def test_latest_eight_pairs_and_twelve_reviews_have_distinct_stable_keys(self):
        self.store()
        for _ in range(10):
            self.pair()
        self.notebook(15)
        rows = sources.read()
        self.assertEqual([r["kind"] for r in rows], ["reply"] * 8 + ["review"] * 12)
        self.assertEqual(len({r["key"] for r in rows}), 20)
        self.assertEqual(rows, sources.read())
        self.pair()
        self.assertEqual(sources.read()[1:8], rows[:7])

    def test_review_updates_keep_identity_and_separate_forecast_from_owner_report(self):
        row = self.notebook()[0]
        row.update(
            kind="challenge",
            key="venture_67823",
            prediction=dict(key="venture_67823", claim="PRIVATE CLAIM"),
            scorecard="pending",
        )
        self.save()
        (initial,) = sources.read()
        self.assertEqual(initial["kind"], "challenge")
        self.assertIn("pending", initial["outcome"])
        for forecast, report in (("confirmed", "refuted"), ("missed", "supported"), ("inconclusive", "unclear")):
            row.update(result=report, scorecard=forecast)
            self.save()
            (current,) = sources.read()
            self.assertEqual(current["key"], initial["key"])
            self.assertIn(forecast, current["outcome"])
            self.assertIn(report, current["outcome"])
            self.assertNotIn("PRIVATE", str(current))
            self.assertNotIn("67823", current["fact"])

    def test_pause_forget_replacement_and_bad_review_never_reuse_previous_data(self):
        self.store()
        self.pair()
        replies = sources.read()
        row = self.notebook()[0]
        row.update(kind="idle")
        self.save()
        self.assertEqual(sources.read()[-1]["kind"], "idle")
        self.data["paused"] = True
        self.save()
        self.assertEqual(sources.read(), replies)
        self.data["paused"] = False
        row["key"] = "PRIVATE"
        self.save()
        self.assertEqual(sources.read(), replies)
        self.reviews.unlink()
        self.assertEqual(sources.read(), replies)

    def test_private_regular_files_only_and_independent_failures(self):
        self.store()
        self.pair()
        self.notebook()
        self.chat.chmod(0o644)
        self.assertEqual([r["kind"] for r in sources.read()], ["review"])
        self.chat.chmod(0o600)
        self.reviews.rename(self.root / "target")
        self.reviews.symlink_to(self.root / "target")
        self.assertEqual([r["kind"] for r in sources.read()], ["reply"])
        self.root.chmod(0o755)
        self.assertEqual(sources.read(), [])


if __name__ == "__main__":
    unittest.main()
