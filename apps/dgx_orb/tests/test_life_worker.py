"""Offline tests of the simulation clock and child lifecycle. No model, desktop or user state."""

import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_life_worker as worker  # noqa: E402


class Driver(unittest.TestCase):
    def setUp(self):
        self.life = Mock()
        self.life.due.return_value = True
        self.life.paused.return_value = False
        self.watch = worker.Watch(self.life)
        self.stop = self.enterContext(patch.object(worker, "STOP"))
        self.stop.lstat.side_effect = FileNotFoundError
        self.stop.parents = (None, Path("/synthetic"))
        self.overlay = self.enterContext(patch.object(worker, "read_live_status"))
        self.rows = self.enterContext(patch.object(worker.activity, "read", return_value=[]))
        self.launch = self.enterContext(patch.object(worker.subprocess, "Popen"))
        self.child = self.launch.return_value
        self.child.poll.return_value = None

    def tick(self, now, **status):
        self.overlay.return_value = {"snapshot_error": False, "activity_last_refresh_mono": now, **status}
        return self.watch.poll(now)

    def start(self):
        self.tick(0)
        self.tick(8)
        self.launch.assert_called_once()

    def test_full_quiet_gap_after_activity_and_one_isolated_low_priority_child(self):
        self.tick(0)
        self.rows.return_value = [{"live": True}]
        self.tick(7)
        self.rows.return_value = [{"live": False}]
        self.watch.chat_state("focused")
        self.tick(10)
        self.tick(17.9)
        self.launch.assert_not_called()
        self.tick(18)
        self.life.due.return_value = False  # Running work is no longer due.
        self.assertLessEqual(self.tick(19), 0.1)
        self.child.terminate.assert_not_called()
        self.launch.assert_called_once()
        args = self.launch.call_args.args[0]
        self.assertEqual(args[:5], ["/usr/bin/python3", "-IB", "-c", worker._LAUNCH, str(os.getpid())])
        self.assertEqual(args[5:], ["/usr/bin/python3", "-IB", str(worker._HERE), "--step"])
        opts = self.launch.call_args.kwargs
        self.assertEqual((opts["cwd"], opts["umask"]), ("/", 0o077))
        self.assertEqual(set(opts["env"]), {"HOME", "LANG", "PATH"})
        for stream in ("stdin", "stdout", "stderr"):
            self.assertEqual(opts[stream], subprocess.DEVNULL)
        self.life.step.assert_not_called()

    def test_no_start_on_missing_stale_or_failed_snapshot_or_stop(self):
        self.overlay.return_value = None
        self.watch.poll(0)
        self.watch.poll(10)
        self.tick(20, activity_last_refresh_mono=13)
        self.tick(30, activity_last_refresh_mono=31)
        self.tick(40, snapshot_error=True)
        self.tick(50, renderer_reload_error="failed")
        self.stop.lstat.side_effect = None
        self.tick(60)
        self.tick(70)
        self.launch.assert_not_called()
        self.rows.assert_not_called()

    def test_sending_immediately_preempts_and_restarts_the_quiet_gap(self):
        self.start()
        self.watch.chat_state("sending")
        self.child.terminate.assert_called_once()
        self.child.wait.assert_called_once_with(timeout=1)
        self.tick(15)
        self.watch.chat_state("quiet")
        self.tick(17)
        self.tick(24)
        self.launch.assert_called_once()
        self.tick(25)
        self.assertEqual(self.launch.call_count, 2)

    def test_local_pause_stop_stale_map_and_any_live_lane_cancel(self):
        for condition in ("pause", "stop", "missing", "warmup", "reply", "review", "business"):
            with self.subTest(condition=condition):
                self.watch = worker.Watch(self.life)
                self.stop.lstat.side_effect = FileNotFoundError
                self.life.paused.return_value = False
                self.rows.return_value = []
                self.launch.reset_mock()
                self.start()
                if condition == "pause":
                    self.life.paused.return_value = True
                elif condition == "stop":
                    self.stop.lstat.side_effect = None
                elif condition == "missing":
                    self.overlay.return_value = None
                else:
                    self.rows.return_value = [{"lane": condition, "live": True}]
                self.watch.poll(9)
                self.assertIsNone(self.watch.child)
                self.child.terminate.assert_called_once()
                self.child.kill.assert_not_called()

    def test_stuck_step_is_reaped_and_never_catches_up(self):
        self.start()
        self.child.wait.side_effect = [subprocess.TimeoutExpired("step", 1), -9]
        self.tick(128)
        self.child.kill.assert_called_once()
        self.assertIsNone(self.watch.child)
        self.tick(140)
        self.tick(150)
        self.launch.assert_called_once()

    def test_durable_due_time_suppresses_idle_reads_and_missed_slots_never_queue(self):
        self.start()
        self.child.poll.return_value = 0
        self.tick(10)
        self.rows.reset_mock()
        self.overlay.reset_mock()
        self.life.due.return_value = False
        self.tick(490)
        self.overlay.assert_not_called()
        self.rows.assert_not_called()
        self.life.due.return_value = True
        self.tick(10_000)
        self.launch.assert_called_once()
        self.tick(10_008)
        self.assertEqual(self.launch.call_count, 2)

    def test_exclusive_watch_lock_lasts_until_child_cleanup_on_service_stop(self):
        glib = Mock()
        loop = glib.MainLoop.return_value
        self.life.watch_lock.return_value = 71
        self.start()
        with (
            patch.dict(
                sys.modules, {"gi.repository": SimpleNamespace(GLib=glib, Gio=Mock()), "francis_chat_state": Mock()}
            ),
            patch.object(worker, "Watch", return_value=self.watch),
            patch.object(worker.time, "monotonic", return_value=9),
            patch.object(worker.os, "close") as close,
        ):
            loop.run.side_effect = lambda: close.assert_not_called()
            close.side_effect = lambda fd: self.assertIsNone(self.watch.child)
            self.assertEqual(worker._watch(self.life), 0)
            self.life.watch_lock.assert_called_once()
            glib.unix_signal_add.assert_has_calls(
                [call(glib.PRIORITY_HIGH, sig, loop.quit) for sig in (signal.SIGINT, signal.SIGTERM)]
            )
            self.child.terminate.assert_called_once()
            close.assert_called_once_with(71)

    def test_competing_or_untrusted_watch_lock_never_enters_loop(self):
        with patch.object(worker, "_run") as run:
            for error in (BlockingIOError, ValueError):
                self.life.watch_lock.side_effect = error
                self.assertNotEqual(worker._watch(self.life), 0)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
