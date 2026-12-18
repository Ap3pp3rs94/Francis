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
    renderer = FieldReloader(ROOT / "activity_field.py")

    def poll():
        if renderer.check:
            full_redraw=renderer.refresh()
            return full_redraw

    def draw(cr,w,h,frame,drawn_shift,opening=False):
        if field["open"]:
            if opening:
                if not any(drawn_shift):
                    hive.paint(cr,extra_controls(),field,frame,(0,0))
                    return
            hive.paint(cr,extra_controls(),field,frame,drawn_shift)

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

    def click(e):
        if e.button != 1 or not current_map_shown():
            return False
        w, h = window.get_allocated_width(), window.get_allocated_height()
        if field["detail"]:
            x, y, ww, hh = renderer.module.inspector_rect(w, h)
            if e.x == x + ww - 24 and e.y == y + 20:
                field["detail"] = None
                return True
            if hasattr(renderer.module,"inspector_scroll_limit") and x<=e.x<=x+ww and y<=e.y<=y+hh:
                return True
        return "map"

    return extra_controls, paint_extras, handle_extra_control, click, poll, draw
"""

BOX = (730, 74, 502, 36)


class ClickControl(unittest.TestCase):
    def setUp(self):
        self.field = dict(open=True, cap_mode=False, immersive=False, selected=None, detail=None)
        self.host = Mock()
        self.host.get_allocated_width.return_value = 1680
        self.host.get_allocated_height.return_value = 1050
        self.module = SimpleNamespace(
            live_activity=Mock(),
            enable_live_overlay=Mock(),
            activity_rect=Mock(return_value=BOX),
            zoom_rect=lambda w, h: (w // 2 - 118, h - 68, 236, 42),
            inspector_rect=lambda w, h: (w - 386, 250, 362, 360),
            inspector_scroll_limit=Mock(),
        )
        self.node = SimpleNamespace(key="francis-activity")
        self.scene = dict(nodes=[SimpleNamespace(key="other"), self.node])
        self.current = Mock(return_value=True)
        self.select = Mock()
        self.regions = Mock()
        self.renderer = SimpleNamespace(module=self.module, check=True, refresh=Mock(return_value=False))
        self.hive = Mock()
        env = dict(
            toolbar=dict.fromkeys(("lens", "attention", "cap", "target"), (60, 18, 140, 38)),
            field=self.field,
            close=(1610, 22, 40, 38),
            back=(30, 22, 166, 38),
            window=self.host,
            FieldReloader=Mock(return_value=self.renderer),
            ROOT=Path("synthetic"),
            hive=self.hive,
            shown_scene=self.scene,
            current_map_shown=self.current,
            select=self.select,
            apply_click_through=self.regions,
        )
        exec(attach_control.integrate(HOST), env)
        self.serve = env["serve"]
        self.controls, self.paint, self.action, self.click, self.poll, self.draw = self.serve()

    def test_overlay_enabled_at_load_and_only_on_successful_renderer_change(self):
        self.module.enable_live_overlay.assert_called_once_with()
        self.assertFalse(self.poll())
        self.module.enable_live_overlay.assert_called_once_with()
        updated = SimpleNamespace(enable_live_overlay=Mock(), live_activity=Mock())

        def refresh():
            self.renderer.module = updated
            return True

        self.renderer.refresh.side_effect = refresh
        self.assertTrue(self.poll())
        updated.enable_live_overlay.assert_called_once_with()
        self.module.enable_live_overlay.assert_called_once_with()
        self.draw(None, 920, 720, self.scene, (5, 8))
        updated.live_activity.assert_called_once_with(None, 920, 720, self.scene, (5, 8), None)
        self.module.live_activity.assert_not_called()

    def test_overlay_immediately_precedes_hive_for_both_presented_frames(self):
        sequence = Mock()
        sequence.attach_mock(self.module.live_activity, "overlay")
        sequence.attach_mock(self.hive.paint, "hive")
        cr = object()
        for opening, shift in ((True, (0, 0)), (False, (18, -4))):
            frame = dict(self.scene)
            self.field["selected"] = self.node.key if opening else "other"
            self.draw(cr, 1680, 1050, frame, shift, opening)
            self.assertEqual([op[0] for op in sequence.mock_calls], ["overlay", "hive"])
            self.module.live_activity.assert_called_once_with(cr, 1680, 1050, frame, shift, self.field["selected"])
            self.assertIs(self.module.live_activity.call_args.args[3], frame)
            self.assertIs(self.hive.paint.call_args.args[3], frame)
            self.assertEqual(self.hive.paint.call_args.args[4], shift)
            sequence.reset_mock()

    def test_overlay_skips_capabilities_during_both_sides_of_a_transition(self):
        self.field["cap_mode"] = True
        self.draw(None, 900, 600, self.scene, (0, 0), True)
        self.field["cap_mode"] = False
        self.draw(None, 900, 600, {"cap_mode": True}, (12, 0))
        self.draw(None, 900, 600, {"key": (None,) * 7 + (True,)}, (0, 0))
        self.module.live_activity.assert_not_called()
        self.assertEqual(self.hive.paint.call_count, 3)

    def test_older_renderer_keeps_its_existing_paint_path(self):
        for old in (
            SimpleNamespace(),
            SimpleNamespace(enable_live_overlay=Mock(), live_activity=None),
        ):
            self.renderer.module = old
            *_, poll, draw = self.serve()
            self.renderer.refresh.return_value = True
            self.assertTrue(poll())
            draw(None, 900, 600, self.scene, (0, 0))
            if hasattr(old, "enable_live_overlay"):
                old.enable_live_overlay.assert_not_called()
        self.assertEqual(self.hive.paint.call_count, 2)

    def open_inspector(self):
        self.field.update(selected=self.node.key, detail=("Activity", ["events"], 22))
        self.module.activity_target = Mock()
        self.scene["hit_keys"] = {n.key for n in self.scene["nodes"]}
        return SimpleNamespace(button=1, x=1360, y=312)

    def test_tabs_resolve_six_lanes_and_overview_from_shown_frame(self):
        lanes = ("reply", "model", "warmup", "review", "prediction", "business")
        nodes = [SimpleNamespace(key="francis-activity-lane-" + lane) for lane in lanes]
        self.scene["nodes"].extend(nodes)
        event = self.open_inspector()
        for node in [*nodes, self.node]:
            self.field["detail"] = detail = ("Activity", ["events"], 22)
            self.module.activity_target.return_value = node.key
            self.assertTrue(self.click(event))
            self.module.activity_target.assert_called_with(1680, 1050, detail, event.x, event.y)
            self.select.assert_called_once_with(node)
            self.assertEqual(self.field["selected"], node.key)
            self.select.reset_mock()

    def test_tabs_ignore_invalid_ambiguous_fading_and_repeated_targets(self):
        lane = SimpleNamespace(key="francis-activity-lane-review")
        unknown = SimpleNamespace(key="francis-activity-lane-external")
        self.scene["nodes"].extend([lane, lane, unknown])
        event = self.open_inspector()
        for key in (
            None,
            [],
            "other",
            unknown.key,
            self.node.key,
            lane.key,
            "francis-activity-lane-model",
        ):
            self.module.activity_target.return_value = key
            self.assertTrue(self.click(event))
        self.scene["nodes"].remove(lane)
        self.scene["hit_keys"].remove(lane.key)
        self.module.activity_target.return_value = lane.key
        self.assertTrue(self.click(event))
        self.assertEqual(self.field["detail"][2], 22)
        self.select.assert_not_called()

    def test_tabs_preserve_close_other_inspectors_map_gestures_and_old_renderers(self):
        event = self.open_inspector()
        self.assertFalse(self.click(SimpleNamespace(button=3, x=event.x, y=event.y)))
        self.assertEqual(self.click(SimpleNamespace(button=1, x=50, y=50)), "map")
        self.current.return_value = False
        self.assertFalse(self.click(event))
        self.current.return_value = True
        self.field["cap_mode"] = True
        self.assertTrue(self.click(event))
        self.field.update(cap_mode=False, selected="other")
        self.assertTrue(self.click(event))
        self.field.update(selected=self.node.key)
        self.assertTrue(self.click(SimpleNamespace(button=1, x=1632, y=270)))
        self.assertIsNone(self.field["detail"])
        self.module.activity_target.assert_not_called()
        del self.module.activity_target
        self.field["detail"] = ("Existing inspector", [])
        self.assertTrue(self.click(event))
        self.select.assert_not_called()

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


CAP_HOST = (
    HOST.replace(
        "    def click(e):",
        """    def paint_cap_control(cr):
        text="Domains" if field["cap_domain"] else "System map" if field["cap_mode"] else "Capabilities"
        console.button(cr,cap_rect(),"back" if field["cap_mode"] else "cap",text,flat=True)

    def click(e):""",
    )
    .replace(
        '        return "map"',
        """        if not field["immersive"]:
            if e.key == "toggle":
                if field["cap_domain"]:return change_cap_view(True)
                return change_cap_view(not field["cap_mode"])
        key = e.key
        if shown_scene.get("cap_mode") and key.startswith("capdomain-"):
            return change_cap_view(True,key.removeprefix("capdomain-"))
        return "map" """,
    )
    .replace("    return extra_controls,", "    return paint_cap_control, extra_controls,")
    .replace('detail="pending")', 'detail="pending")\n        return True')
    .replace(
        "            return full_redraw",
        """            return full_redraw
        return {
            'activity_inspector_open': field['detail'] is not None,
            'capability_catalog': {},
        }""",
    )
)


class CapabilityFocus(unittest.TestCase):
    def setUp(self):
        self.scene = dict(
            nodes=[],
            hit_keys=set(),
            xy={},
            key=("r",) * 7 + (False, None),
            shift=(11, 5),
        )
        self.field = dict(
            open=True,
            immersive=False,
            cap_mode=False,
            cap_domain=None,
            selected="keep",
            detail=None,
            trace="trace",
            paused=True,
            added=frozenset(),
            pan=(27, 16),
            zoom=1.5,
            pose=(1.4, 0.2),
            eye=(1.0, 2.0, 3.0),
        )
        self.host = Mock()
        self.host.get_allocated_width.return_value = 1680
        self.host.get_allocated_height.return_value = 1050
        self.console = Mock()
        self.module = SimpleNamespace(
            live_activity=Mock(),
            enable_live_overlay=Mock(),
            inspector_rect=lambda *_: (1300, 220, 320, 400),
        )
        self.hive = Mock()
        self.select = Mock()
        self.current = Mock(return_value=True)
        self.snapshot = []
        env = dict(
            field=self.field,
            window=self.host,
            ROOT=Path("synthetic"),
            FieldReloader=lambda _: SimpleNamespace(module=self.module, check=False),
            console=self.console,
            hive=self.hive,
            cap_rect=lambda: BOX,
            toolbar={},
            close=BOX,
            shown_scene=self.scene,
            current_map_shown=self.current,
            search_panel=[None],
            cached_snapshot=(self.snapshot, {}),
            select=self.select,
            source_reference_matches=lambda n, k, s: n.key == k and n.source == s,
            change_cap_view=Mock(side_effect=AssertionError("Should not replace live map")),
        )
        exec(attach_control.integrate(CAP_HOST), env)
        self.paint, _, _, _, self.click, self.poll, self.draw = env["serve"]()

    def tap(self, key):
        return self.click(SimpleNamespace(button=1, x=33, y=22, key=key))

    def test_focus_changes_only_live_highlights_and_preserves_source_and_camera(self):
        self.field["detail"] = ("Keep", ["current source"])
        before = dict(self.field)
        for focused in (True, False):
            self.assertTrue(self.tap("toggle"))
            self.assertEqual(self.field, dict(before, cap_focus=focused))
            self.assertIs(self.poll()["capability_focus"], focused)
            self.paint(None)
            self.console.button.assert_called_with(None, BOX, "cap", "Capabilities", active=focused, flat=not focused)
            self.draw(None, 1680, 1050, self.scene, (11, 5))
            args = self.module.live_activity.call_args.args
            self.assertEqual(args[4:], ((11, 5), "keep"))
            self.assertEqual(args[3].get("cap_focus", False), focused)
            self.assertIs(args[3]["xy"], self.scene["xy"])
            self.assertNotIn("cap_focus", self.scene)
            self.assertIs(self.hive.paint.call_args.args[3], self.scene)
        self.assertEqual(self.host.queue_draw.call_count, 2)

    def test_domain_opens_only_displayed_children_and_validates_again_at_selection(
        self,
    ):
        for key in ("capdomain-tools", "capdomain-@local", "capdomain-@desktop"):
            self.field.update(detail=None, cap_focus=False)
            self.console.reset_mock()
            self.select.reset_mock()
            leaf = SimpleNamespace(key="one", parent=key, source="record")
            other = SimpleNamespace(key="other", parent="elsewhere", source=None)
            fading = SimpleNamespace(key="fading", parent=key, source=None)
            self.scene.update(nodes=[leaf, other, fading], hit_keys={key, "one", "other"})
            self.snapshot[:] = self.scene["nodes"]
            self.assertEqual(self.tap(key), "map")
            self.tap("toggle")
            self.assertTrue(self.tap(key))
            self.console.open_search.assert_called_once()
            _, rows, choose, _ = self.console.open_search.call_args.args
            self.assertEqual(rows, (leaf,))
            self.select.assert_not_called()
            self.snapshot[0] = SimpleNamespace(key="one", parent="elsewhere", source="record")
            self.assertFalse(choose(leaf))
            self.snapshot[0] = SimpleNamespace(key="one", parent=key, source="other record")
            self.assertFalse(choose(leaf))
            self.snapshot[0] = leaf
            self.assertTrue(choose(leaf))
            self.select.assert_called_once_with(leaf)
            self.assertEqual(self.field["selected"], "one")

    def test_refuse_conflicting_or_missing_capability_controls(self):
        with self.assertRaises(ValueError):
            attach_control.unify_capabilities(attach_control.integrate(CAP_HOST))
        with self.assertRaises(ValueError):
            attach_control.integrate(
                CAP_HOST.replace('return change_cap_view(not field["cap_mode"])', "return switch()")
            )


class GuardedStaging(unittest.TestCase):
    def test_reject_duplicate_modified_or_missing_hooks(self):
        for source in (
            attach_control.integrate(HOST),
            HOST.replace("return visible", "return alternate"),
            HOST.replace("def find_on_map", "def other"),
            HOST.replace(
                "    def paint_extras",
                "    def paint_extras(): pass\n    def paint_extras",
            ),
            HOST.replace("return controls", "return controls\n        return controls", 1),
            HOST.replace('if name=="inspect":', 'if name=="other":'),
            HOST.replace("inspector_scroll_limit", "other_limit"),
            HOST.replace('if field["detail"]:', "if True:"),
            HOST.replace(
                "                return True\n        return",
                "                return False\n        return",
            ),
            HOST + "activity_target = None\n",
            HOST.replace("renderer.refresh()", "renderer.reset()"),
            HOST.replace("def draw(", "def other("),
            HOST.replace("field,frame,drawn_shift)", "field,frame,(0,0))"),
            HOST.replace("field,frame,(0,0))", "field,frame,drawn_shift)"),
            HOST.replace("renderer = FieldReloader", "renderer = AlternateLoader"),
            HOST + "def _paint_activity_overlay(): pass\n",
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
