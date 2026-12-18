"""Check the Map hooks with a synthetic renderer and a disposable folder."""

from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "map"))
import attach


FIXTURE = """import map_signals

def sphere_world(nodes):
    return _sphere_world(signature)

def rigid_points(nodes,w,h,angle,tilt,growth_frame,eye):
    return project_sphere(growth.emerging_world(sphere_world(nodes),growth_frame),w,h,angle,tilt,eye=eye)

def project_sphere(world,w,h,angle):
    out={}
    return out

def snapshot():
    nodes,catalog,probe = ['base'],None,(None,True)
    return attach_connections(nodes,catalog,probe[1])

def refresh_signals(nodes):
    _signal_snapshot=(nodes,graph.signals)
    return nodes

def inspect(root,node):
    head,lines,ref = 'base',[],None
    if not ref:return head,lines

def draw_zoom_control(c,w,h,scale):
    console.zoom(c,zoom_rect(w,h),scale)

def inspector_scroll_limit(w,h,detail):
    _,_,ww,hh=inspector_rect(w,h)
    return ww+hh

def draw_inspector(c,w,h,detail):
    x,y,ww,hh=inspector_rect(w,h)
    return 'host panel'

def map_relationships(nodes):
    for n in nodes:
        if n.parent and (n.kind.startswith(("cap-", "structure"))
                         or n.kind=="profile"):
            yield n

def _sphere_world(out,branches):
    return growth.complete_tree(out,branches)

def draw_labels(w,h):
    c,ordered,xy,selected,alpha=None,(),{},None,{}
    cx,cy = 0,0
    blocked=[(cx-43,cy-44,cx+43,cy+61),
             (0,0,w,70),(0,h-75,w,h),(0,71,min(w,749),119),(w-186,71,w,119)]
    occupied=[]
    return blocked
"""


class MapHooks(unittest.TestCase):
    def test_hooks_preserve_existing_nodes_inspection_and_zoom(self):
        feed = Mock()
        feed.nodes.return_value = ["activity"]
        feed.inspect.return_value = ("Activity", ["Reading"])
        feed.blocked.return_value = [(10, 20, 30, 40)]
        graph = Mock()
        graph.member.side_effect = lambda n: n.key == "activity"
        feed.scene.return_value = False
        module = SimpleNamespace(KEY="activity", Feed=lambda: feed, activity_rect=Mock(), graph=graph, target=Mock())
        life = SimpleNamespace(Feed=lambda: feed, member=lambda n: n.key == "francis-life", place=Mock())
        console = Mock()
        env = dict(
            Node=str,
            console=console,
            cairo=Mock(),
            growth=SimpleNamespace(complete_tree=lambda out, branches: out),
            inspector_rect=lambda w, h: (1, 2, 10, 20),
            zoom_rect=lambda w, h: (w, h),
            attach_connections=lambda rows, *_: rows,
        )
        with patch.dict(sys.modules, map_signals=SimpleNamespace(), francis_work_map=module, francis_life_view=life):
            exec(attach.integrate(FIXTURE), env)
        feed.limit.return_value = 0
        self.assertEqual(env["inspector_scroll_limit"](900, 700, None), 0)
        feed.limit.return_value = None
        self.assertEqual(env["inspector_scroll_limit"](900, 700, None), 30)
        feed.inspector.return_value = False
        self.assertEqual(env["draw_inspector"](None, 900, 700, None), "host panel")
        feed.inspector.return_value = True
        self.assertIsNone(env["draw_inspector"](None, 900, 700, None))
        self.assertEqual(env["snapshot"](), ["base", "activity"])
        feed.nodes.assert_called_once_with(str)
        self.assertEqual(env["inspect"](None, SimpleNamespace(key="base")), ("base", []))
        self.assertEqual(env["inspect"](None, SimpleNamespace(key="activity")), ("Activity", ["Reading"]))
        feed.inspect.assert_called_once_with("activity")
        feed.inspect.return_value = ("Life journal", ["Recorded"])
        self.assertEqual(env["inspect"](None, SimpleNamespace(key="francis-life")), ("Life journal", ["Recorded"]))
        feed.inspect.assert_called_with("francis-life")
        items = [
            SimpleNamespace(key=key, kind=kind, parent="root")
            for key, kind in [
                ("activity", "surface"),
                ("other", "surface"),
                ("primary", "profile"),
                ("cap", "cap-domain"),
                ("francis-life", "surface"),
            ]
        ]
        self.assertEqual(list(env["map_relationships"](items)), [items[0], items[2], items[3], items[4]])
        self.assertEqual(env["_sphere_world"]({"a": 1}, {}), {"a": 1})
        graph.place.assert_called_once_with({"a": 1}, {})
        life.place.assert_called_once_with({"a": 1}, {})
        env["activity_target"](800, 600, None, 4, 5)
        module.target.assert_called_once_with((1, 2, 10, 20), None, 4, 5)
        env["draw_zoom_control"](None, 900, 700, 1.0)
        console.zoom.assert_called_once_with(None, (900, 700), 1.0)
        feed.paint.assert_called_once_with(None, 900, 700, console)
        self.assertEqual(env["draw_labels"](900, 700)[-1], (10, 20, 30, 40))
        env["enable_live_overlay"]()
        feed.enable.assert_called_once_with()
        env["live_activity"](None, 900, 700, {}, (3, 4), None)
        feed.present.assert_called_once_with(None, 900, 700, {}, (3, 4), None, console, str)
        feed.scene.return_value = True
        self.assertEqual(env["draw_labels"](900, 700), [])

    def test_rejects_unsupported_ambiguous_and_repeated_hooks(self):
        for source in (
            attach.integrate(FIXTURE),
            FIXTURE.replace("probe[1]", "probe[0]"),
            FIXTURE.replace("def inspect(", "def describe("),
            FIXTURE.replace("for n in nodes:", "for n in other:"),
            FIXTURE.replace("    occupied=[]", "    if x:occupied=[]"),
            FIXTURE.replace("def _sphere_world", "def other_world"),
            FIXTURE.replace("    console.zoom", "    if scale:\n        console.zoom"),
            FIXTURE.replace("    if not ref", "    if not ref:return head,lines\n    if not ref"),
            FIXTURE + "import map_signals\n",
            FIXTURE + "AttentionFeed = 0\n",
            FIXTURE + "life_map = None\n",
            FIXTURE + "def snapshot(): pass\n",
            FIXTURE + "##" + ("x" * attach.LIMIT),
        ):
            with self.assertRaises(ValueError):
                attach.integrate(source)


