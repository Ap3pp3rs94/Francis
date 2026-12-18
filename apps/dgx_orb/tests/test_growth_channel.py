"""Isolate both ends of the journal's read-only projection from the running desktop."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import os
from pathlib import Path
import select
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_growth as growth
from francis_initiative import DIRECTORY, FILENAME

state = growth.state
_EMPTY = growth.Outlook()
_DAY = date.today().isoformat()


def progress():
    return dict(
        topic="numbers",
        basis="mismatch",
        count=3,
        days=2,
        limited=False,
        reason="a private message",
        history=[
            dict(
                day=_DAY,
                topic="constraints",
                basis="feedback",
                limited=False,
                scores=[["qwen", 8, 10, True], ["bolt", 10, 10, False]],
                label="another private message",
            )
        ],
    )


class GrowthChannel(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        root = home / ("isolated-" * 14)
        chat = home / "conversation" / "messages.sqlite3"
        reviews = home / "reviews.json"
        self.enterContext(patch.object(state, "ROOT", root))
        self.enterContext(patch.object(state.sources, "CHAT", chat))
        self.enterContext(patch.object(state.sources, "REVIEWS", reviews))
        self.settings = chat.parent / DIRECTORY / FILENAME
        self.settings.parent.mkdir(parents=True)
        for path in (chat, reviews, self.settings):
            path.write_text("private source")
        with state.edit() as journal:
            journal.update(paused_at=0, work_enabled=True)
        self.addCleanup(os.close, state.lock("watch.lock"))
        self.target = {"fact": "private finding", "rank": 1}
        self.next = {"fact": "a later private item", "rank": 2}
        self.enterContext(patch.object(state, "candidates", return_value=[self.next]))
        self.life = SimpleNamespace(
            STOP=home / "STOP",
            nightly=SimpleNamespace(progress=Mock(side_effect=progress)),
            work=SimpleNamespace(pending=Mock(return_value=self.target), priority=lambda row: row["rank"]),
        )
        self.clock = self.enterContext(patch.object(growth, "time"))
        self.clock.monotonic.return_value = 500
        self.publisher = growth.Publisher(self.life)
        glib = Mock()
        self.publisher.attach(glib)
        self.assertIsNotNone(self.publisher.listener)
        self.addCleanup(self.publisher.listener.close)
        self.serve = glib.io_add_watch.call_args.args[-1]

    def request(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(growth.read)
            self.assertTrue(select.select([self.publisher.listener], [], [], 1)[0])
            self.assertTrue(self.serve())
            return task.result(timeout=1)

    def test_same_account_only_with_no_message_text_or_paths(self):
        self.assertEqual(self.request(), _EMPTY)
        self.publisher.refresh()
        result = self.request()
        self.assertEqual(result.target, state.version(self.target))
        self.assertEqual(result.topics, ("numbers", "constraints"))
        self.assertEqual((result.days, result.count), (2, 3))
        self.assertTrue(result.latest("constraints").changed)
        self.assertIn("8/12", " ".join(result.describe("constraints")))
        self.assertNotIn(b"private", self.publisher.snapshot[2])
        self.assertNotIn(str(state.ROOT).encode(), self.publisher.snapshot[2])
        self.assertEqual(result, growth.decode(json.loads(self.publisher.snapshot[2])))
        with patch.object(growth.focus, "_peer", return_value=None):
            self.assertEqual(self.request(), _EMPTY)
        with patch.object(state, "watching", return_value=False):
            self.assertEqual(growth.read(), _EMPTY)

    def test_refresh_lifetime_clock_reversal_and_stop(self):
        self.publisher.refresh()
        self.clock.monotonic.return_value = 503
        self.publisher.refresh()
        self.life.nightly.progress.assert_called_once()
        self.assertNotEqual(self.request(), _EMPTY)
        self.clock.monotonic.return_value = 499
        self.assertEqual(self.request(), _EMPTY)
        self.clock.monotonic.return_value = 525
        self.assertEqual(self.request(), _EMPTY)
        self.publisher.refresh()
        self.assertNotEqual(self.request(), _EMPTY)
        self.life.STOP.touch()
        self.assertEqual(self.request(), _EMPTY)
        self.assertEqual(growth.decode(growth.collect(self.life)), _EMPTY)

    def test_fresh_practice_write_refreshes_without_a_blank_frame(self):
        self.publisher.refresh()
        for path in (state.ROOT / "nightly.json", state.ROOT / "system-review.json"):
            path.write_text("new reading")
            self.assertNotEqual(self.request(), _EMPTY)
        self.assertEqual(self.life.nightly.progress.call_count, 3)

    def test_each_deleted_input_invalidates_the_published_snapshot(self):
        for path in (
            state.sources.CHAT,
            state.sources.REVIEWS,
            self.settings,
            state.ROOT / "life.json",
            state.ROOT / "nightly.json",
            state.ROOT / "system-review.json",
            state.ROOT / "correction-practice.json",
        ):
            with self.subTest(name=path.name):
                if not path.exists():
                    path.write_text("{}")
                self.publisher.refresh()
                self.assertNotEqual(self.request(), _EMPTY)
                path.unlink()
                self.assertEqual(self.request(), _EMPTY)
                if path.name == "life.json":
                    with state.edit() as journal:
                        journal.update(paused_at=0, work_enabled=True)

    def test_racing_change_missing_evidence_and_pause_cannot_keep_a_candidate(self):
        def changed():
            state.sources.CHAT.unlink()
            return progress()

        self.life.nightly.progress.side_effect = changed
        self.publisher.refresh()
        self.assertEqual(self.request(), _EMPTY)
        self.life.nightly.progress.side_effect = OSError
        self.publisher.refresh()
        self.assertEqual(self.request(), _EMPTY)
        self.life.nightly.progress.side_effect = progress
        self.publisher.refresh()
        self.assertNotEqual(self.request(), _EMPTY)
        with state.edit() as journal:
            journal["paused_at"] = journal["start"]
        self.assertEqual(self.request(), _EMPTY)
        self.publisher.refresh()
        self.assertEqual(self.request(), _EMPTY)


class ProjectionValidation(unittest.TestCase):
    def test_daytime_rounds_are_distinct_from_tonight_and_require_complete_scores(self):
        session = dict(day=date.today().isoformat(), rounds=(3, 5), scores=[("bolt", 7, 8, True)], posted=False)
        data = dict(progress(), daytime=session)
        view = growth.decode(growth.project("", data))
        self.assertIn("capability", view.topics)
        self.assertEqual(view.topic, "numbers")
        self.assertIn("8/10", view.daytime.progress)
        self.assertIn("3/5", " ".join(view.describe("capability")))
        for rounds in ((True, 5), (2, 6), (5, 5), (3, 4)):
            data["daytime"] = dict(session, rounds=rounds)
            with self.assertRaises(ValueError):
                growth.decode(growth.project("", data))

    def test_requested_practice_has_no_manufactured_signal(self):
        plan = dict(progress(), topic="evidence", basis="requested", count=0, days=0)
        view = growth.decode(growth.project("", plan))
        self.assertIn("Chosen for tonight", next(view.describe("evidence")))
        for key in ("days", "count"):
            with self.assertRaises(ValueError):
                growth.decode(growth.project("", dict(plan, **{key: 1})))

    def test_reject_invalid_status_counters_topics_and_sequences(self):
        for position, invalid in (
            (0, "published title"),
            (1, "free text"),
            (2, "unverified"),
            (2, "rotation"),
            (3, True),
            (3, 0),
            (3, 401),
            (4, 0),
            (4, 8),
            (5, "yes"),
            (6, [[]]),
        ):
            wire = growth.project("", progress())
            wire[position] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                growth.decode(wire)
        wire = growth.project("", progress())
        wire[-1] *= 2
        with self.assertRaises(ValueError):
            growth.decode(wire)

    def test_reject_future_dates_invented_gains_and_duplicate_engines(self):
        for index, invalid in (
            (0, (date.today() + timedelta(days=1)).isoformat()),
            (1, "unverified"),
            (2, "note"),
            (4, 0),
            (3, [["bolt", 10, 10, True]]),
            (3, [["qwen", False, 9, False]]),
            (3, [["qwen", 3, 13, True]]),
            (3, [["unknown", 4, 11, False]]),
            (3, [["qwen", 4, 8, False]] * 2),
        ):
            wire = growth.project("", progress())
            wire[6][0][index] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                growth.decode(wire)


if __name__ == "__main__":
    unittest.main()
