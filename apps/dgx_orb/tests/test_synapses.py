"""Real events, selection and redraws stay independent, even on a paused map."""

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_synapses as syn  # noqa: E402

work = syn.work
REPLY = work.lanes.KEYS["reply"]
REV = "a123456789bc"


def sample(phase="reading", age=0.0, lane="reply", engine=""):
    return dict(lane=lane, phase=phase, engine=engine, age=age, live=True)


def scene():
    node = SimpleNamespace(key=REPLY, parent=work.KEY, title="PRIVATE", source=None, kind="surface")
    xy = {"francis": (400, 350, 1), work.KEY: (400, 220, 1), REPLY: (195, 185, 0.77)}
    return dict(key=(REV, 800, 600, 5, REPLY, (), None, False, None), nodes=[node], xy=xy, hit_keys=set(xy))


class LiveSignals(unittest.TestCase):
    def test_first_frame_and_heartbeats_do_not_fire_or_replay_jobs(self):
        frame = scene()
        tracker = syn.SourceStarts()
        job = SimpleNamespace(key="job", kind="live", source=Mock(kind="board_task"), epoch=100)
        frame["nodes"] = [job]
        frame["xy"]["job"] = (220, 210, 1)
        frame["hit_keys"].add("job")

        def starts(t):
            return tracker.points(frame, (2, 3), 800, 600, t, 100 + t)

        self.assertEqual(starts(0), [])
        job.epoch = 101
        self.assertEqual(starts(1), [])
        job.kind = "queued"
        self.assertEqual(starts(2), [])
        job.kind = "live"
        self.assertEqual(starts(2.5), [(222, 213, 1)])
        job.epoch = 103
        self.assertEqual(starts(3.2), [])
        job.kind = "stale"
        self.assertEqual(starts(4), [])
        job.kind = "live"
        self.assertEqual(starts(12), [])

    def test_live_lease_must_be_in_the_presented_frame(self):
        frame = scene()
        tracker = syn.SourceStarts()
        tracker.points(frame, (0, 0), 800, 600, 0, 100)
        turn = SimpleNamespace(key="new", kind="live", source=Mock(kind="hermes_session"), epoch=101)
        frame["nodes"].append(turn)
        frame["xy"]["new"] = (203, 215, 1)
        self.assertFalse(tracker.points(frame, (0, 0), 800, 600, 1, 101))
        frame["hit_keys"].add("new")
        self.assertTrue(tracker.points(frame, (0, 0), 800, 600, 1.1, 101.1))
        turn.kind = "done"
        self.assertFalse(tracker.points(frame, (0, 0), 800, 600, 1.15, 101.15))

    def test_one_fade_per_real_transition_never_a_loop(self):
        data = syn.Signals()
        self.assertEqual(data.sample([], (), 1), {})
        self.assertEqual(data.sample([sample()], (), 2), {"reply": 1})
        self.assertAlmostEqual(data.sample([sample()], (), 2.3)["reply"], 0.5)
        for now in (2.61, 3, 35):
            self.assertEqual(data.sample([sample()], (), now), {})
        self.assertEqual(data.sample([sample("thinking")], (), 35), {"reply": 1})
        self.assertEqual(data.sample([sample("thinking", engine="bolt")], (), 40), {"reply": 1})
        self.assertEqual(data.sample([], (), 40.01), {})
        self.assertEqual(data.sample([sample(age=9.2)], (), 41), {})

    def test_timing_comes_from_current_turn_only(self):
        data = syn.Signals()
        rows = [sample("thinking"), sample("comparing", 0.12, "review")]
        events = data.sample(rows, [sample("thinking", age=1)], 100)
        self.assertEqual(set(events), {"review"})
        self.assertAlmostEqual(events["review"], 0.8)
        self.assertEqual(data.sample([sample(age=-1), sample(age=155, lane="review")], [], 102), {})

    def test_shifts_hit_testing_and_no_hint_of_activity_on_a_missing_branch(self):
        frame = scene()
        cr = Mock()

        def fire():
            return syn.fire(cr, frame, (3, 7), 800, 600, {"reply": 0.8, "business": 0.96})

        points = fire()
        self.assertEqual(points, [(198, 192, 0.8), (403, 227, 0.8), (403, 325, 0.8)])
        frame["hit_keys"].remove(REPLY)
        self.assertEqual(fire(), [])
        frame["hit_keys"] = {REPLY}
        self.assertEqual(fire(), [])
        self.assertEqual(cr.save.call_count, cr.restore.call_count)

    def test_idle_completed_and_stale_have_no_sparks(self):
        feed = syn.Feed()
        clock = self.enterContext(patch.object(syn.time, "monotonic", return_value=10))
        fire = self.enterContext(patch.object(syn, "_spark"))
        glow = self.enterContext(patch.object(syn, "_bloom"))
        mark = self.enterContext(patch.object(syn, "_chat_mark"))
        feed._bundle = 10, (sample("complete"), dict(sample(), live=False)), ()
        feed.compact(Mock(), 108, 108)
        fire.assert_not_called()
        glow.assert_not_called()
        feed._bundle = 10, (sample(), sample("comparing", lane="review")), ()
        feed.compact(Mock(), 108, 108)
        self.assertEqual(fire.call_count, 2)
        mark.assert_called_once_with(unittest.mock.ANY, 78, 79, True)
        clock.return_value = 11
        feed.compact(Mock(), 108, 108)
        self.assertEqual(glow.call_count, 4)
        clock.return_value = 17
        feed.compact(Mock(), 108, 108)
        self.assertEqual(glow.call_count, 4)
        self.assertEqual(fire.call_count, 2)
        self.assertEqual(mark.call_count, 2)

    def test_focusing_chat_does_not_claim_inference(self):
        feed = syn.Feed()
        self.enterContext(patch.object(syn.time, "monotonic", return_value=3))
        feed._bundle = 3, (), ()
        cr = Mock()
        with patch.object(syn, "_chat_mark") as mark, patch.object(syn, "_spark") as spark:
            feed.chat_state("focused")
            feed.compact(cr, 108, 108)
            mark.assert_called_once_with(cr, 78, 79, False)
            view, active = feed._details("reply")
            self.assertFalse(active)
            self.assertIn("focus", view.items[1].text)
            feed.chat_state("sending")
            self.assertIn("in transit", feed._details("reply")[0].items[1].text)
            feed.chat_state("unknown")
            feed.compact(cr, 108, 108)
            self.assertEqual(len(feed._details("reply")[0].items), 1)
            self.assertEqual(mark.call_count, 1)
            spark.assert_not_called()


