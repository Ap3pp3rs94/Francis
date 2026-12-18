"""Exercise the activity inspector against temporary samples and a synthetic map tile."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_work_map as work  # noqa: E402

activity = work.panel.activity
KEYS = work.lanes.KEYS
RECT = (107, 52, 336, 245)


def tile(width=341, height=250, origin=(2, 2)):
    c = Mock()
    c.text_extents.side_effect = lambda text: SimpleNamespace(x_advance=len(text) * 7)
    c.get_target.return_value.get_width.return_value = width
    c.get_target.return_value.get_height.return_value = height
    c.user_to_device.return_value = origin
    return c


class WorkMap(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "activity"
        self.enterContext(patch.object(activity, "ROOT", self.folder))
        self.enterContext(patch.object(work.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(work.time, "time", side_effect=lambda: 1_700_000_000 + self.now))
        self.enterContext(patch.object(activity.time, "clock_gettime_ns", side_effect=lambda _: int(self.now * 1e9)))
        self.feed = work.Feed()
        self.enterContext(patch.object(self.feed, "_clock_for_map"))
        self.enterContext(patch.object(self.feed, "_visible"))
        self.ui = Mock(MINT=(0.1, 0.9, 0.7), SILVER=(0.5, 0.6, 0.7), MIST=(0.8, 0.9, 1), ROSE=(1, 0.4, 0.5))
        self.c = tile()

    def test_tab_targets_follow_painted_labels_and_selected_tab_returns_to_overview(self):
        overview = self.feed.inspect()
        self.assertIsNone(overview[1].lane)
        self.assertTrue(self.feed.inspector(self.c, RECT, overview, self.ui))
        tabs = work.tabs(RECT)
        self.assertEqual(list(tabs), list(KEYS))
        labels = {args[3]: args[1:3] for args, _ in self.ui.label.call_args_list}
        x, y, w, _ = RECT
        left = x + 12
        for lane, (a, b, width, height) in tabs.items():
            self.assertEqual(a, left)
            left += width
            self.assertEqual(work.target(RECT, overview, a, b), KEYS[lane])
            self.assertIsNone(work.target(RECT, overview, a, b + height))
            point = labels[work.TABS[lane]]
            self.assertEqual(work.target(RECT, overview, *point), KEYS[lane])
            focused = self.feed.inspect(KEYS[lane])
            self.assertEqual(focused[0], work.lanes.TITLES[lane])
            self.assertEqual(work.target(RECT, focused, *point), work.KEY)
            self.assertEqual(work.target(RECT, focused, x + 38, y + 26), work.KEY)
        self.assertEqual(left, x + w - 12)
        for point in ((left, b), (x + 38, y + 26), (x + w - 24, y + 28), (x, y)):
            self.assertIsNone(work.target(RECT, overview, *point))
        self.assertFalse(self.folder.exists())

    def test_exact_shared_edge_goes_to_the_tab_on_the_right(self):
        overview = self.feed.inspect()
        rect = (12, 52, 338, 245)
        # The 314 px inner width does not divide evenly into six tabs. The
        # midpoint is exactly x=181 and belongs to Review, not Reflection.
        self.assertEqual(work.target(rect, overview, 180, 93), KEYS["model"])
        self.assertEqual(work.target(rect, overview, 181, 93), KEYS["review"])
        for width in (333.25, 334, 376):
            rect = (107, 52, width, 245)
            for lane, (a, b, _, _) in work.tabs(rect).items():
                self.assertEqual(work.target(rect, overview, a, b), KEYS[lane])

    def test_compact_header_hides_tabs_but_keeps_back_button(self):
        detail = self.feed.inspect(KEYS["business"])
        rect = (*RECT[:3], 184)
        self.assertEqual(work.tabs(rect), {})
        self.assertEqual(len(work.tabs((*rect[:3], 185))), 6)
        self.assertIsNone(work.target(rect, detail, RECT[0] + 20, RECT[1] + 55))
        self.assertEqual(work.target(rect, detail, RECT[0] + 20, RECT[1] + 10), work.KEY)
        self.feed.inspector(self.c, rect, detail, self.ui)
        labels = {args[3] for args, _ in self.ui.label.call_args_list}
        self.assertEqual(set(work.TABS.values()) & labels, {"Business"})

    def test_late_lookup_and_scroll_measurement_cannot_steal_the_visible_lane(self):
        activity.emit("reply", "thinking", engine="qwen")
        activity.emit("review", "comparing", focus="atom_repeat")
        self.feed.inspector(self.c, RECT, self.feed.inspect(KEYS["reply"]), self.ui)
        review = (*self.feed.inspect(KEYS["review"]), 19)
        self.assertEqual(self.feed._content()[0].lane, "reply")
        self.feed.inspector(self.c, RECT, review, self.ui)
        late = self.feed.inspect(KEYS["reply"])
        cairo = Mock()
        cairo.Context.return_value = tile()
        self.assertGreaterEqual(self.feed.limit(RECT, late, cairo, self.ui), 0)
        self.now += 1
        activity.emit("reply", "complete", engine="qwen")
        activity.emit("review", "revised", ref=43, focus="baseline")
        self.feed._refresh()
        with patch.object(work, "_draw", wraps=work._draw) as draw:
            self.feed.paint(Mock(), 1366, 768, self.ui)
            c, _, _, view, scroll, active = draw.call_args.args
            self.assertIs(c, self.c)
            self.assertEqual((view.lane, scroll, active, view.stages), ("review", 19, False, ()))
            self.assertIn("No active work", str(view.items))
            self.assertNotIn("#43", str(view.items))
            self.assertNotIn("Qwen", str(view.items))
        self.feed.inspector(self.c, RECT, late, self.ui)
        accepted = self.feed._content()[0]
        self.assertEqual(accepted.lane, "reply")
        self.assertNotIn("LAST REPLY", str(accepted.items))
        self.assertNotIn("#43", str(accepted.items))

    def test_foreign_detail_drops_cache_and_cannot_navigate_or_scroll(self):
        title, rows = self.feed.inspect()
        for c in (tile(width=1920), tile(height=1080), tile(origin=(0, 0))):
            self.assertTrue(self.feed.inspector(c, RECT, (title, rows), self.ui))
            self.assertIsNone(self.feed._cache)
        self.feed.inspector(self.c, RECT, (title, rows), self.ui)
        self.assertIsNotNone(self.feed._cache)
        for detail in ((title, list(rows)), (title, work.panel.ActivityRows(rows))):
            self.assertIsNone(work.target(RECT, detail, RECT[0] + 15, RECT[1] + 50))
            self.assertIsNone(self.feed.limit(RECT, detail, None, None))
            self.assertFalse(self.feed.inspector(self.c, RECT, detail, self.ui))
            self.assertIsNone(self.feed._cache)
        self.feed._repaint()
        self.c.set_operator.assert_not_called()

    def test_redraw_tracks_elapsed_time_then_clears_stale_and_forgotten_data(self):
        activity.emit("reply", "thinking", engine="flash")
        self.feed.inspector(self.c, RECT, self.feed.inspect(KEYS["reply"]), self.ui)
        with patch.object(work, "_draw", wraps=work._draw) as draw:
            self.now += 0.25
            with (
                patch.object(activity, "read", side_effect=AssertionError),
                patch.object(activity, "trail", side_effect=AssertionError),
            ):
                self.feed.paint(Mock(), 1366, 768, self.ui)
                self.feed.paint(Mock(), 1366, 768, self.ui)
                self.assertEqual(draw.call_count, 1)
                self.assertEqual(draw.call_args.args[3].stages, (("thinking", 0.25),))
                self.now += work.strip.STALE
                self.feed.paint(Mock(), 1366, 768, self.ui)
            view = draw.call_args.args[3]
            self.assertEqual(view.codes, ("STALE",) * 6)
            self.assertFalse(view.stages)
            self.assertNotIn("Flash", str(view.items))
            self.assertFalse(draw.call_args.args[-1])
            self.assertTrue(activity.clear("reply"))
            self.feed._refresh()
            self.feed.paint(Mock(), 1366, 768, self.ui)
            view = draw.call_args.args[3]
            self.assertEqual(view.codes, ("QUIET",) * 6)
            self.assertIn("No active work", str(view.items))
            self.assertNotIn("Flash", str(self.feed._cache[4]))
            self.assertEqual(self.c.set_operator.call_args_list, [call(0)] * 3)

    def test_tab_indicator_changes_even_when_focused_content_is_unchanged(self):
        detail = self.feed.inspect(KEYS["business"])
        self.feed.inspector(self.c, RECT, detail, self.ui)
        before, _ = self.feed._content()
        self.now += 1
        activity.emit("prediction", "missed", ref=5, focus="venture")
        activity.emit("reply", "thinking", engine="bolt")
        nodes = self.feed.nodes(lambda key, parent, title, detail, kind: (key, kind))
        self.assertEqual(dict(nodes)[KEYS["reply"]], "live")
        self.assertEqual(dict(nodes)[KEYS["prediction"]], "surface")
        after, active = self.feed._content()
        self.assertEqual(after.items, before.items)
        self.assertTrue(active)
        self.assertEqual(after.codes, ("LIVE", "QUIET", "QUIET", "QUIET", "QUIET", "QUIET"))
        with patch.object(work.graph, "_light") as light:
            self.feed._repaint()
            self.assertEqual([args[2] for args, _ in light.call_args_list], [work.graph.SEA])

    def test_proportional_chart_skips_instantaneous_steps_and_matches_stage_colors(self):
        stages = (("preparing", 0.5), ("using_tool", 0), ("thinking", 1.5), ("complete", 0))
        work._chart(self.c, self.ui, 12, 10, 200, stages)
        self.assertEqual(self.c.rectangle.call_args_list, [call(12, 10, 50, 6), call(62, 10, 150, 6)])
        self.assertEqual(self.ui.ink.call_args_list, [call(self.c, work.graph.SKY), call(self.c, work.graph.SEA)])
        self.c.reset_mock()
        work._chart(self.c, self.ui, 12, 10, 200, (("complete", 0),))
        self.c.rectangle.assert_not_called()

    def test_live_overlay_uses_presented_pose_and_clears_without_a_new_graph_snapshot(self):
        self.feed.overlay = True

        def node(key, parent, title, detail, kind):
            return SimpleNamespace(key=key, parent=parent, title=title, detail=detail, kind=kind, source=None)

        initial = self.feed.nodes(node)
        xy = {"francis": (620, 420, 1), work.KEY: (620, 295, 1), KEYS["reply"]: (432, 182, 1)}
        frame = dict(xy=xy, hit_keys=set(xy), key=(1, 2, 3, 4, KEYS["reply"]))
        self.feed._window_size = (1280, 800)
        window = Mock()
        window.get_allocated_width.return_value = 1280
        window.get_allocated_height.return_value = 800
        activity.emit("reply", "preparing", engine="flash")
        self.feed._refresh()
        with patch.object(work.graph, "draw", return_value=True) as paint:
            self.feed.present(self.c, 1280, 800, frame, (12, -15), None, self.ui, node)
            projected = paint.call_args.args
            self.assertEqual(projected[4][KEYS["reply"]], (444, 167, 1))
            self.assertEqual(projected[5], KEYS["reply"])
            self.assertIn("Flash", str(projected[3]))
            self.assertEqual(initial, self.feed.nodes(node))
            self.feed._pulse(window)
            window.queue_draw_area.reset_mock()
            self.feed._pulse(window)
            window.queue_draw_area.assert_not_called()
            activity.emit("reply", "complete", engine="flash")
            self.feed._refresh()
            self.feed._pulse(window)
            window.queue_draw_area.assert_any_call(*self.feed._area)
            self.feed.present(self.c, 1280, 800, frame, (12, -15), None, self.ui, node)
            self.assertNotIn("Flash", str(paint.call_args.args[3]))
            self.assertNotIn("Complete", str(paint.call_args.args[3]))
            self.assertEqual(self.feed._view(), ((), False))
            self.feed.present(self.c, 1280, 800, {}, (0, 0), None, self.ui, node)
            self.assertEqual(paint.call_count, 2)
            self.assertIsNone(self.feed._area)

    def test_wrapped_steps_keep_their_index_and_reserve_one_chart_in_scroll_bounds(self):
        for phase in ("reading", "preparing", "thinking", "using_tool", "answering"):
            activity.emit("reply", phase, engine="qwen")
            self.now += 1
        detail = self.feed.inspect(KEYS["reply"])
        view, _ = self.feed._details("reply")
        self.assertEqual(view.stages, self.feed._details(None)[0].stages)
        self.assertEqual(self.feed._details("model")[0].stages, ())
        rect = (107, 52, 210, 245)
        width = rect[2] - 44
        _, plain = work.panel._layout(self.c, self.ui, width, view.items)
        lines, total = work._layout(self.c, self.ui, width, view)
        self.assertEqual(total, plain + 14)
        steps = [line for line in lines if line[2].kind == "step"]
        self.assertGreater(len(steps), len(view.stages))
        self.assertEqual([line[-1] for line in steps if line[-2]], list(range(len(view.stages))))
        self.assertEqual([line[-1] for line in steps], sorted(line[-1] for line in steps))
        cairo = Mock()
        cairo.Context.return_value = tile()
        self.assertEqual(self.feed.limit(rect, detail, cairo, self.ui), total - (rect[3] - work._top(rect[3]) - 10))


if __name__ == "__main__":
    unittest.main(verbosity=2)
