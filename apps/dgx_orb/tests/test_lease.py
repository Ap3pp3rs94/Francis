"""Offline control-channel and error handling tests using connected local socket pairs."""

from contextlib import ExitStack
from pathlib import Path
import os
import socket
import sys
import time
import unittest
from unittest.mock import Mock, patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_warm as w


class TestLease(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        self.c, self.s = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.stack.enter_context(self.c)
        self.stack.enter_context(self.s)
        self.s.settimeout(0.3)
        self.stack.enter_context(patch.object(w, "_channel", return_value=self.c))
        self.ready = self.stack.enter_context(patch.object(w.pm.PrivateModel, "_ready"))
        self.stack.enter_context(patch.object(w.pm, "_available", return_value=96000))
        self.stack.enter_context(patch.object(w, "_alive", return_value=True))
        self.stack.enter_context(patch.object(w.pm, "_spawn", side_effect=AssertionError()))
        self.deadline = time.monotonic() + 3
        self.pool = Mock()
        self.pool.acquire.return_value = "bolt"
        self.worker = Mock(directory="francis-01234567")
        self.worker.proc.pid = os.getpid()
        self.worker.proc.poll.return_value = None
        self.pool.workers = {"bolt": self.worker}

    def test_window_replacement_waits_for_release_before_inference(self):
        address = Mock()
        address.exists.return_value = False
        with (
            patch.object(w.pm, "_reserve", side_effect=[w.pm.PrivateUnavailable(), None]) as lock,
            patch.object(w.time, "sleep"),
        ):
            self.assertEqual(w._claim(self.stack, address, 0), "ready")
            self.assertEqual(lock.call_count, 2)
        self.ready.assert_not_called()

    def test_simultaneous_open_joins_winning_supervisor_before_submit(self):
        address = Mock()
        address.exists.return_value = True
        with patch.object(w.pm, "_reserve", side_effect=w.pm.PrivateUnavailable()) as lock:
            self.assertEqual(w._claim(self.stack, address, 0), "join")
            lock.assert_called_once()
        self.ready.assert_not_called()

    def test_window_exited_no_model_launch(self):
        with patch.object(w, "_alive", return_value=False), patch.object(w.pm, "_reserve") as lock:
            self.assertEqual(w._claim(self.stack, Mock(), 0), "busy")
            lock.assert_not_called()

    def test_cancelled_preparation_never_reserves_the_model_lock(self):
        self.c.close()
        with patch.object(w.pm, "_reserve") as lock:
            self.assertEqual(w._claim(self.stack, Mock(), 0, self.s), "cancelled")
            lock.assert_not_called()

    def test_success_sends_only_keys(self):
        self.s.sendall(b"bolt 444 francis-12345678")
        with w.lease("bolt", True, self.deadline, "qwen") as turn:
            self.assertEqual(turn.key, "bolt")
            self.assertTrue(turn.engine.reuse_prefix)
            self.assertEqual(self.s.recv(50), b"auto bolt")
            self.assertEqual(turn.engine._proc.pid, 444)
            self.assertIsNone(turn.engine._proc.poll())
            turn.verified = True
        self.assertEqual(self.s.recv(50), b"done qwen")
        self.assertIsNone(turn.engine._stack)
        self.assertEqual(self.s.recv(50), b"")

    def test_no_success_no_prediction(self):
        self.s.sendall(b"bolt 444 francis-12345678")
        with w.lease("bolt", True, self.deadline, "qwen"):
            self.assertEqual(self.s.recv(50), b"auto bolt")
        self.assertEqual(self.s.recv(50), b"")

    def test_override_never_substituted(self):
        self.s.sendall(b"bolt 444 francis-12345678")
        with self.assertRaises(w.pm.PrivateUnavailable), w.lease("qwen", False, self.deadline, None):
            self.fail("Wrong engine")
        self.ready.assert_not_called()

    def test_bad_worker_directory_refused(self):
        self.s.sendall(b"qwen 444 ../elsewhere")
        with self.assertRaises(w.pm.PrivateUnavailable), w.lease("qwen", True, self.deadline, None):
            self.fail("Wrong directory")
        self.ready.assert_not_called()

    def test_server_predicts_only_after_success(self):
        self.c.sendall(b"auto bolt")
        self.c.sendall(b"done qwen")
        w._serve_one(self.pool, self.s, 0)
        self.assertEqual(self.pool.acquire.call_args_list, [call("bolt", automatic=True), call("qwen", speculate=True)])
        self.pool.drop.assert_not_called()

    def test_unexpected_disconnect_drops_worker(self):
        self.c.sendall(b"auto bolt")
        self.c.shutdown(socket.SHUT_WR)
        with self.assertRaises(w.pm.PrivateUnavailable):
            w._serve_one(self.pool, self.s, 0)
        self.pool.drop.assert_called_once_with("bolt")
        self.pool.acquire.assert_called_once()

    def test_dead_child_is_released_without_waiting_for_deadline(self):
        self.worker.proc.poll.return_value = 1
        self.c.sendall(b"auto bolt")
        w._serve_one(self.pool, self.s, 0)
        self.pool.drop.assert_called_once_with("bolt")

    def test_failed_prediction_does_not_discard_good_slot(self):
        self.pool.acquire.side_effect = ["bolt", OSError("unavailable")]
        self.c.sendall(b"auto bolt")
        self.c.sendall(b"done qwen")
        w._serve_one(self.pool, self.s, 0)
        self.pool.drop.assert_not_called()

    def test_opening_does_not_displace_active_weights(self):
        self.c.sendall(b"open qwen")
        w._serve_one(self.pool, self.s, 0)
        self.assertEqual(self.c.recv(30), b"accepted")
        self.pool.acquire.assert_not_called()
        self.pool.drop.assert_not_called()

    def test_open_only_speculates_on_empty_pool(self):
        self.pool.workers = {}
        self.c.sendall(b"open qwen")
        w._serve_one(self.pool, self.s, 0)
        self.pool.acquire.assert_called_once_with("qwen", speculate=True)
        self.pool.drop.assert_not_called()

    def test_only_an_active_window_and_no_stop(self):
        with patch.object(w, "_alive", REAL_ALIVE), patch.object(w, "STOP") as stop:
            stop.exists.return_value = False
            self.assertTrue(w._alive(self.c.fileno()))
            stop.exists.return_value = True
            self.assertFalse(w._alive(self.c.fileno()))
            stop.exists.return_value = False
            self.s.close()
            self.assertFalse(w._alive(self.c.fileno()))


REAL_ALIVE = w._alive
if __name__ == "__main__":
    unittest.main(verbosity=2)
