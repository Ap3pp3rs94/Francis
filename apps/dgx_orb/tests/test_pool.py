"""Offline tests of Reply's model residency policy. All resources are synthetic."""

from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_models as models
import francis_warm as warm


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.pool = warm.Pool()
        self.clock = self.enterContext(patch.object(warm, "time")).monotonic
        self.clock.return_value = 5.0
        self.free = self.enterContext(patch.object(warm.pm, "_available", return_value=100000))
        self.shared = self.enterContext(patch.object(models, "_resident_bolt", return_value=False))
        self.enterContext(patch.object(warm.pm, "_model_path", side_effect=lambda k: Path("/mock") / k))
        self.enterContext(patch.object(warm.pm, "_RUN", Path("/mock")))
        self.dirs = []
        self.enterContext(patch.object(warm.tempfile, "TemporaryDirectory", side_effect=self.directory))
        self.spawn = self.enterContext(patch.object(warm.pm, "_spawn", side_effect=self.process))
        self.stop = self.enterContext(patch.object(warm.pm, "_stop"))
        self.start = self.enterContext(patch.object(self.pool, "_start", wraps=self.pool._start))
        self.addCleanup(self.pool.close)

    def directory(self, **kwargs):
        d = MagicMock()
        d.__enter__.return_value = f"/mock/francis-{len(self.dirs):08d}"
        self.dirs.append(d)
        return d

    @staticmethod
    def process(key, path, sock):
        worker = Mock(name=key)
        worker.poll.return_value = None
        return worker

    def test_prediction_and_switch_reuse_both_small_engines(self):
        for primary, alternate in [("bolt", "qwen"), ("qwen", "bolt")]:
            with self.subTest(primary=primary):
                self.start.reset_mock()
                self.assertEqual(self.pool.acquire(primary), primary)
                self.assertEqual(self.pool.acquire(alternate, speculate=True), alternate)
                original = dict(self.pool.workers)
                self.assertEqual(set(original), {"bolt", "qwen"})
                for key in (primary, alternate, primary):
                    self.assertEqual(self.pool.acquire(key), key)
                    self.assertIs(self.pool.workers[key], original[key])
                self.assertEqual(self.start.call_args_list, [call(primary), call(alternate)])
                self.pool.close()

    def test_prediction_preserves_headroom_and_never_starts_flash(self):
        self.assertIsNone(self.pool.acquire("flash", speculate=True))
        self.pool.acquire("bolt")
        self.assertIsNone(self.pool.acquire("flash", speculate=True))
        self.free.return_value = warm.pm.MIN_MIB["qwen"] + 16384 - 1
        self.assertIsNone(self.pool.acquire("qwen", speculate=True))
        self.start.assert_called_once_with("bolt")
        self.stop.assert_not_called()
        self.free.return_value += 1
        self.assertEqual(self.pool.acquire("qwen", speculate=True), "qwen")
        self.stop.assert_not_called()

    def test_no_prediction_displaces_flash_or_loads_alongside_it(self):
        self.pool.acquire("flash")
        for key in ("bolt", "qwen"):
            self.assertIsNone(self.pool.acquire(key, speculate=True))
        self.start.assert_called_once_with("flash")
        self.stop.assert_not_called()
        self.assertEqual(self.pool.acquire("qwen"), "qwen")
        self.assertEqual(set(self.pool.workers), {"qwen"})
        self.stop.assert_called_once()

    def test_release_idle_weights_before_admitting_flash(self):
        self.pool.acquire("qwen")
        self.pool.acquire("bolt")
        self.free.side_effect = lambda: 100000 - 20000 * len(self.pool.workers)
        self.assertLess(self.free(), warm.pm.MIN_MIB["flash"])
        self.assertEqual(self.pool.acquire("flash"), "flash")
        self.assertEqual(set(self.pool.workers), {"flash"})
        self.assertEqual(self.stop.call_count, 2)

    def test_forced_model_never_substituted_when_auto_can_use_qwen(self):
        self.free.return_value = warm.pm.MIN_MIB["flash"] - 1
        self.assertIsNone(self.pool.acquire("flash", automatic=False))
        self.spawn.assert_not_called()
        self.assertEqual(self.pool.acquire("flash", automatic=True), "qwen")
        self.start.assert_called_once_with("qwen")

    def test_low_memory_manual_refusal_and_auto_shared_fallback(self):
        self.free.return_value = warm.pm.MIN_MIB["qwen"] - 1
        self.shared.return_value = True
        self.assertIsNone(self.pool.acquire("qwen"))
        self.shared.assert_not_called()
        self.assertEqual(self.pool.acquire("flash", automatic=True), "managed")
        self.shared.return_value = False
        self.assertIsNone(self.pool.acquire("qwen", automatic=True))
        self.spawn.assert_not_called()

    def test_resident_bolt_is_never_started_or_stopped_by_the_pool(self):
        self.shared.return_value = True
        for speculative in (True, False):
            self.assertEqual(self.pool.acquire("bolt", speculate=speculative), "managed")
        self.pool.close()
        self.assertFalse(self.pool.workers)
        self.spawn.assert_not_called()
        self.stop.assert_not_called()

    def test_expiration_renews_on_use_then_releases_once(self):
        for key in warm.TTL:
            with self.subTest(key=key):
                self.stop.reset_mock()
                self.pool.acquire(key)
                worker = self.pool.workers[key]
                self.clock.return_value += warm.TTL[key] - 1
                self.pool.acquire(key)
                self.clock.return_value += 1
                self.pool.trim()
                self.assertIs(self.pool.workers[key], worker)
                self.clock.return_value += warm.TTL[key] - 1
                self.pool.trim()
                self.assertFalse(self.pool.workers)
                self.pool.close()
                self.stop.assert_called_once_with(worker.proc)
                self.dirs[-1].__exit__.assert_called_once()

    def test_pressure_releases_oldest_then_rechecks_free_memory(self):
        self.pool.acquire("bolt")
        self.clock.return_value += 1
        self.pool.acquire("qwen")
        self.free.side_effect = lambda: 19000 if len(self.pool.workers) == 2 else 40000
        self.pool.trim()
        self.assertEqual(set(self.pool.workers), {"qwen"})
        self.stop.assert_called_once()
        self.free.side_effect = None
        self.free.return_value = 19000
        self.pool.trim()
        self.assertFalse(self.pool.workers)

    def test_flash_pressure_boundary(self):
        self.pool.acquire("flash")
        self.free.return_value = 12288
        self.pool.trim()
        self.assertIn("flash", self.pool.workers)
        self.free.return_value -= 1
        self.pool.trim()
        self.assertFalse(self.pool.workers)

    def test_dead_worker_is_reaped_and_close_is_idempotent(self):
        self.pool.acquire("bolt")
        self.pool.acquire("qwen")
        b, q = (self.pool.workers[k].proc for k in ("bolt", "qwen"))
        q.poll.return_value = 1
        self.pool.trim()
        self.stop.assert_called_once_with(q)
        self.pool.drop("qwen")
        self.pool.close()
        self.pool.close()
        self.assertEqual(self.stop.call_args_list, [call(q), call(b)])
        for d in self.dirs:
            d.__exit__.assert_called_once()

    def test_failed_spawn_releases_directory_without_registering_worker(self):
        self.spawn.side_effect = OSError("synthetic startup failure")
        with self.assertRaises(OSError):
            self.pool.acquire("bolt")
        self.assertFalse(self.pool.workers)
        self.dirs[0].__exit__.assert_called_once()
        self.stop.assert_not_called()


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.", "tempfile.")) or event in (
            "os.system",
            "os.exec",
            "os.posix_spawn",
        ):
            raise AssertionError("Unexpected external activity in pool test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
