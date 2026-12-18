"""Test a single overnight run with disposable journals, inboxes and model replies."""

from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_bolt_chat as chat
import francis_practice_worker as w

state, lesson = w.state, w.lesson
FULL = "11" * 6
DAY = datetime(2026, 5, 8)


class Overnight(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.inbox = w.OrbMessages(home / "runtime")
        self.settings = w.Initiative(self.inbox.file.parent)
        self.settings.configure(chat_context=True)
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(state.sources, "CHAT", self.inbox.file))
        self.enterContext(patch.object(state, "watching", return_value=True))
        self.enterContext(patch.object(w.watcher, "STOP", home / "STOP"))
        self.enterContext(patch.object(w.watcher, "QUIET", 0))
        self.enterContext(
            patch.object(
                w.watcher,
                "read_live_status",
                side_effect=lambda _: dict(snapshot_error=False, activity_last_refresh_mono=time.monotonic() - 0.5),
            )
        )
        self.lanes = self.enterContext(patch.object(w.activity, "read", return_value=[]))
        self.mode = self.enterContext(patch.object(w.models, "read", return_value="auto"))
        self.memory = self.enterContext(patch.object(w.pm, "_available", return_value=100000))
        self.quiet = self.enterContext(patch.object(w, "_quiet", return_value=False))
        clock = self.enterContext(patch.object(w, "datetime", wraps=datetime))
        self.now = clock.now
        self.now.return_value = DAY
        with state.edit() as data:
            data.update(paused_at=0, work_enabled=True)
        lesson.enroll(DAY.date())

    def test_night_windows_are_local_dated_and_bounded(self):
        data = lesson.read()
        self.assertIsNone(w.due(data, datetime(2026, 5, 7, 21, 59)))
        self.assertEqual(w.due(data, datetime(2026, 5, 7, 22)), ("qwen", "base"))
        for step, (hour, minute) in zip(lesson.STEPS, [(0, 0), (0, 30), (2, 0), (4, 0), (5, 0)], strict=True):
            now = DAY.replace(hour=hour, minute=minute)
            for _ in range(2):
                engine, selected = w.due(data, now)
                self.assertEqual(step, selected)
                data["scores"][engine][step] = FULL
            self.assertIsNone(w.due(data, now))
        self.assertEqual(w.due(data, DAY.replace(hour=7)), "report")
        self.assertIsNone(w.due(data, DAY.replace(hour=9)))
        self.assertIsNone(w.due(data, DAY.replace(day=9)))
        self.assertIsNone(w.due(None, DAY))

    def test_fresh_test_uses_only_selected_method_and_synthetic_history(self):
        rows = dict(base=FULL, scope="0" * 12, source=FULL, check=FULL)
        model = Mock()

        def answer(messages, **options):
            case = next(c for c in w.CASES[6:] if c.question == messages[-1]["content"])
            self.assertTrue(messages[0]["content"].endswith(lesson.TACTICS["source"]))
            self.assertNotIn("tools", options)
            self.assertEqual([r["content"] for r in messages[1:-1]], [v for pair in case.history for v in pair])
            body = json.dumps(dict(updated=case.updated, retained=case.retained))
            return dict(choices=[dict(finish_reason="stop", message=dict(role="assistant", content=body))])

        model.generate.side_effect = answer
        with patch.object(chat.adapter, "prepare_turn", side_effect=AssertionError):
            self.assertEqual(w._test(model, "qwen", "transfer", rows, time.monotonic() + 60), FULL)
        self.assertEqual(model.generate.call_count, 6)
        model.generate.side_effect = None
        model.generate.return_value = dict(choices=[dict(finish_reason="length", message={})])
        with self.assertRaises(ValueError):
            w._test(model, "qwen", "source", rows, time.monotonic() + 60)

    def test_stop_pause_pressure_pin_and_live_reply_preempt_model(self):
        data = lesson.read()

        def ready(running=False):
            return w._current(data, ("qwen", "base"), running=running)

        self.assertTrue(ready())
        self.memory.return_value = 12000
        self.lanes.return_value = [dict(live=True, lane="model")]
        self.assertFalse(ready())
        self.assertTrue(ready(True))
        self.lanes.return_value.append(dict(live=True, lane="reply"))
        self.assertFalse(ready(True))
        self.lanes.return_value = []
        self.mode.return_value = "bolt"
        self.assertFalse(ready(True))
        self.mode.return_value = "auto"
        w.watcher.STOP.touch()
        self.assertFalse(ready(True))
        w.watcher.STOP.unlink()
        with state.edit() as journal:
            state.set_paused(journal, True)
        self.assertFalse(ready(True))

    def test_kill_child_and_discard_on_interruption(self):
        with patch.object(w.subprocess, "Popen") as launch, patch.object(w, "_current", return_value=False):
            child = launch.return_value.__enter__.return_value
            child.poll.return_value = None
            self.assertIsNone(w._supervise(lesson.read(), ("qwen", "base")))
            child.terminate.assert_called_once()
        with patch.object(w, "_supervise", return_value=None):
            self.assertFalse(w.tick())
        self.assertEqual(lesson.read()["scores"]["qwen"], {})

        def interrupted(*_):
            lesson.forget()
            return FULL

        with patch.object(w, "_supervise", side_effect=interrupted):
            self.assertFalse(w.tick())
        self.assertIsNone(lesson.read())

    def test_morning_waits_for_user_and_posts_once_even_after_interrupted_save(self):
        with patch.object(w, "_supervise", return_value=FULL):
            self.assertTrue(w.tick())
        self.assertEqual(lesson.read()["scores"]["qwen"], {"base": FULL})
        self.now.return_value = DAY.replace(hour=7)
        self.quiet.return_value = True
        self.assertFalse(w.tick())
        self.quiet.return_value = False
        self.settings.configure(muted=True)
        self.assertFalse(w.tick())
        self.settings.configure(muted=False)
        pending = self.inbox.ask("Ready?", 60)
        self.assertFalse(w.tick())
        self.inbox.close_question(pending)
        with patch.object(lesson, "_save", side_effect=OSError), self.assertRaises(OSError):
            w.tick()
        self.assertTrue(w.tick())
        self.assertFalse(w.tick())
        with self.inbox._transaction(False) as db:
            rows = db.execute("SELECT body FROM message WHERE status='ready'").fetchall()
        self.assertEqual([r[0] for r in rows], [lesson.summary()])
        self.assertIn("haven’t finished", rows[0][0])
        self.assertNotIn("Synthetic exercise", rows[0][0])


if __name__ == "__main__":
    unittest.main()