class PrivateStage(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        parent = Path(directory.name)
        self.source = parent / "activity_field.py"
        self.source.write_text(FIXTURE, encoding="utf-8")
        self.support = tuple(parent / p.name for p in attach.SUPPORT)
        for path in self.support:
            path.write_text("raise RuntimeError('staging should never execute sources')\n", encoding="utf-8")
        self.enterContext(patch.object(attach, "SUPPORT", self.support))
        self.target = parent / "preview"

    def test_only_required_private_files_and_no_overwrite(self):
        attach.stage(self.source, self.target)
        self.assertEqual(self.source.read_text(), FIXTURE)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o700)
        outputs = {p.name: p for p in self.target.iterdir()}
        self.assertEqual(
            set(outputs),
            {
                "activity_field.py",
                "francis_activity.py",
                "francis_capabilities.py",
                "francis_growth.py",
                "francis_practice.py",
                "francis_skill_cases.py",
                "francis_skill_record.py",
                "francis_capability_view.py",
                "francis_focus.py",
                "francis_chat_state.py",
                "francis_synapses.py",
                "francis_life_view.py",
                "francis_lesson_view.py",
                "francis_overview.py",
                "francis_direction.py",
                "francis_journal_sources.py",
                "francis_life_clock.py",
                "francis_life_state.py",
                "francis_delivery.py",
                "francis_compact_hook.py",
                "francis_wake.py",
                "francis_map_activity.py",
                "francis_live_panel.py",
                "francis_lanes.py",
                "francis_activity_graph.py",
                "francis_work_map.py",
            },
        )
        self.assertEqual(outputs[self.source.name].read_text(), attach.integrate(FIXTURE))
        for p in outputs.values():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        for p in self.support:
            self.assertEqual(outputs[p.name].read_bytes(), p.read_bytes())
        outputs[self.source.name].write_text("# operator edit")
        with self.assertRaises(FileExistsError):
            attach.stage(self.source, self.target)
        self.assertEqual(outputs[self.source.name].read_text(), "# operator edit")

    def test_rejects_invalid_inputs_before_creating_output(self):
        alias = self.source.with_name("alias.py")
        alias.symlink_to(self.source)
        with self.assertRaises(OSError):
            attach.stage(alias, self.target)
        self.assertFalse(self.target.exists())
        self.support[-1].write_text("not valid Python")
        with self.assertRaises(SyntaxError):
            attach.stage(self.source, self.target)
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
