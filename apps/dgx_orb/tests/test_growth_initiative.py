"""Selection and follow-through use retained outcomes and bounded local sources."""

from contextlib import nullcontext
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_journal_work as work
import francis_life as life
import francis_life_state as state


def review(index, *, topic="atom_cohort", score="", result=""):
    day = "2026-01-01"
    key = state.sources._key("review", index, "review", day, topic, "a" * 64)
    event = dict(id=index, kind="review", day=day, key=topic, snapshot="a" * 64, result=result, scorecard=score)
    outcome = " ".join(filter(None, (state.sources._FORECAST[score], state.sources._REPORT[result])))
    row = dict(
        kind="review", day=day, key=key, fact="I reviewed " + state.sources._TOPICS[topic] + ".", outcome=outcome
    )
    return row, event


def proposed(row):
    return dict(
        source=state.version(row),
        engine="bolt",
        at=time.time(),
        possibility="Could demand have changed?",
        check="Compare two separate samples.",
    )


class Initiative(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(state, "_cache", None))
        for module in (work, life):
            self.enterContext(patch.object(module, "STOP", home / "STOP"))
        self.normal, self.normal_event = review(2, topic="baseline")
        self.miss, self.miss_event = review(1, score="missed")
        self.rows = [self.normal, self.miss]
        self.enterContext(patch.object(state.sources, "read", side_effect=lambda: [r.copy() for r in self.rows]))
        self.enterContext(patch.object(state.sources, "_reviews", return_value=[]))
        self.enterContext(patch.object(life.pm, "_available", return_value=200000))
        self.enterContext(patch.object(life.models, "read", return_value="auto"))
        self.enterContext(patch.object(work.desk, "snapshot", return_value=["Synthetic sample."]))
        self.enterContext(
            patch.object(work.judgment, "_load", return_value={"events": [self.normal_event, self.miss_event]})
        )
        self.enterContext(patch.object(work.inquiry, "collect", return_value=[]))
        self.enterContext(patch.object(work.atom, "observe_access", side_effect=AssertionError("network")))
        self.enterContext(patch.object(work.forecasts, "evaluate", side_effect=AssertionError("rescoring")))
        self.model = self.enterContext(patch.object(life.pm, "PrivateModel", side_effect=AssertionError("model")))
        with state.edit() as data:
            data.update(paused_at=0, work_enabled=True, history=[proposed(self.normal)])

    def test_a_miss_takes_priority_over_an_older_pending_check_and_reaches_the_brief(self):
        self.model.side_effect = None
        self.model.return_value = nullcontext(object())

        def generate(model, instruction, evidence, fields, deadline):
            self.assertIn("missed forecast", evidence["purpose"])
            self.assertNotIn(self.miss["key"], str(evidence))
            self.assertEqual(state.current(state.read())["source"], state.version(self.miss))
            return dict(possibility="Could the conditions have changed?", check="Compare two independent samples.")

        with patch.object(life, "_generate", side_effect=generate):
            self.assertTrue(life.step())
        data = state.read()
        self.assertNotIn("work", work._note(data, self.normal))
        item = work._note(data, self.miss)["work"]
        self.assertIn("contradicted", item["verdict"])
        self.assertIn("assumptions", item["next"])
        report = state.work_file(item).read_text()
        self.assertIn("no independent sample", report)
        self.assertIn(work.intent(self.miss), report)
        self.assertIn(work.intent(self.miss), life.handle("/journal"))
        self.assertIn("forecast missed", life._update(self.miss, item))
        self.assertEqual(work.pending(data), self.normal)

    def test_a_reported_refutation_is_distinct_from_an_independent_forecast(self):
        refuted, event = review(3, result="refuted")
        self.rows.append(refuted)
        self.assertLess(work.priority(refuted), work.priority(self.miss))
        with patch.object(work.judgment, "_load", return_value={"events": [event]}):
            obs, verdict, next_step, lines = work._local(refuted)
        self.assertIn("you reported", next_step)
        message = life._update(refuted, dict(artifact="review-abcd.md", observed=obs))
        self.assertIn("you reported", message)
        self.assertNotIn("forecast missed", message)
        self.assertNotIn("you reported", work.intent(self.normal))

    def test_an_active_goal_beats_routine_checks_but_needs_a_current_worksheet(self):
        goal = dict(kind="goal", key="b" * 64, day="", fact="I proposed a goal in Reply.", outcome="")
        self.rows.append(goal)
        with state.edit() as data:
            data["history"].append(proposed(goal))
        with patch.object(work.goals, "worksheet", return_value=["## Synthetic trial"]) as worksheet:
            self.assertEqual(work.pending(state.read()), goal)
            worksheet.return_value = []
            self.assertEqual(work.pending(state.read()), self.normal)
        conflict, _ = review(5, topic="atom_conflict")
        self.assertLess(work.priority(conflict), work.priority(goal))
        self.assertEqual(work.intent(goal), work.intent(dict(goal, check="Do something else.")))

    def test_same_dated_notice_cannot_spend_another_public_read_without_new_evidence(self):
        first, _ = review(1, topic="atom_access")
        first["fact"] += " The public notice listed signup as closed on 2026-01-01."
        later = dict(first, key="e" * 64, day="2026-01-02")
        self.rows[:] = [later, first]
        saved = work._save(
            dict(
                plan="Read.",
                expected="Closed.",
                when="Earlier.",
                observed="Closed.",
                verdict="Unknown.",
                next="Check again.",
            ),
            "atom-access",
            b"Private test",
        )
        with state.edit() as data:
            data["history"] = [dict(proposed(first), work=saved), proposed(later)]
        self.assertIsNone(work.pending(state.read()))
        self.assertFalse(life.due())
        later["fact"] = later["fact"].replace("signup as closed", "download as closed")
        with state.edit() as data:
            data["history"][-1] = proposed(later)
        self.assertEqual(work.pending(state.read()), later)

    def test_completed_work_keeps_actual_save_order_when_priority_changes(self):
        with state.edit() as data:
            data["history"].append(proposed(self.miss))
        self.assertTrue(life.step())
        self.assertEqual(state.read()["history"][-1]["source"], state.version(self.miss))
        with state.edit() as data:
            data["slot"] = -1
        self.assertTrue(life.step())
        self.assertEqual(state.read()["history"][-1]["source"], state.version(self.normal))

    def test_high_priority_cannot_override_stop_or_source_withdrawal(self):
        with state.edit() as data:
            data["history"].append(proposed(self.miss))
        self.assertEqual(work.pending(state.read()), self.miss)
        life.STOP.touch()
        self.assertFalse(life.step())
        life.STOP.unlink()
        self.rows.remove(self.miss)
        self.assertFalse(work.run(self.miss))
        self.assertEqual(work.pending(state.read()), self.normal)
        self.assertFalse((state.ROOT / "work").exists())


if __name__ == "__main__":
    unittest.main()
