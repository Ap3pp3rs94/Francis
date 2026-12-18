"""Exercise multiple local calendar days in disposable journal and Reply stores."""

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_nightly as n
import francis_practice_worker as w

DAY = date(2026, 5, 7)
NEXT = DAY + timedelta(days=1)
PART = "10" * 6
FULL = "11" * 6
WIN = dict(base=PART, scope=FULL, source=PART, check=PART, transfer=FULL)
QUESTION = "Calculate the total for the secret sample."
HISTORY = [(QUESTION, "Ten.")]
BODY = "Your total is wrong."
ANSWER = "The corrected total is twelve."


class Nightly(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chat = w.OrbMessages(root / "runtime")
        self.settings = w.Initiative(self.chat.file.parent)
        self.settings.configure(chat_context=True)
        self.enterContext(patch.object(n.state, "ROOT", root / "journal"))
        self.enterContext(patch.object(n.state.sources, "CHAT", self.chat.file))
        self.enterContext(patch.object(n.routes, "CHAT", self.chat.file))
        self.enterContext(patch.object(n.routes.models, "STATE_DIR", root / "models"))
        self.enterContext(patch.object(w.activity, "ROOT", root / "activity"))
        self.improvement = Mock()
        self.improvement.review.return_value = False
        self.improvement.snapshot.return_value = None
        self.enterContext(patch.dict(sys.modules, francis_improvement=self.improvement))
        for m in (n, w.watcher, chat):
            self.enterContext(patch.object(m, "STOP", root / "STOP"))
        self.enterContext(patch.object(n.state, "watching", return_value=True))
        self.enterContext(patch.object(w.watcher, "QUIET", 0))
        self.enterContext(patch.object(w.watcher, "_available", return_value=True))
        self.enterContext(patch.object(w.pm, "_available", return_value=100000))
        self.mode = self.enterContext(patch.object(w.models, "read", return_value="auto"))
        self.quiet = self.enterContext(patch.object(w, "_quiet", return_value=False))
        self.enterContext(patch.object(chat.adapter, "PROFILE_HOME", root))
        self.enterContext(patch.object(chat.map_notice, "grounding", return_value=""))
        self.forecasts = self.enterContext(
            patch.object(chat.judgment, "_load", return_value=dict(paused=False, events=[]))
        )
        self.today = self.enterContext(patch.object(n, "date", wraps=date)).today
        self.today.return_value = DAY
        self.clock = self.enterContext(patch.object(w, "datetime", wraps=datetime)).now
        self.at(DAY, 7)
        with n.state.edit() as journal:
            journal.update(paused_at=0, work_enabled=True)
        n.configure(True)

    def at(self, day, hour):
        self.clock.return_value = datetime.combine(day, datetime.min.time()).replace(hour=hour)
        self.today.return_value = day

    def observe(self, body=BODY, reply=ANSWER, history=HISTORY, *, settle=True):
        item = self.chat.post_human(body)
        n.observe(body, history, reply, item["input_id"])
        self.chat.settle(item["id"], reply=reply if settle else None)
        return item

    def tick(self):
        return w.tick(recurring=True)

    def test_continuous_compares_both_models_and_shares_only_verified_gains_once(self):
        self.observe()
        self.assertEqual(w.main(["--continuous"]), 0)
        first = n.begin_continuous(DAY)
        self.assertEqual((first["topic"], first["reason"], first["count"]), ("numbers", "feedback", 1))
        self.assertEqual(n.begin_continuous(DAY), first)
        before = n.read()["events"]
        self.quiet.return_value = True

        def completed(run, task):
            engine, step = task
            return WIN[step] if engine == "qwen" and run["cycle"] == 1 else FULL

        with patch.object(w, "_supervise", side_effect=completed) as supervisor:
            for step in range(10):
                self.assertTrue(w.tick(ongoing=True))
                status = n.progress()["continuous"]
                self.assertEqual(sum(status["rounds"]), step + 1)
                self.assertEqual(len(status["scores"]), sum(r == 5 for r in status["rounds"]))
                self.assertEqual(supervisor.call_count, step + 1)
            self.assertTrue(n.guidance("qwen", QUESTION, []))
            self.assertFalse(n.guidance("bolt", QUESTION, []))
            result = n.continuous_result(n.continuous())
            self.assertIn("12/12", result)
            self.assertIn("6/12", result)
            w._share_gain()
            self.assertFalse(self.messages())
            self.assertTrue(w.tick(ongoing=True))
            self.assertEqual(n.continuous()["cycle"], 2)
            self.assertNotEqual(n.continuous()["topic"], first["topic"])
            self.assertIn(result, n.continuous_summary())
            self.quiet.return_value = False
            w._share_gain()
            self.assertEqual(self.messages(), [result])
            for _ in range(9):
                self.assertTrue(w.tick(ongoing=True))
            w._share_gain()
            self.assertEqual(self.messages(), [result])
        self.assertEqual(n.read()["events"], before)
        self.assertEqual(n.begin(NEXT)["topic"], "numbers")

    def test_continuous_rotates_around_dated_lessons_and_a_retained_request(self):
        self.at(NEXT, 8)
        n.set_continuous(True)
        night = n.begin(NEXT)
        day = n.start_daytime(NEXT)
        self.observe()
        item = self.chat.post_human("Choose my next lesson")
        chosen = n.select_next(item["text"], item["input_id"])
        self.chat.settle(item["id"], reply="Recorded")
        self.assertEqual(chosen, "numbers")
        reserved = {chosen, night["topic"], day["topic"]}
        before = n.read()
        topics = set()
        for cycle in (1, 2, 3):
            run = n.begin_continuous(NEXT)
            self.assertEqual((run["cycle"], run["reason"]), (cycle, "rotation"))
            self.assertNotIn(run["topic"], reserved | topics)
            topics.add(run["topic"])
            run["scores"] = {engine: dict.fromkeys(w.lesson.STEPS, FULL) for engine in w.lesson.ENGINES}
            n.save_run(run)
        for key in ("choice", "daytime", "history", "events"):
            self.assertEqual(n.read()[key], before[key])
        self.assertEqual(n.begin(NEXT + timedelta(days=1))["topic"], chosen)

    def test_continuous_yields_to_chat_manual_mode_pause_mute_and_memory_pressure(self):
        n.set_continuous(True)
        with patch.object(w, "_supervise", return_value=FULL) as supervisor:
            self.mode.return_value = "qwen"
            self.assertFalse(w.tick(ongoing=True))
            self.mode.return_value = "auto"
            self.settings.configure(muted=True)
            self.assertFalse(w.tick(ongoing=True))
            self.settings.configure(muted=False)
            with n.state.edit() as journal:
                n.state.set_paused(journal, True)
            self.assertFalse(w.tick(ongoing=True))
            with n.state.edit() as journal:
                n.state.set_paused(journal, False)
            item = self.chat.post_human("One question")
            self.assertFalse(w.tick(ongoing=True))
            self.chat.settle(item["id"], reply="Ready")
            self.assertIsNone(n.continuous())
            with patch.object(w.pm, "_available", return_value=0):
                self.assertFalse(w.tick(ongoing=True))
            supervisor.assert_not_called()
            run = n.begin_continuous(DAY)

            def interrupted(*_):
                self.chat.post_human("Wait")
                return FULL

            supervisor.side_effect = interrupted
            self.assertFalse(w.tick(ongoing=True))
            self.assertEqual(n.continuous(), run)
            self.chat.mark_interrupted()
            supervisor.side_effect = None
            self.assertTrue(w.tick(ongoing=True))
            self.assertEqual(sum(n.progress()["continuous"]["rounds"]), 1)

    def test_continuous_successful_recheck_replaces_old_miss(self):
        n.set_continuous(True)
        original = n.begin_continuous(DAY)
        checks = []
        for index in range(len(n._TOPICS) * 2 + 1):
            run = n.begin_continuous(DAY)
            if run["topic"] == original["topic"]:
                checks.append(run["reason"])
            bits = PART if index == 0 else FULL
            run["scores"] = {engine: dict.fromkeys(w.lesson.STEPS, bits) for engine in w.lesson.ENGINES}
            n.save_run(run)
        self.assertEqual(checks, ["rotation", "recheck", "rotation"])
        with self.assertRaises(ValueError):
            n.save_run(original)
        self.assertTrue(n.complete(n.continuous()))

    def test_continuous_lower_memory_model_can_advance_without_its_peer(self):
        n.set_continuous(True)
        available = min(w.pm.MIN_MIB[key] for key in w.lesson.ENGINES) + 16384
        with patch.object(w.pm, "_available", return_value=available), patch.object(w, "_supervise", return_value=FULL):
            for _ in w.lesson.STEPS:
                self.assertTrue(w.tick(ongoing=True))
            self.assertFalse(w.tick(ongoing=True))
            self.assertEqual(sorted(n.progress()["continuous"]["rounds"]), [0, 5])
            self.assertFalse(n.complete(n.continuous()))
        with patch.object(w, "_supervise", return_value=FULL):
            self.assertTrue(w.tick(ongoing=True))
            self.assertEqual(sorted(n.progress()["continuous"]["rounds"]), [1, 5])

    def test_continuous_requires_opt_in_and_respects_learning_controls(self):
        with patch.object(w, "_supervise", return_value=FULL) as supervisor:
            self.assertFalse(w.tick(ongoing=True))
            chat.life.handle("/life learning always")
            self.assertTrue(w.tick(ongoing=True))
            session = n.continuous()
            chat.life.handle("/life learning nights")
            self.assertTrue(n.read()["enabled"])
            self.assertFalse(w.tick(ongoing=True))
            self.assertFalse(n.continuous_summary())
            self.assertIsNone(n.progress()["continuous"])
            chat.life.handle("/life learning always")
            self.assertEqual(n.begin_continuous(DAY), session)
            chat.life.handle("/life learning off")
            self.assertFalse(w.tick(ongoing=True))
            self.assertFalse(n.set_continuous(True))
            chat.life.handle("/life learning forget")
            self.assertIsNone(n.read())
            self.assertFalse(w.tick(ongoing=True))
            supervisor.assert_called_once()

    def test_scheduled_prioritizes_overnight_and_daytime_before_an_idle_batch(self):
        self.at(NEXT, 8)
        n.set_continuous(True)
        n.start_daytime(NEXT)
        with patch.object(w, "_supervise", return_value=FULL) as supervisor:
            w.scheduled()
            self.improvement.review.assert_called_once_with(w._deliver)
            self.assertTrue(n.current()["posted"])
            self.assertIn("Overnight practice", self.messages()[0])
            supervisor.assert_not_called()
            for step in range(10):
                w.scheduled()
                self.assertEqual(supervisor.call_count, step + 1)
                self.assertEqual(supervisor.call_args.args[0]["reason"], "daytime")
            w.scheduled()
            self.assertTrue(n.daytime()["posted"])
            self.assertIn("Daytime practice", self.messages()[1])
            self.assertIsNone(n.continuous())
            self.improvement.review.return_value = True
            w.scheduled()
            self.assertEqual(supervisor.call_count, 10)
            self.assertIsNone(n.continuous())
            self.improvement.review.return_value = False
            w.scheduled()
            self.assertEqual(supervisor.call_count, 11)
            self.assertEqual(sum(n.progress()["continuous"]["rounds"]), 1)

    def test_quiet_reports_wait_without_blocking_other_silent_work(self):
        self.at(NEXT, 8)
        n.set_continuous(True)
        n.start_daytime(NEXT)
        self.quiet.return_value = True
        with patch.object(w, "_supervise", return_value=FULL) as supervisor:
            w.scheduled()
            self.assertFalse(n.current()["posted"])
            self.assertEqual(supervisor.call_args.args[0]["reason"], "daytime")
            self.at(NEXT, 18)
            w.scheduled()
            self.assertFalse(n.daytime()["posted"])
            self.assertFalse(self.messages())
            self.assertEqual(n.continuous()["cycle"], 1)
            self.assertNotIn(n.continuous()["topic"], (n.current()["topic"], n.daytime()["topic"]))
            self.quiet.return_value = False
            w.scheduled()
            w.scheduled()
            self.assertEqual(supervisor.call_count, 2)
            self.assertTrue(n.current()["posted"] and n.daytime()["posted"])
            self.assertEqual(len(self.messages()), 2)

    def test_fast_reply_during_review_or_inference_preserves_the_pending_round(self):
        n.set_continuous(True)

        def exchange(*_):
            item = self.chat.post_human("Are you there?")
            self.chat.settle(item["id"], reply="Yes.")
            return False

        self.improvement.review.side_effect = exchange
        with patch.object(w, "_supervise") as supervisor:
            w.scheduled()
            supervisor.assert_not_called()
            self.assertIsNone(n.continuous())
            pending = n.begin_continuous(DAY)
            supervisor.side_effect = lambda *_: exchange() or FULL
            self.assertFalse(w.tick(ongoing=True))
            supervisor.side_effect = None
            supervisor.return_value = w._DEFERRED
            self.assertFalse(w.tick(ongoing=True))
            self.improvement.round_time.assert_not_called()
            self.assertEqual(n.continuous(), pending)
            supervisor.return_value = FULL
            self.assertTrue(w.tick(ongoing=True))
            self.improvement.round_time.assert_called_once()
            self.assertEqual(n.continuous()["cycle"], pending["cycle"])
            self.assertEqual(sum(n.progress()["continuous"]["rounds"]), 1)

    def test_one_day_request_compares_real_batches_and_preserves_night_choice(self):
        self.at(DAY, 8)
        request = self.chat.post_human("Choose a different skill to practice tonight")
        chosen = n.select_next(request["text"], request["input_id"])
        self.chat.settle(request["id"], reply="Recorded")
        self.assertTrue(chosen)
        before = n.read()

        def completed(run, task):
            self.assertEqual(run["reason"], "daytime")
            engine, step = task
            return WIN[step] if engine == "qwen" else FULL

        self.assertEqual(w.main(["--daytime", DAY.isoformat()]), 0)
        with patch.object(w, "_supervise", side_effect=completed) as supervisor:
            for step in range(10):
                self.assertEqual(w.main(["--nightly"]), 0)
                self.assertEqual(supervisor.call_count, step + 1)
                self.assertEqual(sum(n.progress()["daytime"]["rounds"]), step + 1)
                self.assertEqual(n.progress()["topic"], chosen)
                self.assertFalse(self.messages())
                n.start_daytime(DAY)
        self.assertEqual(n.read()["history"], before["history"])
        self.assertEqual(n.read()["choice"], before["choice"])
        self.assertEqual(n.read()["first"], before["first"])
        self.assertIn("capability", n.read()["methods"]["qwen"])
        self.assertNotIn("capability", n.read()["methods"]["bolt"])
        self.assertTrue(n.guidance("qwen", "What permissions do you have?", []))
        self.assertFalse(n.guidance("qwen", "Tell me a story", []))
        self.quiet.return_value = True
        self.assertFalse(w.tick(daytime=True))
        self.quiet.return_value = False
        self.assertTrue(w.tick(daytime=True))
        self.assertFalse(w.tick(daytime=True))
        (report,) = self.messages()
        self.assertIn("10 of 10", report)
        self.assertIn("Daytime practice", report)
        self.at(NEXT, 0)
        self.assertEqual(n.begin(NEXT)["topic"], chosen)
        self.assertFalse(w.tick(daytime=True))

    def test_daytime_pause_chat_interruption_and_cutoff(self):
        self.at(DAY, 8)
        session = n.start_daytime(DAY)
        self.assertEqual(w.due(session, datetime.combine(DAY, datetime.min.time())), None)
        self.assertFalse(w.due(session, datetime.combine(NEXT, datetime.min.time()).replace(hour=9)))
        with patch.object(w, "_supervise", return_value=FULL) as supervisor:
            self.mode.return_value = "qwen"
            self.assertFalse(w.tick(daytime=True))
            self.mode.return_value = "auto"
            self.settings.configure(muted=True)
            self.assertFalse(w.tick(daytime=True))
            self.settings.configure(muted=False)
            item = self.chat.post_human("One question")
            self.assertFalse(w.tick(daytime=True))
            self.chat.settle(item["id"], reply="Ready")
            supervisor.assert_not_called()

            def interrupted(*_):
                self.chat.post_human("Stop this batch")
                return FULL

            supervisor.side_effect = interrupted
            self.assertFalse(w.tick(daytime=True))
            self.assertEqual(n.daytime(), session)
        self.chat.mark_interrupted()
        self.at(DAY, 17)
        self.assertEqual(w.main(["--daytime", DAY.isoformat()]), 2)
        self.assertTrue(w.tick(daytime=True))
        self.assertIn("0 of 10", self.messages()[0])
        self.assertFalse(any(n.read()["methods"].values()))
        self.at(NEXT, 8)
        self.assertFalse(w.tick(daytime=True))

    def test_daytime_run_only_for_requested_day_and_verifiable_state(self):
        self.at(DAY, 8)
        self.assertEqual(w.main(["--daytime", NEXT.isoformat()]), 2)
        self.assertIsNone(n.daytime())
        n.start_daytime(DAY)
        for value in ("topic", "reason", "count"):
            bad = n.read()
            bad["daytime"][value] = {"topic": "reference", "reason": "requested", "count": 1}[value]
            with self.assertRaises(ValueError):
                n._save(bad)
        self.assertRaises(ValueError, n.start_daytime, NEXT)
        n.configure(False)
        self.assertIsNone(n.daytime())
        n.configure(True)
        self.assertIsNone(n.daytime())
        n.start_daytime(DAY)
        n.forget()
        self.assertIsNone(n.daytime())

    def messages(self):
        with self.chat._transaction(False) as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT body FROM message WHERE author='Francis' AND reply_to IS NULL AND status='ready'"
                )
            ]

    def test_real_pairs_verified_and_day_boundary_selects_once(self):
        self.assertFalse(self.tick())
        self.assertFalse(self.messages())
        item = self.observe()
        self.observe("Can you verify this?", "I cannot verify the release.")
        self.observe("Try again.", history=HISTORY)
        raw = (n.state.ROOT / n._NAME).read_text()
        for private in (QUESTION, BODY, ANSWER, item["input_id"]):
            self.assertNotIn(private, raw)
        self.assertEqual(len(n.read()["events"]), 3)
        self.at(NEXT, 0)
        self.observe("You forgot the word limit.")
        run = n.begin(NEXT)
        self.assertEqual((run["topic"], run["reason"], run["count"]), ("numbers", "feedback", 2))
        self.assertEqual(len(n.read()["events"]), 1)
        self.assertEqual(n.begin(NEXT), run)
        self.assertEqual(n.begin(NEXT + timedelta(days=1))["topic"], "constraints")

    def test_missing_changed_or_deleted_chat_and_clock_gap_do_not_create_evidence(self):
        self.observe(settle=False)
        item = self.observe()
        with self.chat._transaction() as db:
            db.execute("DELETE FROM message WHERE reply_to=? OR id=?", (item["id"], item["id"]))
        self.assertEqual(n.begin(NEXT)["reason"], "rotation")
        self.at(NEXT, 10)
        self.observe()
        late = NEXT + timedelta(days=4)
        self.at(late, 13)
        self.assertTrue(self.tick())
        self.assertEqual(n.current()["reason"], "rotation")
        self.assertEqual(len(self.messages()), 1)
        self.assertIn("no change", self.messages()[0])

    def test_resolution_day_and_unavailable_evidence(self):
        self.forecasts.return_value["events"] = [
            dict(id=1, scorecard="missed", day="2026-05-06", change=""),
            dict(id=2, scorecard="", day=DAY.isoformat(), change="Prediction #1 was missed. Later sample."),
        ]
        self.assertEqual(n._misses("2026-05-06"), 0)
        self.assertEqual(n.begin(NEXT)["reason"], "forecast")
        self.at(NEXT, 13)
        self.observe()
        self.forecasts.side_effect = ValueError
        run = n.begin(NEXT + timedelta(days=1))
        self.assertEqual(run["topic"], "numbers")
        self.assertIn("unavailable", n.report(run))

    def test_success_and_regression_survive_later_rollovers(self):
        self.observe()
        self.quiet.return_value = True

        def completed(run, task):
            engine, step = task
            if engine == "bolt" and step == "transfer":
                return "01" + FULL[2:]
            return WIN[step]

        with patch.object(w, "_supervise", side_effect=completed):
            for hour in (0, 1, 2, 4, 5):
                self.at(NEXT, hour)
                self.assertTrue(self.tick())
                self.assertTrue(self.tick())
                self.assertFalse(self.tick())
        self.assertEqual(self.messages(), [])
        self.at(NEXT, 7)
        self.assertFalse(self.tick())
        self.quiet.return_value = False
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        (report,) = self.messages()
        self.assertIn("separate totals", report)
        self.assertIn("lost a previously correct detail", report)
        self.assertIn(report, chat.life.handle("What did you learn overnight?"))
        hint = n.drills.TACTICS["numbers"]["scope"]
        self.assertEqual(n.guidance("qwen", QUESTION, []), "\n" + hint)
        self.assertFalse(n.guidance("bolt", QUESTION, []))
        self.assertFalse(n.guidance("qwen", "Give me a short story.", []))

        def prompt(auto):
            return chat._prompt(chat.companion.BUBBLE + QUESTION, None, {}, [], w.models.Choice("qwen", auto))[0][
                "content"
            ]

        self.assertIn(hint, prompt(True))
        self.assertNotIn(hint, prompt(False))
        tomorrow = n.begin(NEXT + timedelta(days=1))
        self.assertEqual(tomorrow["reason"], "recheck")
        self.assertEqual(tomorrow["prior"]["qwen"], "scope")
        tomorrow["scores"]["qwen"] = dict(WIN, check=FULL, transfer=PART)
        n.save_run(tomorrow)
        for i in range(2, 36):
            n.begin(NEXT + timedelta(days=i))
        self.assertEqual(len(n.read()["history"]), 31)
        self.assertEqual(n.guidance("qwen", QUESTION, []), "\n" + hint)

    def test_never_measure_a_method_against_itself(self):
        self.observe()
        run = n.begin(NEXT)
        run["prior"]["qwen"] = "scope"
        model = Mock()
        for step, expected in (("check", "scope"), ("transfer", "source")):

            def respond(messages, **options):
                system = messages[0]["content"]
                self.assertTrue(system.endswith(n.drills.TACTICS["numbers"][expected]))
                self.assertNotIn("secret sample", str(messages))
                row = dict(role="assistant", content=json.dumps(dict(updated="?", retained="?")))
                return dict(choices=[dict(finish_reason="stop", message=row)])

            model.generate.side_effect = respond
            self.assertEqual(w._test(model, "qwen", step, WIN, time.monotonic() + 20, run), "0" * 12)

    def test_retry_on_busy_muted_or_interrupted_post_and_new_day(self):
        self.mode.return_value = "bolt"
        self.at(NEXT, 1)
        self.assertFalse(self.tick())
        self.at(NEXT, 7)
        token = self.chat.ask("Ready?", 60)
        self.assertFalse(self.tick())
        self.chat.close_question(token)
        self.settings.configure(muted=True)
        self.assertFalse(self.tick())
        self.settings.configure(muted=False)
        self.at(NEXT, 10)
        n.begin(NEXT)
        with patch.object(n, "save_run", side_effect=OSError), self.assertRaises(OSError):
            self.tick()
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertEqual(len(self.messages()), 1)
        self.at(NEXT + timedelta(days=1), 7)
        self.assertTrue(self.tick())
        self.assertEqual(len(set(self.messages())), 2)

    def test_disable_context_pause_and_forget(self):
        self.settings.configure(chat_context=False)
        self.observe()
        self.assertEqual(n.read()["events"], [])
        self.settings.configure(chat_context=True)
        n.STOP.touch()
        self.observe()
        n.STOP.unlink()
        self.assertEqual(n.read()["events"], [])
        self.observe()
        self.assertEqual(len(n.read()["events"]), 1)
        chat.life.handle("/life learning off")
        self.assertFalse(n.read()["enabled"])
        self.assertFalse(n.read()["events"])
        self.at(NEXT, 7)
        self.assertFalse(self.tick())
        chat.life.handle("/life learning on")
        self.assertFalse(self.tick())
        self.assertTrue(n.read()["enabled"])
        chat.life.handle("/life learning forget")
        self.assertIsNone(n.read())
        self.at(NEXT + timedelta(days=1), 7)
        self.assertFalse(self.tick())
        self.assertEqual(self.messages(), [])


if __name__ == "__main__":
    unittest.main()
