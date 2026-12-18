"""Shared map and compact Orb transitions in a disposable renderer with no display."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_overview as graph  # noqa: E402
import francis_synapses as signals  # noqa: E402


IDLE = ((), (), False)
CALL = graph.Edge("a", "b", "Local inference", "Local", "capability")
RUNNING = ((CALL,), (), False)


class GrowthMotion(unittest.TestCase):
    def setUp(self):
        self.motion = graph.Motion(reduced=False)
        self.ctx = Mock()
        self.frame = dict(
            hit_keys={"francis", "a", "b"},
            xy={"francis": (220, 240, 1), "a": (400, 400, 1), "b": (600, 400, 1)},
        )

    def project(self, now):
        self.motion.project(self.ctx, 1280, 900, self.frame, (24, -11), signals._point, RUNNING, now)

    def start(self):
        self.motion.sample(IDLE, 9.95)
        self.assertEqual(self.motion.sample(RUNNING, 10)[0][-1], 1)

    def test_initial_baseline_gap_and_recovered_connection_do_not_replay(self):
        self.assertEqual(self.motion.sample(RUNNING, 10)[0][-1], 0)
        self.motion.sample(IDLE, 10.1)
        self.assertEqual(self.motion.sample(RUNNING, 19)[0][-1], 0)
        self.motion.sample(((), (), True), 19.1)
        self.assertEqual(self.motion.sample(RUNNING, 19.2)[0][-1], 0)
        self.assertFalse(self.motion.moving(19.2))

    def test_smooth_handoff_without_restarting_after_repaint_or_update(self):
        self.start()
        with patch.object(graph, "_rim") as rim, patch.object(graph, "_glint") as glint:
            self.project(10.36)
            # The center of the actual cubic wire is offset 24 pixels from its chord.
            x, y = glint.call_args.args[1]
            self.assertAlmostEqual(x, 524)
            self.assertAlmostEqual(y, 413)
            self.assertEqual(rim.call_args.args[1], (244, 229))
            angle = rim.call_args.args[2]
            self.motion.draw(self.ctx, 108, 108, RUNNING, 10.54)
            self.assertEqual(rim.call_args.args[1:3], ((54, 54), angle))
            self.assertAlmostEqual(rim.call_args.args[-1], 0.25)
            self.assertEqual(self.motion.sample(RUNNING, 11)[0][-1], 0)
            self.project(11)
            glint.assert_called_once()
        self.assertFalse(self.motion.moving(11))
        changed = ((replace(CALL, detail="Local · Qwen"),), (), False)
        self.assertEqual(self.motion.sample(changed, 11.1)[0][-1], 1)
        self.assertFalse(self.motion.sample(IDLE, 11.2))
        self.assertFalse(self.motion.moving(11.2))

    def test_projection_respects_presented_membership_pan_and_viewport(self):
        self.start()
        with patch.object(graph, "_glint") as glint:
            self.frame["hit_keys"].remove("b")
            self.project(10.15)
            self.frame["hit_keys"].add("b")
            self.frame["xy"]["a"] = (-70, 295, 1)
            self.project(10.22)
            glint.assert_not_called()
            self.assertIsNone(self.motion._viewport)
        for kind in ("branch", "capability", "signal"):
            self.assertEqual(graph._position((0, 1), (10, 4), kind, 0), (0, 1))
            self.assertEqual(graph._position((0, 1), (10, 4), kind, 1), (10, 4))

    def test_reduced_motion_preserves_static_information(self):
        with patch.dict(graph.os.environ, FRANCIS_REDUCED_MOTION="1"):
            self.motion = graph.Motion()
        self.motion.sample(IDLE, 9.95)
        self.assertEqual(self.motion.sample(RUNNING, 10)[0][-1], 0)
        self.project(10.1)
        self.ctx.save.assert_not_called()
        self.motion.draw(self.ctx, 108, 108, RUNNING, 10.2)
        self.ctx.arc.assert_called_once()
        self.assertFalse(self.motion.moving(10.2))

    def test_paused_map_gets_one_timer_and_final_clear_without_an_idle_loop(self):
        self.start()
        self.project(10.1)
        win = Mock()
        win.get_title.return_value = "Francis Orb — Linux Overlay"
        win.get_allocated_width.return_value = 1280
        win.get_allocated_height.return_value = 900
        win.get_mapped.return_value = True
        glib, gtk = Mock(), Mock()
        gtk.Window.list_toplevels.return_value = [win]
        clock = self.enterContext(patch.object(graph.time, "monotonic", return_value=10.2))
        self.enterContext(patch.dict(sys.modules, {"gi.repository.Gtk": gtk, "gi.repository.GLib": glib}))
        self.motion.watch()
        self.motion.watch()
        glib.timeout_add.assert_called_once()
        tick = glib.timeout_add.call_args.args[1]
        self.assertTrue(tick())
        clock.return_value = 10.9
        self.assertFalse(tick())
        self.assertEqual(win.queue_draw_area.call_count, 2)
        win.get_mapped.return_value = False
        self.assertFalse(tick())
        self.assertEqual(win.queue_draw_area.call_count, 2)

    def test_compact_view_ends_the_map_timer_but_keeps_the_call(self):
        self.start()
        self.project(10.1)
        win, glib = Mock(), Mock()
        win.get_allocated_width.return_value = 1280
        win.get_allocated_height.return_value = 900
        with patch.dict(sys.modules, {"gi.repository.GLib": glib}):
            self.motion.watch(win)
        self.motion.draw(self.ctx, 108, 108, RUNNING, 10.2)
        self.assertFalse(glib.timeout_add.call_args.args[1]())
        self.assertTrue(self.motion.moving(10.2))
        win.queue_draw_area.assert_not_called()


if __name__ == "__main__":
    unittest.main()
