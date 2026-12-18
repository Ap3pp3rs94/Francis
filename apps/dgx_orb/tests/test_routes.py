"""Exercise preload learning with real, disposable Reply stores and no model calls."""

import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_models as models
import francis_routes as routes
from orb_message_store import OrbMessages

BOLT = models.Choice("bolt", True)
QWEN = models.Choice("qwen", True)
FLASH = models.Choice("flash", True)
PRIVATE = "Private fixture text"


class RouteLearning(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.store = OrbMessages(root)
        self.enterContext(patch.object(routes, "CHAT", self.store.file))
        self.enterContext(patch.object(models, "STATE_DIR", root / "preferences"))
        self.file = models.STATE_DIR / "routes.json"
        self.now = self.enterContext(patch.object(routes.time, "clock_gettime", return_value=1000))

    def pending(self, body=PRIVATE):
        return self.store.post_human(body)

    def submit(self, choice=BOLT, body=PRIVATE, tools=(), following=None, *, reply="Synthetic reply", seconds=0.32):
        item = self.pending(body)
        routes.record(choice, body, tools, item["input_id"], following, seconds)
        self.store.settle(item["id"], reply=reply)
        return item

    def train(self, count=3):
        for _ in range(count):
            self.submit(BOLT)
            self.submit(QWEN, "Analyze this example.")

    def test_requires_three_consistent_transitions_and_the_actual_pending_text(self):
        self.train(2)
        self.submit()
        # An unfinished answer cannot count as a transition.
        current = self.pending()
        routes.record(QWEN, PRIVATE, (), current["input_id"], None, 1.2)
        self.assertIn("sampled · 5", routes.summary())
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), current["input_id"], None))
        self.store.settle(current["id"], reply="Synthetic reply")
        current = self.pending()
        ident = current["input_id"]
        self.assertEqual(routes.plan(BOLT, PRIVATE, (), ident, None), "qwen")
        self.assertIsNone(routes.plan(BOLT, PRIVATE, ("private tool",), ident, None))
        self.assertIsNone(routes.plan(BOLT, "Different text", (), ident, None))
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), "a" * 32, None))
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), None, None))
        self.assertIsNone(routes.plan(FLASH, PRIVATE, (), ident, "bolt"))
        self.assertIsNone(routes.plan(models.Choice("bolt", False), PRIVATE, (), ident, "qwen"))
        self.assertIsNone(routes.plan(BOLT, "Different text", (), ident, "flash"))
        self.assertEqual(BOLT.key, "bolt")

    def test_can_skip_extra_load_and_returns_to_default_on_mixed_evidence(self):
        for _ in range(4):
            self.submit(QWEN, "Continue", following="bolt", seconds=120)
        current = self.pending("Continue")
        self.assertIsNone(routes.plan(QWEN, "Continue", (), current["input_id"], "bolt"))
        self.assertIn("0 of 3", routes.summary())
        self.store.settle(current["id"], reply="No sample")
        for _ in range(2):
            self.submit(QWEN, "Continue", following="bolt", seconds=120)
            self.submit(BOLT, seconds=0.01)
        current = self.pending("Continue")
        self.assertEqual(routes.plan(QWEN, "Continue", (), current["input_id"], "bolt"), "bolt")
        self.assertIn("2 of 5", routes.summary())

    def test_flash_is_never_a_preload_and_faster_work_never_wins_votes(self):
        for _ in range(3):
            self.submit(BOLT, seconds=0.01)
            self.submit(FLASH, seconds=100)
        item = self.pending()
        self.assertEqual(routes.plan(BOLT, PRIVATE, (), item["input_id"], "qwen"), "qwen")
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), item["input_id"], None))

    def test_deletion_cannot_link_surviving_neighbors_or_count_a_ghost_reply(self):
        self.train()
        with sqlite3.connect(self.store.file) as db:
            db.execute("DELETE FROM message WHERE id IN (3,4)")
            db.execute("UPDATE message SET status='unconfirmed' WHERE id=5")
            db.execute("INSERT INTO message(author,body,status,reply_to) VALUES('Francis','extra','ready',9)")
        current = self.pending()
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), current["input_id"], None))
        self.assertIn("sampled · 3", routes.summary())
        self.assertEqual(list(routes._pairs(routes._verified(routes._read()))), [])

    def test_manual_gap_window_change_and_idle_boundary_do_not_count(self):
        for _ in range(3):
            self.submit(BOLT, following="qwen")
            self.submit(models.Choice("bolt", False))
            self.submit(QWEN)
            self.submit(BOLT, following="qwen")
            with patch.object(routes, "_window", return_value="e" * 64):
                self.submit(QWEN)
            self.submit(BOLT, following="qwen")
            self.now.return_value += 121
            self.submit(QWEN)
        current = self.pending()
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), current["input_id"], None))
        self.assertIn("No preload hints", routes.summary())

    def test_mismatched_inputs_invalid_timings_and_failed_storage_are_ignored(self):
        item = self.pending()
        ident = item["input_id"]
        for body, token, seconds in (
            ("another turn", ident, 1),
            (PRIVATE, "z", 1),
            (PRIVATE, "c" * 32, 1),
            (PRIVATE, ident, -1),
            (PRIVATE, ident, float("nan")),
            (PRIVATE, ident, float("inf")),
        ):
            routes.record(BOLT, body, (), token, None, seconds)
        self.assertFalse(self.file.exists())
        routes.record(BOLT, PRIVATE, (), ident, None, 0.1)
        self.store.settle(item["id"])
        self.assertIn("No verified", routes.summary())
        routes.record(BOLT, PRIVATE, (), ident, None, 0.1)
        self.assertIn("No verified", routes.summary())

    def test_private_bounded_timing_and_forget_preserve_chat_and_preferences(self):
        for _ in range(routes._LIMIT + 2):
            item = self.submit(BOLT, tools=("private tool",), following="qwen")
        raw = self.file.read_text()
        self.assertEqual(len(json.loads(raw)), routes._LIMIT)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        for secret in (PRIVATE, "Synthetic reply", "private tool", item["input_id"]):
            self.assertNotIn(secret, raw)
        self.assertIn("0.32 s", routes.summary())
        models.save("mode", "qwen")
        before = self.store.file.read_bytes()
        self.assertIn("cleared", routes.forget())
        self.assertFalse(self.file.exists())
        self.assertEqual(models.read("mode"), "qwen")
        self.assertEqual(self.store.file.read_bytes(), before)
        self.assertIn("No verified", routes.summary())

    def test_invalid_cache_locked_directory_and_untrusted_chat_do_not_change_reply(self):
        self.train()
        before = self.file.read_bytes()
        current = self.pending()
        ident = current["input_id"]
        fd = os.open(models.STATE_DIR, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            routes.record(BOLT, PRIVATE, (), ident, None, 0)
            self.assertEqual(self.file.read_bytes(), before)
        finally:
            os.close(fd)
        self.store.file.chmod(0o644)
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), ident, None))
        self.store.file.chmod(0o600)
        self.file.write_text('[["invalid"]]')
        self.assertIn("can’t verify", routes.summary())
        self.assertIsNone(routes.plan(BOLT, PRIVATE, (), ident, None))
        self.file.unlink()
        self.file.symlink_to(self.store.file)
        before = self.store.file.read_bytes()
        routes.record(BOLT, PRIVATE, (), ident, None, 0)
        self.assertEqual(self.store.file.read_bytes(), before)
        self.assertIn("can’t verify", routes.summary())


if __name__ == "__main__":
    unittest.main()
