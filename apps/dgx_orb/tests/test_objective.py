"""Synthetic Home reviews. No live boards, models, GTK windows or worker processes."""

from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from importlib import import_module
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_autonomy as work
import francis_hive_review as hive
import francis_recap as recap
from francis_horizon import forecast
from francis_objective import objective


def item(key="first", status="queued", owner="self", parents=(), due=""):
    return dict(
        id=key,
        status=status,
        owner=owner,
        due=due,
        depends=parents,
        local=True,
        board="synthetic",
        revision="r1",
        title="Sensitive fixture title",
    )


def reading(*rows):
    return dict(
        state="current",
        scope="synthetic",
        key="revision-one",
        name="Sample",
        live=False,
        read_at=time.time(),
        cases=list(rows),
        items={r["id"]: r for r in rows},
        open=[r for r in rows if r["status"] != "done"],
    )


class Objectives(unittest.TestCase):
    def setUp(self):
        self.stop = Mock()
        self.stop.exists.return_value = False
        for module in (work, hive):
            self.enterContext(patch.object(module, "STOP", self.stop))
        self.enterContext(patch.object(work, "capacity", return_value=True))
        self.enterContext(patch.object(recap, "signals", return_value=()))
        self.review = self.enterContext(patch.object(work, "review", side_effect=self.receipt))
        self.model = Mock()
        self.model.memory.history.return_value = []
        self.model.fresh.side_effect = lambda view: view
        self.model._review.return_value = dict(
            state="current", recommendation="Private recommendation", dissent="Private alternative"
        )
        self.cancel = threading.Event()

    @staticmethod
    def receipt(model, view, key, cancel):
        base = next(r for r in forecast(view["cases"]) if r["id"] == key)
        released = [
            r["id"]
            for r in view["open"]
            if r["status"] in ("queued", "running")
            and [p for p in r["depends"] if view["items"][p]["status"] != "done"] == [key]
        ]
        return dict(
            state="agree",
            scope=view["scope"],
            selection=key,
            day=date.today().isoformat(),
            view_key=view["key"],
            baseline=base["state"],
            released=released,
            period=base["period"],
            seen=time.time(),
            authority_claim=False,
            steps=[
                dict(receiver_role=role, received=True, authority_claim=False)
                for role in ("specialist", "reviewer", "recorder")
            ],
        )

    def investigate(self, view):
        before = deepcopy(view)
        ticket = work.run(self.model, view, self.cancel)
        self.assertEqual(before, view)
        self.assertEqual(ticket.objective, objective(ticket, view))
        self.assertTrue(ticket.objective.startswith("I want"))
        self.assertNotIn("Sensitive", ticket.objective)
        self.assertNotIn("Private", ticket.objective)
        self.assertNotIn(ticket.scope, ticket.objective)
        self.assertNotIn("I’ll", ticket.objective)
        return ticket

    def test_unprompted_review_prioritizes_blocker_without_persisting_a_goal(self):
        view = reading(item(status="blocked"), item("next", parents=("first",)))
        self.model.snapshot.return_value = view
        result = work.prepare(self.model, "synthetic", self.cancel, None)
        self.assertIn("past this block", result.ticket.objective)
        self.assertIn("one follow-up", result.ticket.objective)
        self.assertIn("who can verify", result.ticket.objective)
        reused = work.prepare(self.model, "synthetic", self.cancel, result.ticket)
        self.assertTrue(reused.reused)
        self.assertEqual(reused.ticket.objective, result.ticket.objective)
        self.review.assert_called_once()
        self.assertEqual(
            {call[0] for call in self.model.mock_calls}, {"snapshot", "fresh", "memory.history", "_review"}
        )

    def test_no_open_work_generates_no_goal(self):
        self.model.snapshot.return_value = reading(item(status="done"))
        self.assertIsNone(work.prepare(self.model, "synthetic", self.cancel, None).ticket)
        self.review.assert_not_called()

    def test_dependency_count_and_ownership_change_what_success_means(self):
        for owner, phrase in (("self", "depends on you"), ("delegate", "each delegate")):
            with self.subTest(owner=owner):
                view = reading(
                    item(),
                    item("later", owner=owner, parents=("first",)),
                    item("final", owner=owner, parents=("first",)),
                )
                ticket = self.investigate(view)
                self.assertIn("2 follow-ups", ticket.objective)
                self.assertIn(phrase, ticket.objective)

    def test_alternatives_keep_their_own_goal(self):
        view = reading(item(status="blocked"), item("second", owner="delegate"))
        primary = self.investigate(view)
        first, second = work.pages(work.follow(self.model, view, self.cancel, primary))
        self.assertIn("block", first.objective)
        self.assertIn("handoff", second.objective)
        self.assertEqual(first.objective, primary.objective)
        self.assertEqual(second.objective, objective(second, view))

    def test_coverage_uncertainty_and_diagnostic_evidence(self):
        view = reading(item(owner=""))
        ticket = self.investigate(view)
        self.assertIn("no confirmed owner", ticket.objective)
        self.assertIn("timeline is incomplete", objective(replace(ticket, limited=True), view))
        self.assertIn("gap in the evidence", objective(replace(ticket, status="uncertain"), view))
        unknown = self.investigate(reading(item(status="unknown")))
        self.assertIn("status is unknown", unknown.objective)
        conflict = self.investigate(reading(item(), item("done", status="done", parents=("first",))))
        self.assertEqual(conflict.trial, "diagnostic")
        self.assertIn("conflicting prerequisite", conflict.objective)
        self.assertIsNone(conflict.finding)

    def test_urgent_dates_take_priority_over_assumed_backup_coverage(self):
        for days, phrase in ((-1, "deadline has passed"), (0, "due today"), (1, "due tomorrow"), (6, "due in 6 days")):
            with self.subTest(days=days):
                due = (date.today() + timedelta(days=days)).isoformat()
                ticket = self.investigate(reading(item(due=due)))
                self.assertIn(phrase, ticket.objective)

    def test_objective_cannot_cross_scope_day_or_source(self):
        view = reading(item())
        ticket = self.investigate(view)
        self.assertEqual(objective(None, view), "")
        for invalid in (
            dict(scope="elsewhere"),
            dict(key="changed"),
            dict(state="unavailable"),
            dict(open=[]),
            dict(read_at=time.time() - 172800),
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(objective(ticket, dict(view, **invalid)), "")
        for invalid in (
            dict(scope="elsewhere"),
            dict(version="later"),
            dict(source="other"),
            dict(authority_claim=True),
            dict(day=date.today() - timedelta(days=1)),
        ):
            finding = replace(ticket.finding, **invalid)
            self.assertEqual(objective(replace(ticket, finding=finding), view), "")

    def test_inspection_retires_a_goal_after_edit_expiry_or_stop(self):
        view = reading(item())
        ticket = self.investigate(view)
        c = work.Coordinator(self.model)
        self.addCleanup(c.close)
        for event in ("edit", "expiry", "stop"):
            with self.subTest(event=event):
                c.scope, c.ticket = view["scope"], ticket
                self.assertIs(c.inspect(self.model, view), ticket)
                if event == "edit":
                    c.local_change(self.model, view)
                elif event == "expiry":
                    c.ticket = replace(ticket, checked=time.time() - 180)
                else:
                    self.stop.exists.return_value = True
                self.assertIsNone(c.inspect(self.model, view))
                self.assertIsNone(c.ticket)

    def test_review_and_now_distinguish_primary_from_alternatives(self):
        view = reading(item(status="blocked"), item("second", owner="delegate"))
        ticket = work.follow(self.model, view, self.cancel, self.investigate(view))
        ui = Mock()
        home = Mock(view=view, model=self.model, closed=False, scope=view["scope"], dialog=None)
        home.attention.items = ()
        home.center.engine.error = False
        home.center.coordinator.inspect.return_value = ticket
        home.center.coordinator.awareness.connection = None
        home.model.guidance.return_value.linked = ()
        home.guard.side_effect = lambda fn: fn()

        def form(title, submit, fill):
            with patch.object(home, "dialog", Mock()):
                fill(Mock(), None)

        home.form.side_effect = form
        with patch.dict(sys.modules, {"francis_home_view": ui, "francis_recap_view": Mock()}):
            sys.modules.pop("francis_review_view", None)
            sys.modules.pop("francis_now_view", None)
            review = import_module("francis_review_view")
            now = import_module("francis_now_view")
            review.show(home, Mock())
            for index, page in enumerate(work.pages(ticket)):
                label = "ALTERNATIVE GOAL" if index else "MY GOAL"
                ui.txt.reset_mock()
                button = "Next investigation" if index else "Francis’s review"
                next(c.args[2] for c in ui.btn.call_args_list if c.args[1] == button)()
                text = [call.args[1] for call in ui.txt.call_args_list]
                self.assertIn(label, text)
                self.assertIn(page.objective, text)
                ui.txt.reset_mock()
                state = SimpleNamespace(
                    priority=page.key,
                    reason="Local review",
                    source=SimpleNamespace(observed=view["read_at"]),
                    changes=(),
                    compared=None,
                    visit=None,
                )
                with patch.object(now, "_situation", return_value=state):
                    now.show(home)
                text = [call.args[1] for call in ui.txt.call_args_list]
                self.assertIn(label, text)
                self.assertIn(page.objective, text)


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
            raise AssertionError("Unexpected external activity in objective test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
