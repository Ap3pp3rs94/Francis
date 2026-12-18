"""Exercise the rolling Orb inspector with real local events and a synthetic drawing surface."""

import builtins
from contextlib import ExitStack
import gc
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_live_panel as panel  # noqa: E402

activity = panel.activity
RECT = (107, 52, 333.25, 222.5)


def tile(width=339, height=228, origin=(2, 2)):
    c = Mock()
    c.text_extents.side_effect = lambda text: SimpleNamespace(x_advance=len(text) * 7)
    surface = c.get_target.return_value
    surface.get_width.return_value = width
    surface.get_height.return_value = height
    c.user_to_device.return_value = origin
    return c


class LivePanel(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.enterContext(patch.object(panel.time, "time", side_effect=lambda: 1_700_000_000 + self.now))
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.folder))
        self.enterContext(patch.object(panel.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(activity.time, "clock_gettime_ns", side_effect=lambda _: int(self.now * 1e9)))
        self.feed = panel.Feed()
        self.enterContext(patch.object(self.feed, "_clock_for_map"))
        self.enterContext(patch.object(self.feed, "_visible"))  # Sample synchronously without a desktop worker.

    def reply(self, delay, phase, engine=""):
        self.now += delay
        activity.emit("reply", phase, engine=engine)

    def test_phase_durations_follow_actual_engine_and_freeze_after_completion(self):
        self.reply(0, "reading")
        self.reply(0.5, "preparing", "flash")
        self.reply(1, "thinking", "bolt")
        self.feed._refresh()
        self.now += 2
        items, active = self.feed._content()
        self.assertTrue(active)
        self.assertIn(("REPLY IN PROGRESS", "3.5s"), [(item.text, item.note) for item in items])
        steps = [item for item in items if item.kind == "step"]
        self.assertEqual([step.note for step in steps], ["0.5s", "1.0s", "2.0s"])
        self.assertIn("Flash", steps[1].text)
        self.assertIn("Bolt", steps[2].text)

        self.reply(0.5, "answering", "bolt")
        self.reply(0.5, "complete", "bolt")
        self.feed._refresh()
        self.now += 1
        items, active = self.feed._content()
        self.assertFalse(active)
        self.assertIn(("LAST REPLY", "4.5s"), [(item.text, item.note) for item in items])
        self.assertEqual([i.note for i in items if i.kind == "step"], ["0.5s", "1.0s", "2.5s", "0.5s", ""])
        # A later local status shortcut leaves the last model run visible.
        self.reply(1, "reading")
        self.reply(0.1, "complete")
        self.feed._refresh()
        self.assertEqual(
            [i for i in self.feed._content()[0] if i.kind == "step"], [i for i in items if i.kind == "step"]
        )

    def test_cached_inspector_repaints_without_reopening_or_disk_reads(self):
        self.reply(0, "thinking", "qwen")
        detail = (*self.feed.inspect(), 21)
        self.assertIsInstance(detail[1], panel.ActivityRows)
        self.assertIn("Thinking", str(detail))
        ui, c = Mock(), tile()
        with patch.object(panel, "_raster", wraps=panel._raster) as raster:
            self.assertTrue(self.feed.inspector(c, RECT, detail, ui))
            self.assertTrue(raster.call_args.args[-1])
            self.reply(1, "complete", "qwen")
            activity.emit("review", "revised", ref=8, focus="atom_access")
            self.feed._refresh()
            with ExitStack() as guards:
                for owner, name in (
                    (activity, "read"),
                    (activity, "trail"),
                    (activity.os, "open"),
                    (Path, "open"),
                    (builtins, "open"),
                ):
                    fail = AssertionError("Rendering should use the published sample")
                    guards.enter_context(patch.object(owner, name, side_effect=fail))
                self.feed.paint(Mock(), 1366, 768, ui)
                self.feed.paint(Mock(), 1366, 768, ui)
            self.assertEqual(raster.call_count, 2)
            target, _, rect, items, scroll, active = raster.call_args.args
            self.assertIs(target, c)
            self.assertEqual((rect, scroll, active), (RECT, 21, False))
            self.assertIn("LAST REPLY", str(items))
            self.assertIn("REVIEW #8", str(items))
            self.assertNotIn("REPLY IN PROGRESS", str(items))
            c.set_operator.assert_called_once_with(0)

    def test_title_is_not_authority_and_only_translated_private_tile_is_retained(self):
        detail = self.feed.inspect()
        impostor = (panel.TITLE, list(detail[1]))
        with patch.object(panel, "_raster") as raster:
            for context in (tile(width=1920), tile(height=1080), tile(origin=(0, 0))):
                self.assertTrue(self.feed.inspector(context, RECT, detail, Mock()))
                self.assertIsNone(self.feed._cache)
                context.set_operator.assert_not_called()
            self.assertTrue(self.feed.inspector(tile(), RECT, detail, Mock()))
            self.assertIsNotNone(self.feed._cache)
            raster.reset_mock()
            self.assertFalse(self.feed.inspector(tile(), RECT, impostor, Mock()))
            self.assertIsNone(self.feed._cache)
            self.assertIsNone(self.feed.limit(RECT, impostor, None, None))
            raster.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_scroll_bounds_use_current_content_and_wrapped_layout(self):
        detail = self.feed.inspect()
        cairo, ui = Mock(), Mock()
        cairo.Context.return_value.text_extents.side_effect = lambda text: SimpleNamespace(x_advance=len(text) * 7)
        self.assertEqual(self.feed.limit(RECT, detail, cairo, ui), 0)
        for phase in ("reading", "choosing", "preparing", "thinking", "using_tool", "answering"):
            self.reply(0.5, phase, "qwen")
        activity.emit("review", "checked", ref=7, focus="atom_cohort")
        self.feed._refresh()
        narrow = self.feed.limit(RECT, detail, cairo, ui)
        wide = self.feed.limit((0, 0, 750, RECT[3]), detail, cairo, ui)
        self.assertGreater(narrow, wide)
        self.assertGreater(wide, 0)

    def test_topic_caveat_is_separate_from_suggested_check_pause_and_forget(self):
        activity.emit("review", "saved", ref=17, focus="atom_access")
        self.feed._refresh()
        items, _ = self.feed._content()
        uncertainty, suggestion = panel.CHECKS["atom_access"]
        self.assertIn("open", uncertainty)
        self.assertIn(uncertainty, [i.text for i in items if i.kind == "body"])
        self.assertTrue(any(i.kind == "hint" and suggestion in i.text for i in items))
        self.assertIn("/judgment show 17", str(items))
        self.assertNotIn("confirmed", str(items).lower())
        self.now += 1
        activity.emit("review", "paused")
        self.feed._refresh()
        paused = str(self.feed._content())
        self.assertIn("REVIEW PAUSED", paused)
        self.assertNotIn(suggestion, paused)
        self.assertNotIn("/judgment show 17", paused)
        self.assertTrue(activity.clear("review", "prediction"))
        self.feed._refresh()
        self.assertNotIn("#17", str(self.feed._content()))
        self.assertNotIn("ATOM", str(self.feed._content()))

    def test_stale_and_dead_writer_do_not_advertise_live_work(self):
        self.reply(0, "thinking", "flash")
        self.feed._refresh()
        self.assertTrue(self.feed._content()[1])
        self.now += panel.strip.STALE + 1
        items, active = self.feed._content()
        self.assertFalse(active)
        self.assertNotIn("Flash", str(items))
        self.assertIn("fresh reading", str(items))
        with patch.object(activity, "_started", return_value=None):
            self.feed._refresh()
        items, active = self.feed._content()
        self.assertFalse(active)
        self.assertNotIn("Flash", str(items))
        self.assertNotIn("IN PROGRESS", str(items))

    def test_crossed_samples_cannot_mix_engines_or_show_a_premature_completion(self):
        trail = activity.trail
        for phase in ("thinking", "answering", "complete"):
            with self.subTest(phase=phase):
                self.assertTrue(activity.clear("reply"))
                self.reply(1, "thinking", "qwen")

                def crossed_read():
                    self.reply(0.1, phase, "qwen" if phase == "answering" else "bolt")
                    return trail()

                with patch.object(activity, "trail", side_effect=crossed_read):
                    self.feed._refresh()
                items, _ = self.feed._content()
                self.assertNotIn("Bolt", str(items))
                self.assertFalse(any(item.kind == "step" for item in items))

    def test_late_sampler_cannot_publish_an_old_live_view(self):
        self.reply(0, "challenging", "qwen")
        trail = activity.trail

        def delayed():
            old = trail()
            self.reply(1, "complete", "qwen")
            with patch.object(activity, "trail", trail):
                self.feed._refresh()
            return old

        with patch.object(activity, "trail", side_effect=delayed):
            self.feed._refresh()
        items, active = self.feed._content()
        self.assertFalse(active)
        self.assertIn("LAST REPLY", str(items))
        self.assertNotIn("IN PROGRESS", str(items))

    def test_untrusted_display_text_is_never_used_as_a_title_or_suggestion(self):
        activity.emit("review", "checked", ref=7, focus="atom_repeat")
        self.reply(0, "thinking", "flash")
        for file in ("review.json", "reply-trail.json"):
            path = self.folder / file
            data = json.loads(path.read_text())
            data[-1][0][0] = "PRIVATE arbitrary text"
            path.write_text(json.dumps(data))
        title, rows = self.feed.inspect()
        self.assertEqual(title, panel.TITLE)
        self.assertNotIn("PRIVATE", str(rows))
        self.assertNotIn("/judgment show 7", str(rows))
        self.assertIn("Flash", str(rows))


class PanelClock(unittest.TestCase):
    """Run registered callbacks by hand, without GTK, a daemon or a wall-clock wait."""

    def setUp(self):
        self.now = 100.0
        self.enterContext(patch.object(panel.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(panel.time, "time", side_effect=lambda: 1_700_000_000 + self.now))
        self.enterContext(patch.object(activity.time, "clock_gettime_ns", side_effect=lambda _: int(self.now * 1e9)))
        self.enterContext(patch.object(activity, "ROOT", Path(self.enterContext(TemporaryDirectory())) / "activity"))
        self.enterContext(patch.object(panel.Feed, "_visible"))
        self.overlay = Mock()
        self.overlay.get_title.return_value = "Francis Orb — Linux Overlay"
        self.overlay.get_mapped.return_value = True
        self.overlay.get_allocated_width.return_value = 1680
        self.overlay.get_allocated_height.return_value = 1050
        self.windows = Mock(return_value=[self.overlay])
        self.timeout = Mock(return_value=1)
        modules = {
            "gi.repository.Gtk": SimpleNamespace(Window=SimpleNamespace(list_toplevels=self.windows)),
            "gi.repository.GLib": SimpleNamespace(timeout_add=self.timeout),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.feed = panel.Feed()
        self.feed._refresh()

    def start(self):
        self.feed.paint(Mock(), 1680, 1050, Mock())
        interval, callback = self.timeout.call_args.args
        self.assertEqual(interval, 250)
        return callback

    def test_schedule_once_on_main_thread_for_matching_visible_overlay_only(self):
        with patch.object(panel.threading, "current_thread", return_value=object()):
            self.feed._clock_for_map(1680, 1050)
        self.windows.assert_not_called()
        self.feed._clock_for_map(200, 200)
        self.windows.assert_not_called()
        self.feed._clock_for_map(1366, 768)
        self.overlay.get_mapped.return_value = False
        self.feed._clock_for_map(1680, 1050)
        self.overlay.get_mapped.return_value = True
        self.overlay.get_title.return_value = "Another window"
        self.feed._clock_for_map(1680, 1050)
        self.timeout.assert_not_called()
        self.overlay.get_title.return_value = "Francis Orb — Linux Overlay"
        self.start()
        self.start()
        self.timeout.assert_called_once()

    def test_idle_pulses_skip_damage_then_redraw_only_changed_regions(self):
        pulse = self.start()
        rect = (107, 52, 334, 223)
        self.assertTrue(self.feed.inspector(tile(), rect, self.feed.inspect(), Mock()))
        self.assertTrue(pulse())
        damage = self.overlay.queue_draw_area
        damage.reset_mock()
        self.now += 0.25
        self.feed._refresh()
        self.assertTrue(pulse())
        damage.assert_not_called()
        activity.emit("reply", "thinking", engine="qwen")
        self.feed._refresh()
        with patch.object(activity, "read", side_effect=AssertionError("No reads on the GTK timer")):
            self.assertTrue(pulse())
        self.assertCountEqual([call.args for call in damage.call_args_list], [panel.activity_rect(1680, 1050), rect])
        self.feed.paint(Mock(), 1680, 1050, Mock())
        damage.reset_mock()
        self.now += 0.25  # Only the inspector's fractional elapsed time changed.
        self.assertTrue(pulse())
        damage.assert_called_once_with(*rect)
        self.overlay.queue_draw.assert_not_called()

    def test_unmapping_or_returning_to_the_compact_orb_stops_callbacks_and_allows_reopen(self):
        pulse = self.start()
        self.assertTrue(self.feed.inspector(tile(), RECT, self.feed.inspect(), Mock()))
        self.overlay.get_mapped.return_value = False
        self.assertFalse(pulse())
        self.assertIsNone(self.feed._cache)
        self.overlay.get_mapped.return_value = True
        pulse = self.start()
        self.assertEqual(self.timeout.call_count, 2)
        self.overlay.get_allocated_width.return_value = 96
        self.overlay.get_allocated_height.return_value = 96
        self.assertFalse(pulse())
        self.overlay.queue_draw_area.assert_not_called()

    def test_callback_does_not_keep_replaced_feed_alive(self):
        pulse = self.start()
        previous = weakref.ref(self.feed)
        self.feed = panel.Feed()
        gc.collect()
        self.assertIsNone(previous())
        self.assertFalse(pulse())
        self.overlay.queue_draw_area.assert_not_called()
        self.assertTrue(self.start()())


if __name__ == "__main__":
    unittest.main(verbosity=2)