class Selection(unittest.TestCase):
    def setUp(self):
        self.frame = scene()

    def read(self, selected=REPLY):
        return syn.selection(self.frame, selected, (5, 2), 800, 600)

    def test_visible_selection_needs_a_matching_committed_frame(self):
        self.assertIsNone(self.read("other"))
        self.assertEqual(self.read(), ("reply", (200, 187)))
        self.frame["key"] = (REV, 800, 600, 1, (REPLY, "link"), (), None, False, None)
        self.assertEqual(self.read(), ("reply", (200, 187)))
        self.frame["nodes"] *= 2
        self.assertIsNone(self.read())
        self.frame["nodes"].pop()
        self.frame["hit_keys"].remove(REPLY)
        self.assertIsNone(self.read())
        self.frame["hit_keys"].add(REPLY)
        self.frame["xy"][REPLY] = (-40, 80, 1)
        self.assertIsNone(self.read())
        self.frame = scene()
        self.frame["key"] = (REV, 800, 600, 1, REPLY, (), None, True, None)
        self.assertIsNone(self.read())
        self.frame["key"] = (REV, 1024, 600, 1, REPLY, (), None, False, None)
        self.assertIsNone(self.read())

    def test_only_typed_sources_can_report_a_blocker(self):
        node = SimpleNamespace(key="PRIVATE", kind="blocked", source=None, title="Blocked", parent="jobs")
        self.assertEqual(syn._category(node), "map")
        node.source = Mock(kind="board_task")
        self.assertEqual(syn._category(node), "blocked")
        node.source.validate.side_effect = ValueError()
        self.assertIsNone(syn._category(node))
        node.source = Mock(kind="hermes_session")
        self.assertEqual(syn._category(node), "sessions")
        node.kind = "stale"
        self.assertIsNone(syn._category(node))

    def test_look_does_not_fire_or_survive_view_switch(self):
        feed = syn.Feed()
        self.enterContext(patch.object(work.Feed, "present"))
        self.enterContext(patch.object(work.Feed, "paint"))
        draw = self.enterContext(patch.object(feed.gaze, "draw"))
        fire = self.enterContext(patch.object(syn, "_spark"))
        feed.present(Mock(), 800, 600, self.frame, (5, 2), REPLY, None, None)
        feed.paint(Mock(), 800, 600, None)
        self.assertEqual(feed.focus, (REV, "reply"))
        self.assertEqual(draw.call_args.args[1:3], ((405, 352), (200, 187)))
        fire.assert_not_called()
        feed.paint(Mock(), 800, 600, None)
        self.assertEqual(feed.focus, (None, None))
        feed.focus = (REV, "review")
        feed.compact(Mock(), 108, 108)
        self.assertEqual(feed.focus, (None, None))

    def test_turn_uses_short_arc_and_stops_at_deselection(self):
        light = syn.Gaze()
        c = Mock()
        with patch.object(syn, "_bloom"):
            light.draw(c, (200, 200), (100, 201), 1)
            light.draw(c, (200, 200), (100, 199), 1.04)
        self.assertAlmostEqual(light.angle, math.pi, places=2)
        light.draw(c, (200, 200), None, 1.06)
        self.assertIsNone(light.angle)
        self.assertEqual(c.save.call_count, c.restore.call_count)

    def test_paused_map_clears_fade_and_drops_focus_on_hide(self):
        feed = syn.Feed()
        feed._lit = True
        feed._area = (4, 9, 40, 78)
        feed.focus = (REV, "prediction")
        window = Mock()
        with patch.object(work.Feed, "_pulse", side_effect=[True, False]):
            self.assertTrue(feed._pulse(window))
            window.queue_draw_area.assert_called_once_with(*feed._area)
            self.assertFalse(feed._pulse(window))
        self.assertEqual(feed.focus, (None, None))


if __name__ == "__main__":
    unittest.main()
