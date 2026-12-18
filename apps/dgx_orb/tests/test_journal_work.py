"""Offline journal work with disposable private storage and synthetic observations."""

from contextlib import contextmanager, nullcontext
import hashlib
import json
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_journal_work as work
import francis_life as life
import francis_life_state as state


def notice(step="signup", day="2026-01-01"):
    return dict(
        key=hashlib.sha256((step + day).encode()).hexdigest(),
        kind="review",
        day=day,
        fact=f"I reviewed ATOM signup and access. The public notice listed {step} as closed on {day}.",
        outcome="",
    )


GOAL = dict(key="b" * 64, kind="goal", day="", fact="I proposed a goal in Reply.", outcome="")
ORDINARY = dict(key="c" * 64, kind="reply", day="", fact="I answered a message in Reply.", outcome="")
PROPOSAL = "Check a model-generated instruction that must never be executed."


class JournalWork(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))

        def mock(obj, name, **args):
            return self.enterContext(patch.object(obj, name, **args))

        for module in (life, work):
            self.enterContext(patch.object(module, "STOP", home / "STOP"))
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(state, "_cache", None))
        self.enterContext(patch.object(work.judgment.business, "ROOT", home / "business"))
        self.clock = mock(state.time, "time", return_value=1770000000)
        mock(state, "_started", return_value=27)
        self.rows = []
        mock(state.sources, "read", side_effect=lambda: [r.copy() for r in self.rows])
        self.goals = mock(work.goals, "worksheet", return_value=[])
        self.notebook = mock(work.judgment, "_load", return_value={"events": []})
        self.findings = mock(work.inquiry, "collect", return_value=[])
        self.evaluate = mock(work.forecasts, "evaluate", return_value=("pending", "No separate sample yet."))
        self.snapshot = mock(work.desk, "snapshot", return_value=["- Synthetic count only."])
        self.public = mock(
            work.atom,
            "observe_access",
            return_value=dict(
                status=dict(signup="closed", checkout="unknown", download="unknown", price="unknown", target="unknown"),
                maintenance=False,
                error=False,
            ),
        )
        mock(work.atom, "HTTPSConnection", side_effect=AssertionError("network"))
        mock(work.judgment, "_save", side_effect=AssertionError("notebook write"))
        mock(life.models, "read", return_value="auto")
        mock(life.pm, "_available", return_value=200000)
        self.launch = mock(life.pm, "PrivateModel", side_effect=AssertionError("model"))
        self.stats = mock(life.routes, "summary", return_value="Only aggregate timing.")
        self.clear = mock(life.routes, "forget", return_value="Timing forgotten.")
        self.directory = state.ROOT / "work"

    def enable(self, *rows):
        self.rows = list(rows)
        life.handle("/life start")
        with state.edit() as data:
            data["history"] = [
                dict(
                    source=state.version(r),
                    engine="qwen",
                    at=self.clock.return_value,
                    possibility="Could the underlying conditions differ?",
                    check=PROPOSAL,
                )
                for r in self.rows
            ]
        self.assertIn("Private work · enabled", life.handle("/life work on"))

    def saved(self):
        data = state.read()
        self.assertIsNone(data["turn"])
        item = data["history"][0]["work"]
        self.assertEqual(item["status"], "saved")
        path = state.work_file(item)
        self.assertEqual(path, self.directory / item["artifact"])
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), item["digest"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        return path

    def test_controls_are_exact_and_learning_does_not_start_a_journal(self):
        self.assertIsNone(life.handle("Please repeat /life work on"))
        self.assertIn("/life work on", life.handle("/life work on\n/journal"))
        self.assertIn("/life start", life.handle("/journal work on"))
        self.assertEqual(life.handle("/life learning"), "Only aggregate timing.")
        self.assertEqual(life.handle("/journal learning forget"), "Timing forgotten.")
        self.stats.assert_called_once_with()
        self.clear.assert_called_once_with()
        self.assertTrue(life.private_turn("/life learning forget"))
        self.assertFalse(state.ROOT.exists())
        self.assertIn("Private work · off", life.handle("/life start"))
        self.assertIn("No verified work", life.handle("/journal work"))
        self.public.assert_not_called()
        self.launch.assert_not_called()

    def test_existing_journal_does_not_gain_permissions_on_upgrade(self):
        self.enable(notice())
        path = state.ROOT / "life.json"
        old = state.read()
        del old["work_enabled"], old["last_public"]
        path.write_text(json.dumps(old))
        self.assertFalse(state.read()["work_enabled"])
        self.assertEqual(state.read()["last_public"], 0)
        self.assertFalse(life.step())
        life.handle("/life next")
        self.assertFalse(life.step())
        self.public.assert_not_called()

    def test_public_check_is_rehearsed_once_and_the_file_is_revalidated(self):
        self.enable(notice(), ORDINARY)
        phases = []
        edit = state.edit

        @contextmanager
        def watch():
            with edit() as data:
                yield data
            if data["turn"]:
                phases.append((data["turn"]["phase"], data["history"][0]["work"]["status"]))

        with patch.object(state, "edit", watch):
            self.assertTrue(life.step())
        self.assertEqual(
            phases,
            [("rehearsing", "planned"), ("checking", "checking"), ("verifying", "checking"), ("writing", "verified")],
        )
        path = self.saved()
        report = path.read_text()
        self.assertLess(report.index("Before the check"), report.index("What I checked"))
        self.assertIn("still lists signup as closed", report)
        self.assertIn("cause is unresolved", report)
        self.assertIn("No account", report)
        self.assertIn("Synthetic count", report)
        self.assertNotIn(PROPOSAL, report)
        self.assertNotIn(self.rows[0]["key"], report)
        self.assertNotIn("digest", state.view(fresh=True)["entries"][0]["work"])
        shown = life.handle("/life work")
        self.assertIn(str(path), shown)
        self.assertNotIn(ORDINARY["fact"], shown)
        self.assertIn(ORDINARY["fact"], life.handle("/journal"))
        self.clock.return_value += 2 * 86400
        self.assertFalse(life.step())
        self.public.assert_called_once_with()
        self.launch.assert_not_called()
        path.write_text("PRIVATE REPLACEMENT")
        shown = life.handle("/life work")
        self.assertIn("incomplete", shown)
        self.assertNotIn(str(path), shown)
        self.assertNotIn("PRIVATE REPLACEMENT", shown)

    def test_missing_closure_never_establishes_access_or_an_outage(self):
        for step, key in (("signup", "signup"), ("subscription checkout", "checkout"), ("download", "download")):
            with self.subTest(step=step):
                self.public.return_value["status"][key] = "unknown"
                self.public.return_value.update(maintenance=True, error=True)
                observed, verdict, _, lines = work._access(notice(step))
                self.assertIn("did not confirm", observed)
                self.assertIn("maintenance and service error", observed)
                self.assertIn("Inconclusive", verdict)
                self.assertNotIn("Suggested homepage copy", "\n".join(lines))
                self.public.return_value["status"][key] = "closed"
                self.assertIn(step + " as closed", work._access(notice(step))[0])
                self.public.return_value["status"][key] = "unknown"
        self.public.return_value["error"] = 1
        with self.assertRaises(ValueError):
            work._access(notice())

    def test_public_failure_consumes_real_daily_budget_even_after_forget(self):
        self.enable(notice(), notice("download"))
        self.public.side_effect = RuntimeError("Private response data")
        self.assertFalse(life.step())
        self.assertEqual(state.read()["last_public"], self.clock.return_value)
        self.assertIn("incomplete", life.handle("/journal work"))
        self.assertNotIn("Private response data", life.handle("/journal"))
        self.assertFalse(self.directory.exists())
        life.handle("/life forget")
        self.assertTrue(life.paused())
        self.assertFalse(state.read()["work_enabled"])
        self.enable(notice("download"))
        self.clock.return_value += 86399
        self.assertFalse(life.step())
        self.public.assert_called_once_with()
        self.clock.return_value += 1
        self.assertTrue(life.due())
        self.public.side_effect = None
        self.assertTrue(life.step())
        self.assertEqual(self.public.call_count, 2)

    def test_pending_rehearsal_yields_to_stop_pause_off_and_missing_evidence(self):
        self.enable(ORDINARY, GOAL, notice())
        self.assertEqual(work.pending(state.read()), notice())
        life.STOP.touch()
        self.assertFalse(life.due())
        self.assertFalse(work.run(notice()))
        life.STOP.unlink()
        life.handle("/life pause")
        self.assertFalse(work.run(notice()))
        life.handle("/life resume")
        life.handle("/life work off")
        self.assertFalse(life.step())
        life.handle("/life work on")
        self.rows.pop()
        self.assertIsNone(work.pending(state.read()))
        self.assertFalse(work.run(notice()))
        self.public.assert_not_called()
        self.launch.assert_not_called()

    def test_control_or_source_change_during_verification_stops_publication(self):
        for action in ("/life work off", "/life pause", "changed", "stop"):
            with self.subTest(action=action):
                self.enable(GOAL)
                self.goals.return_value = ["## Private worksheet"]

                def interrupt():
                    if action == "changed":
                        self.rows[0] = dict(GOAL, outcome="Changed")
                    elif action == "stop":
                        life.STOP.touch()
                    else:
                        life.handle(action)
                    return []

                self.snapshot.side_effect = interrupt
                self.assertFalse(work.run(GOAL))
                self.assertFalse(self.directory.exists())
                self.assertIsNone(state.read()["turn"])
                self.assertNotIn("Saved privately", life.handle("/life work"))
                life.STOP.unlink(missing_ok=True)
        self.public.assert_not_called()

    def test_goal_rechecked_after_observation_and_only_a_worksheet_is_claimed(self):
        self.enable(GOAL)
        self.goals.return_value = ["## Original worksheet"]

        def revise():
            self.goals.return_value = ["## Replacement worksheet"]
            return []

        self.snapshot.side_effect = revise
        self.assertFalse(work.run(GOAL))
        self.assertFalse(self.directory.exists())
        self.snapshot.side_effect = None
        self.enable(GOAL)
        self.assertFalse(life.due())
        life.handle("/life next")
        self.assertTrue(life.step())
        path = self.saved()
        self.assertIn("Replacement worksheet", path.read_text())
        self.assertIn("outcome remains unverified", life.handle("/journal work"))
        life.handle("/life forget")
        self.assertTrue(path.is_file())
        self.assertFalse(state.read()["history"])
        self.assertNotIn(str(path), life.handle("/life work"))
        self.public.assert_not_called()

    def test_forecast_comparison_requires_the_exact_event_and_separate_sample(self):
        event = dict(
            id=7,
            kind="review",
            day="2026-01-01",
            key="venture_7",
            snapshot="e" * 64,
            scorecard="pending",
            prediction={"key": "venture_7"},
        )
        key = state.sources._key("review", 7, "review", event["day"], event["key"], event["snapshot"])
        row = dict(key=key, kind="review", day=event["day"], fact="I reviewed a venture test.", outcome="")
        self.notebook.return_value["events"] = [dict(event, snapshot="a" * 64)]
        with self.assertRaises(ValueError):
            work._local(row)
        self.evaluate.assert_not_called()
        self.notebook.return_value["events"] = [event]
        self.findings.return_value = [
            work.inquiry.Finding("venture_1", 99, "", "Unrelated evidence", "", "", ""),
            work.inquiry.Finding(
                "venture_7",
                42,
                "",
                "Matched evidence",
                "Alternative explanation",
                "Proposed experiment",
                "Reversal criterion",
            ),
        ]
        for result, verdict in (
            ("confirmed", "supports"),
            ("missed", "contradicted"),
            ("pending", "No qualifying"),
            ("inconclusive", "No conclusive"),
        ):
            self.evaluate.return_value = (result, "Separate sample limit.")
            self.assertIn(verdict, work._local(row)[1])
        self.enable(row)
        self.assertTrue(life.step())
        report = self.saved().read_text()
        for term in (
            "Matched evidence",
            "Alternative explanation",
            "Proposed experiment",
            "Reversal criterion",
            "Separate sample limit.",
        ):
            self.assertIn(term, report)
        self.assertNotIn("Unrelated evidence", report)
        self.assertEqual(self.evaluate.call_args.args, (work.judgment.business.ROOT, event["prediction"]))
        event["scorecard"] = "missed"
        self.findings.return_value = []
        self.assertIn("does not establish", work._local(row)[1])
        self.assertEqual(self.evaluate.call_count, 5)
        self.public.assert_not_called()

    def test_new_proposal_can_lead_to_work_in_the_same_slot(self):
        self.enable()
        self.rows.append(notice())
        self.launch.side_effect = None
        self.launch.return_value = nullcontext(object())
        with patch.object(
            life, "_generate", side_effect=[{"possibility": "Could a different route exist?"}, {"check": PROPOSAL}]
        ):
            self.assertTrue(life.step())
        self.saved()
        self.assertFalse(life.due())
        self.launch.assert_called_once()
        self.public.assert_called_once_with()

    def test_files_are_bounded_and_never_overwritten_or_followed(self):
        self.enable(notice())
        self.assertTrue(life.step())
        path = self.saved()
        data = path.read_bytes()
        item = state.read()["history"][0]["work"]
        with self.assertRaises(FileExistsError):
            work._save(item, "atom-access", data)
        for raw in (b"", b"x" * 32769):
            with self.assertRaises(ValueError):
                work._save(item, "atom-access", raw)
        self.assertEqual(list(self.directory.iterdir()), [path])
        self.assertEqual(path.read_bytes(), data)
        path.chmod(0o644)
        self.assertIsNone(state.work_file(item))
        path.chmod(0o600)
        moved = path.rename(path.with_name("moved"))
        path.symlink_to(moved)
        self.assertIsNone(state.work_file(item))
        self.assertIsNone(state.work_file(dict(item, artifact="../moved")))


if __name__ == "__main__":
    unittest.main()
