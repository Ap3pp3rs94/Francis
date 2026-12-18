"""Exercise GTK renderer replacement and compact paints without a display or sampler."""

import gc
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
import weakref

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "map"))
import francis_compact_hook as hook  # noqa: E402


class CompactHook(unittest.TestCase):
    def setUp(self):
        self.idles = []
        self.windows = []
        self.win = Mock()
        self.win.get_title.return_value = "Francis Orb — Linux Overlay"
        self.win.get_mapped.return_value = True
        self.win.get_allocated_width.return_value = 108
        self.win.get_allocated_height.return_value = 108
        self.win.connect_after.side_effect = [1, 2]
        self.gtk = SimpleNamespace(Window=SimpleNamespace(list_toplevels=lambda: self.windows))
        self.glib = SimpleNamespace(idle_add=lambda fn, *args: self.idles.append((fn, args)))
        self.enterContext(patch.dict(sys.modules, {"gi.repository.Gtk": self.gtk, "gi.repository.GLib": self.glib}))
        self.enterContext(patch.object(hook, "_current", None))
        self.now = 10.0
        self.enterContext(patch.object(hook.time, "monotonic", lambda: self.now))
        self.feed, self.cr = Mock(), Mock()

    def flush(self):
        todo, self.idles = self.idles, []
        for fn, args in todo:
            self.assertIs(fn(*args), False)

    def attach(self):
        hook.enable(self.feed)
        self.win.connect_after.assert_not_called()
        self.windows.append(self.win)  # On startup the host creates this after enabling the renderer.
        self.flush()
        signal, draw = self.win.connect_after.call_args.args
        self.assertEqual(signal, "draw")
        return draw

    def test_paint_preserves_context_and_defers_worker_start_outside_draw(self):
        draw = self.attach()
        for _ in range(3):
            self.assertIs(draw(self.win, self.cr), False)
        self.assertEqual(self.feed.mock_calls, [call.compact(self.cr, 108, 108)] * 3)
        self.assertEqual(self.cr.mock_calls, [call.save(), call.restore()] * 3)
        self.assertEqual(len(self.idles), 1)
        self.flush()
        self.feed._visible.assert_called_once_with(10.0)
        self.now += 0.1
        draw(self.win, self.cr)
        self.assertFalse(self.idles)
        self.now += 1
        draw(self.win, self.cr)
        self.flush()
        self.assertEqual(self.feed._visible.call_count, 2)

    def test_unmapped_or_expanded_window_neither_paints_nor_renews(self):
        draw = self.attach()
        draw(self.win, self.cr)
        self.feed.reset_mock()
        self.win.get_allocated_height.return_value = 720
        self.flush()  # The map opened while an idle callback was pending.
        self.assertFalse(draw(self.win, self.cr))
        self.win.get_allocated_height.return_value = 108
        self.win.get_mapped.return_value = False
        self.assertFalse(draw(self.win, self.cr))
        self.assertFalse(self.feed.mock_calls)
        self.assertFalse(self.idles)

    def test_hot_replacement_retires_old_draw_and_queued_refresh(self):
        old = self.attach()
        old(self.win, self.cr)
        replacement = Mock()
        hook.enable(replacement)
        self.flush()
        self.win.disconnect.assert_called_once_with(1)
        old(self.win, self.cr)
        self.feed.compact.assert_called_once()
        self.feed._visible.assert_not_called()
        self.win.connect_after.call_args.args[1](self.win, self.cr)
        replacement.compact.assert_called_once_with(self.cr, 108, 108)

    def test_only_latest_renderer_attaches_even_when_startup_is_pending(self):
        self.windows.append(self.win)
        other = Mock()
        hook.enable(other)
        hook.enable(self.feed)
        self.flush()
        self.win.connect_after.assert_called_once()
        self.win.connect_after.call_args.args[1](self.win, self.cr)
        self.feed.compact.assert_called_once()
        self.assertFalse(other.mock_calls)

    def test_rollback_releases_feed_and_disconnects_on_gtk_idle(self):
        draw = self.attach()
        ref = weakref.ref(self.feed)
        del self.feed
        gc.collect()
        self.assertIsNone(ref())
        self.assertIs(draw(self.win, self.cr), False)
        self.win.disconnect.assert_not_called()
        self.flush()
        self.win.disconnect.assert_called_once_with(1)
        self.assertIsNone(hook._current)

    def test_older_feed_without_compact_painter_detaches_previous_hook(self):
        draw = self.attach()
        hook.enable(SimpleNamespace())
        self.assertIs(draw(self.win, self.cr), False)
        self.win.disconnect.assert_called_once_with(1)
        self.assertFalse(self.idles)
        self.assertFalse(self.feed.mock_calls)

    def test_no_gtk_or_ambiguous_overlay_is_a_no_op(self):
        with patch.dict(sys.modules, {"gi.repository.Gtk": None}):
            hook.enable(self.feed)
        self.assertFalse(self.idles)
        other = Mock()
        other.get_title.return_value = "Other window"
        self.windows.append(other)
        hook.enable(self.feed)
        self.flush()
        other.connect_after.assert_not_called()
        other.get_title.return_value = self.win.get_title()
        self.windows.append(self.win)
        hook.enable(self.feed)
        self.flush()
        other.connect_after.assert_not_called()
        self.win.connect_after.assert_not_called()


if __name__ == "__main__":
    unittest.main()
