"""Private journal integration using only temporary records, reports and a fake model."""

from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_direction as direction
import francis_life as life
import francis_life_state as state


def event(index, topic):
    return dict(
        id=index,
        day="2025-01-01",
        kind="review",
        key=topic,
        snapshot="a" * 64,
        prediction=None,
        scorecard="",
        result="",
        evidence="PRIVATE BUSINESS DETAIL",
    )


class ReviewContext(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(state, "ROOT", root / "index"))
        self.enterContext(patch.object(state.sources, "REVIEWS", root / "reviews.json"))
        self.enterContext(patch.object(state.sources, "CHAT", root / "messages.sqlite3"))
        for module in (life, life.work):
            self.enterContext(patch.object(module, "STOP", root / "stop"))
        self.enterContext(patch.object(life.models, "read", return_value="auto"))
        self.model = Mock()
        self.enterContext(patch.object(life.pm, "PrivateModel", return_value=nullcontext(self.model)))
        self.ticket = dict(pid=os.getpid(), start=1, at=time.time(), phase="preparing", engine="qwen")
        with state.edit() as data:
            data.update(paused_at=0, turn=self.ticket)

    def reviews(self, *events):
        path = state.sources.REVIEWS
        path.touch(mode=0o600)
        path.write_text(json.dumps(dict(events=events, serial=len(events), paused=False, last_idle="")))
        return state.sources.read()

    def save(self, row, *, observation="Local forecast comparison · pending.", kind="review"):
        metadata = dict(
            plan="PRIVATE PLAN",
            expected="PRIVATE EXPECTATION",
            observed=observation,
            verdict="PRIVATE VERDICT",
            next="PRIVATE SUGGESTION",
            when="PRIVATE TIME",
        )
        result = life.work._save(metadata, kind, b"PRIVATE REPORT")
        note = dict(
            source=state.version(row),
            engine="bolt",
            at=time.time(),
            possibility="Could demand change?",
            check="Compare two examples.",
            work=result,
        )
        with state.edit() as data:
            data["history"].append(note)
        return state.work_file(result)

    def perform(self, source, question="Could timing explain the difference?", check="Inspect an independent sample."):
        def answer(**fields):
            return dict(
                choices=[dict(finish_reason="stop", message=dict(role="assistant", content=json.dumps(fields)))]
            )

        self.model.generate.side_effect = [answer(possibility=question), answer(check=check)]
        life._perform(self.ticket, "auto", time.monotonic() + 30, source)

    def test_status_echoes_do_not_displace_a_retained_original_or_reopen_a_closed_goal(self):
        path = state.sources.CHAT
        path.touch(mode=0o600)
        db = self.enterContext(closing(sqlite3.connect(path)))
        db.execute("""CREATE TABLE message(
            id INTEGER PRIMARY KEY, author TEXT, body TEXT, status TEXT, reply_to INTEGER, expires REAL, input_id TEXT)""")
        proposal = direction.render(
            json.dumps(
                dict(
                    aim="keep text visible",
                    reason="The box can obscure a word",
                    first="compare two placements",
                    success="the selected word remains visible",
                )
            )
        )

        def pair(prompt, response):
            with db:
                key = db.execute(
                    "INSERT INTO message VALUES(NULL,'You',?,'complete',NULL,NULL,lower(hex(randomblob(16))))",
                    (prompt,),
                ).lastrowid
                db.execute("INSERT INTO message VALUES(NULL,'Francis',?,'ready',?,NULL,NULL)", (response, key))

        pair("/goal new", proposal)
        (original,) = state.sources.read()
        for _ in range(10):
            pair("What’s your current goal?", proposal)
        self.assertEqual(state.candidates(state.read()), [original])
        pair("/goal rethink", proposal)
        (newer,) = state.candidates(state.read())
        self.assertNotEqual(newer, original)
        pair("/goal done", direction.FINISHED)
        self.assertFalse(state.candidates(state.read()))

    def test_same_day_venture_identity_is_not_display_text(self):
        new, old = self.reviews(event(1, "venture_4242"), event(2, "venture_6060"))
        self.assertEqual(state.candidates(state.read()), [new, old])
        self.save(old)
        self.assertEqual(state.candidates(state.read()), [new])
        self.perform(new)
        self.assertNotIn("prior_verified_work", str(self.model.generate.call_args_list))

    def test_matching_work_informs_both_passes_without_leaking_any_copy(self):
        new, old = self.reviews(event(1, "venture_4242"), event(2, "venture_4242"))
        path = self.save(old)
        self.perform(new)
        self.assertEqual(self.model.generate.call_count, 2)
        for call in self.model.generate.call_args_list:
            payload = call.args[0][-1]["content"]
            self.assertIn("earlier forecast comparison was pending", payload)
            for private in (
                "PRIVATE",
                "4242",
                path.name,
                str(path),
                old["key"],
                "Could demand",
                "Compare two examples",
            ):
                self.assertNotIn(private, payload)

    def test_report_changes_and_evidence_corrections_invalidate_prior_work(self):
        first, second = event(1, "atom_cohort"), event(2, "atom_cohort")
        new, old = self.reviews(first, second)
        path = self.save(old)
        self.assertTrue(life._prior_work(state.read(), new))
        self.reviews(dict(first, result="refuted"), second)
        self.assertIsNone(life._prior_work(state.read(), new))
        self.reviews(first, second)
        path.write_bytes(b"edited")
        self.assertIsNone(life._prior_work(state.read(), new))

    def test_other_access_route_and_unrecognized_observations_do_not_transfer(self):
        first, second = event(1, "atom_access"), event(2, "atom_access")
        first["evidence"] = "ATOM’s public notice on 2025-01-01 lists signup as closed."
        second["evidence"] = first["evidence"].replace("signup", "download")
        new, old = self.reviews(first, second)
        self.save(old, observation="The homepage still lists signup as closed. PRIVATE", kind="atom-access")
        self.assertIsNone(life._prior_work(state.read(), new))
        second["evidence"] = first["evidence"]
        new, old = self.reviews(first, second)
        self.assertNotIn("PRIVATE", life._prior_work(state.read(), new)[0])
        with state.edit() as data:
            data["history"][0]["work"]["observed"] = "PRIVATE"
        self.assertIsNone(life._prior_work(state.read(), new))

    def test_duplicate_question_or_check_is_not_saved(self):
        new, old = self.reviews(event(1, "venture_4242"), event(2, "venture_4242"))
        self.save(old)
        for repeated in (dict(question="Could DEMAND change?"), dict(check="Compare two examples!")):
            with state.edit() as data:
                data["turn"] = self.ticket
            with self.assertRaises(ValueError):
                self.perform(new, **repeated)
            self.assertEqual(len(state.read()["history"]), 1)


if __name__ == "__main__":
    unittest.main()
