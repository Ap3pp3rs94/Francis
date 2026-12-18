"""Synthetic activity updates without a desktop or file-watch service."""

import gc
import os
from pathlib import Path
from queue import Queue
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_wake as wake  # noqa: E402


class Feed:
    _until = 0
    _worker = None

    def __init__(self, directory):
        self.reader = SimpleNamespace(ROOT=directory)
        self.samples = Queue()
        self.changed = Mock()

    def _refresh(self):
        self.samples.put(threading.current_thread())


class Wake(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.feed = Feed(self.directory)
        self.sampler = wake.Sampler()
        self.idles = Queue()
        glib = SimpleNamespace(idle_add=lambda fn, ref: self.idles.put((fn, ref)))
        self.enterContext(patch.dict(sys.modules, {"gi.repository.GLib": glib}))
        self.sampler.enable(self.feed)
        self.addCleanup(self.stop)

    def stop(self):
        if hasattr(self, "feed") and self.feed._worker:
            self.feed._until = 0
            self.feed._worker.join(1)
            self.assertFalse(self.feed._worker.is_alive())

    def start(self):
        self.enterContext(patch.object(wake.strip, "POLL", 10))  # Only a directory change can beat a one-second wait.
        os.utime(self.directory, (1, 1))
        self.sampler.visible(self.feed, time.monotonic())
        self.assertIs(self.feed.samples.get(timeout=1), self.feed._worker)
        self.assertTrue(self.idles.empty())

    def test_atomic_replacement_and_delete_coalesce_before_gtk_repaints(self):
        old = self.directory / "reply.json"
        temp = self.directory / "reply.next"
        old.touch()
        temp.touch()
        self.start()
        worker = self.feed._worker
        os.replace(temp, old)
        notify, ref = self.idles.get(timeout=1)
        self.assertIs(self.feed.samples.get_nowait(), worker)
        old.unlink()
        self.assertIs(self.feed.samples.get(timeout=1), worker)
        self.assertTrue(self.idles.empty())
        self.feed.changed.assert_not_called()
        self.feed.changed.side_effect = lambda: self.sampler.visible(self.feed, time.monotonic())
        self.assertIs(notify(ref), False)
        self.feed.changed.assert_called_once_with()
        self.assertIs(self.feed._worker, worker)
        self.assertTrue(self.idles.empty())

    def test_retirement_stops_worker_and_ignores_queued_repaint(self):
        self.start()
        (self.directory / "review.json").touch()
        notify, ref = self.idles.get(timeout=1)
        worker = self.feed._worker
        del self.feed
        gc.collect()
        worker.join(1)
        self.assertIsNone(ref())
        self.assertFalse(worker.is_alive())
        self.assertIs(notify(ref), False)

    def test_missing_metadata_or_unchanged_directory_preserves_expiry_polling(self):
        for result in (FileNotFoundError, PermissionError, SimpleNamespace(st_mtime_ns=123)):
            now = 0.0

            def advance(delay):
                nonlocal now
                now += max(delay, 1e-6)

            clock = SimpleNamespace(monotonic=lambda: now, sleep=advance)
            stat = Mock(side_effect=result) if isinstance(result, type) else Mock(return_value=result)
            reads = []
            self.feed._refresh = lambda: reads.append(round(now, 3))
            self.feed._until = 0.51
            with patch.object(wake, "os", SimpleNamespace(stat=stat)), patch.object(wake, "time", clock):
                self.sampler._sample(weakref.ref(self.feed))
            self.assertEqual(reads, [0, 0.25, 0.5])
            self.assertEqual(stat.call_count, 13)
            stat.assert_called_with(self.directory, follow_symlinks=False)
            self.assertTrue(self.idles.empty())

    def test_no_glib_still_samples_live_changes(self):
        with patch.dict(sys.modules, {"gi.repository.GLib": None}):
            self.sampler.enable(self.feed)
        self.start()
        (self.directory / "business.json").touch()
        self.assertIs(self.feed.samples.get(timeout=1), self.feed._worker)
        self.assertTrue(self.idles.empty())


if __name__ == "__main__":
    unittest.main()
