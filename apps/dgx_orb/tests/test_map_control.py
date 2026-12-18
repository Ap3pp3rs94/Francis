"""Exercise optional Map activity clicks in a synthetic shell, without GTK."""

from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "map"))
import attach_control


HOST = """def serve():
    def extra_controls():
        buttons = toolbar
        controls = {"close": close}
        if field["immersive"]:
            visible = {"back": back}
            return visible
        return controls

    def paint_extras():
        controls=extra_controls()
        return dict(controls)

    def handle_extra_control(name):
        if name=="inspect":
            return "original inspector"
        return name

    def find_on_map(node):
        select(node)
        field.update(selected=node.key, detail="pending")

    return extra_controls, paint_extras, handle_extra_control
"""

BOX = (730, 74, 502, 36)


class ClickControl(unittest.TestCase):
    def setUp(self):
        self.field = dict(cap_mode=False, immersive=False, selected=None, detail=None)
        self.host = Mock()
        self.host.get_allocated_width.return_value = 1680
        self.host.get_allocated_height.return_value = 1050
        self.module = SimpleNamespace(
            activity_rect=Mock(return_value=BOX),
            zoom_rect=lambda w, h: (w // 2 - 118, h - 68, 236, 42),
            inspector_rect=lambda w, h: (w - 386, 250, 362, 360),
        )
        self.node = SimpleNamespace(key="francis-activity")
        self.scene = dict(nodes=[SimpleNamespace(key="other"), self.node])
        self.current = Mock(return_value=True)
        self.select = Mock()
        self.regions = Mock()
        env = dict(
            toolbar=dict.fromkeys(("lens", "attention", "cap", "target"), (60, 18, 140, 38)),
            field=self.field,
            close=(1610, 22, 40, 38),
            back=(30, 22, 166, 38),
            window=self.host,
            renderer=SimpleNamespace(module=self.module),
            shown_scene=self.scene,
            current_map_shown=self.current,
            select=self.select,
            apply_click_through=self.regions,
        )
        exec(attach_control.integrate(HOST), env)
        self.controls, self.paint, self.action = env["serve"]()

    def test_strip_is_a_hit_target_in_both_views_but_never_a_second_button(self):
        for immersive, other in ((False, "close"), (True, "back")):
            self.field["immersive"] = immersive
            controls = self.controls()
            self.assertEqual(controls.pop("activity"), BOX)
            self.assertEqual(controls, self.paint())
            self.assertEqual(set(controls), {other})
        self.assertEqual(self.action("inspect"), "original inspector")
        self.assertEqual(self.action("close"), "close")

    def test_open_shown_node_and_cancel_selection_on_second_click(self):
        self.assertTrue(self.action("activity"))
        self.select.assert_called_once_with(self.node)
        self.assertEqual(self.field["detail"], "pending")
        self.assertTrue(self.action("activity"))
        self.assertIsNone(self.field["selected"])
        self.assertIsNone(self.field["detail"])
        self.regions.assert_called_once()
        self.host.queue_draw.assert_called_once()
        self.select.assert_called_once()

    def test_inactive_or_ambiguous_frame_does_nothing(self):
        self.current.return_value = False
        self.action("activity")
        self.current.return_value = True
        for nodes in ([], [self.node, self.node]):
            self.scene["nodes"] = nodes
            self.action("activity")
        self.scene["nodes"] = [self.node]
        self.field["cap_mode"] = True
        self.assertNotIn("activity", self.controls())
        self.action("activity")
        self.select.assert_not_called()

    def test_existing_controls_and_small_or_older_renderers_keep_their_regions(self):
        self.field["detail"] = "open inspector"
        for box in (
            None,
            (10, 10, 0, 36),
            (1670, 74, 200, 36),
            (1610, 22, 40, 38),
            (60, 18, 140, 38),
            self.module.zoom_rect(1680, 1050),
            self.module.inspector_rect(1680, 1050),
        ):
            self.module.activity_rect.return_value = box
            self.assertNotIn("activity", self.controls())
        del self.module.activity_rect
        self.assertNotIn("activity", self.controls())


class GuardedStaging(unittest.TestCase):
    def test_reject_duplicate_modified_or_missing_hooks(self):
        for source in (
            attach_control.integrate(HOST),
            HOST.replace("return visible", "return alternate"),
            HOST.replace("def find_on_map", "def other"),
            HOST.replace("    def paint_extras", "    def paint_extras(): pass\n    def paint_extras"),
            HOST.replace("return controls", "return controls\n        return controls", 1),
            HOST.replace('if name=="inspect":', 'if name=="other":'),
        ):
            with self.assertRaises(ValueError):
                attach_control.integrate(source)

    def test_only_new_private_file_and_no_source_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "linux_orb_galaxy.py"
            text = HOST + "\nraise RuntimeError('Host must never execute during staging')\n"
            source.write_text(text)
            out = Path(tmp) / "preview"
            alias = Path(tmp) / "link.py"
            alias.symlink_to(source)
            with self.assertRaises(OSError):
                attach_control.stage(alias, out)
            self.assertFalse(out.exists())
            attach_control.stage(source, out)
            (patched,) = out.iterdir()
            self.assertEqual(source.read_text(), text)
            self.assertEqual(patched.name, source.name)
            self.assertEqual(patched.read_text(), attach_control.integrate(text))
            self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(patched.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                attach_control.stage(source, out)


if __name__ == "__main__":
    unittest.main()
