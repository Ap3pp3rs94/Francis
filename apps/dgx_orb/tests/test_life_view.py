"""One journal node separates recorded facts from hypotheses and live reviews."""

from collections import namedtuple
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_life_view as life  # noqa: E402


Node = namedtuple("Node", "key parent title detail kind source", defaults=(None,))
RECT = (107, 52, 336, 245)
REV = "012345abcdef"
CLOCK = dict(local_time="Thu · 10:45 pm CST", sim_day=6, sim_time="11:45 pm", next_local="Thu · 10:47 pm CST")
DELIVERY = dict(
    active="",
    installed="0b1234abcde0",
    pushed="ca1234def801",
    renderer="ad0123ef6522",
    status="Tests passed",
    when="Dec 17 · 21:03 CST",
)
LATEST = dict(
    date="Dec 17 · 10:00 pm CST",
    fact="I reviewed the latest measurements.",
    outcome="The measured response time was 320 ms.",
    possibility="A shorter request could reduce latency.",
    check="Compare two request sizes using the same input.",
    reviewed="Dec 17 · 10:31 pm CST",
)
EARLIER = dict(date="2026-12-16", fact="I recorded a baseline.", outcome="", possibility="", check="")
WORK = dict(
    status="saved",
    plan="Count the available timings.",
    expected="Both request sizes have timings.",
    observed="Only one request size has a recorded timing.",
    verdict="The records cannot establish a difference.",
    artifact="timing-notes.md",
    when="Dec 17 · 10:33 pm CST",
    next="Collect a matched pair of timings.",
)


def sample(phase, *entries):
    return dict(phase=phase, engine="qwen", entries=list(entries))


class LifeView(unittest.TestCase):
    def setUp(self):
        # The journal tests count moon rings. Test traveling light separately in test_growth_motion.
        self.enterContext(patch.object(life.overview, "_glint"))
        self.enterContext(patch.object(life.overview, "_current"))
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reader = self.enterContext(patch.object(life.state, "view", return_value=None))
        self.delivery = self.enterContext(patch.object(life.delivery, "read", return_value=None))
        self.enterContext(patch.object(life.panel.activity, "ROOT", tmp / "work"))
        self.now = 100
        self.enterContext(patch.object(life.time, "monotonic", side_effect=lambda: self.now))
        self.feed = life.Feed()
        self.feed.overlay = True
        self.enterContext(patch.object(self.feed, "_visible"))
        self.enterContext(patch.object(self.feed, "_clock_for_map"))
        self.enterContext(patch.object(self.feed.gaze, "draw"))
        self.enterContext(patch.object(life.work.graph, "draw"))
        xy = {"francis": (620, 370, 1), life.work.KEY: (620, 270, 1), life.KEY: (620, 510, 1)}
        self.frame = dict(
            key=(REV, 1280, 800, 1, life.KEY, (), None, False, None),
            xy=xy,
            hit_keys=set(xy),
            nodes=self.feed.nodes(Node),
        )

    def update(self, phase, *entries, **fields):
        self.now += 0.1
        with patch.object(life.state, "view", return_value=sample(phase, *entries) | fields):
            self.feed._refresh()

    def show(self, selected=life.KEY):
        self.feed.present(Mock(), 1280, 800, self.frame, (8, -4), selected, Mock(), Node)

    def rollout(self, **fields):
        self.now += 0.1
        self.delivery.return_value = DELIVERY | fields
        self.feed._refresh()

    def strip(self):
        ui = Mock()
        self.feed.paint(Mock(), 1680, 1050, ui)
        return [call.args[3] for call in ui.label.call_args_list]

    def test_lesson_branch_and_inspector_require_current_results(self):
        row = life.growth.Lesson("2026-01-01", "reference", "retry", (("bolt", 7, 8, False),), True)
        outlook = life.growth.Outlook(history=(row,))
        renderer_node = namedtuple("RendererNode", "key parent title detail kind stamp source", defaults=(0, None))
        self.reader.return_value = sample("waiting")
        with patch.object(life.growth, "read", return_value=outlook):
            nodes = self.feed.nodes(renderer_node)
        key = "francis-lesson-reference"
        (node,) = [n for n in nodes if n.key == key]
        self.assertTrue(life.member(node))
        self.assertFalse(life.member(node._replace(parent="francis")))
        self.assertFalse(life.member(node._replace(source="arbitrary")))
        self.assertFalse(life.member(node._replace(key="francis-lesson-fake")))
        lines, active = self.feed._life_content(key)
        self.assertFalse(active)
        self.assertIn("7/12 to 8/12", str(lines))
        self.assertIn("Test incomplete", str(lines))
        self.assertIn("unavailable", str(lines))
        with patch.object(life.growth, "read", return_value=life.growth.Outlook()):
            nodes = self.feed.nodes(renderer_node)
        self.assertNotIn(key, [n.key for n in nodes])
        self.assertNotIn("7/12", str(self.feed._life_content(key)))

    def test_daytime_results_do_not_linger_as_work_between_rounds(self):
        data = life.growth.Daytime("2026-01-01", (1, 2), (), False)
        plan = life.growth.Outlook("", "evidence", "requested", daytime=data)
        first = "local.daytime"
        second = "lesson.study.capability"
        for keys in ({first}, {second}, {first, "lesson.study.evidence"}):
            self.assertFalse(life.lessons.active(plan, keys))
        (edge,) = life.lessons.active(plan, {first, second})
        self.assertEqual(edge.a, "cap-@local.daytime")
        self.assertEqual(edge.b, "francis-lesson-capability")
        self.assertIn("3/10", edge.detail)

    def test_only_paired_live_calls_light_the_related_lesson(self):
        plan = life.growth.Outlook("", "reference", "retry", 1, 1)
        for marker, call in (("study", "nightly"), ("apply", "inference")):
            a, b = "lesson." + marker + ".reference", "local." + call
            for keys in ({a}, {b}, {a + "x", b}, {a, "local.other"}):
                self.assertFalse(life.lessons.active(plan, keys))
            (edge,) = life.lessons.active(plan, {a, b})
            self.assertEqual({edge.a, edge.b}, {"francis-lesson-reference", "cap-@local." + call})
            self.assertFalse(life.lessons.active(life.growth.Outlook(), {a, b}))

    def test_verified_revisions_are_quiet_and_visible_without_a_journal(self):
        self.rollout()
        current, power = self.feed._reading()
        self.assertEqual((current.active, power, current.phase, current.stage), (False, 0, "", ""))
        self.assertEqual(self.strip(), ["QUIET", "No active work"])
        view, active = self.feed._details(None)
        self.assertFalse(active)
        report = self.feed.inspect(life.KEY)[1]
        self.assertIn("Journal unavailable", report)
        self.assertIn("CODE UPDATE  " + DELIVERY["when"], report)
        self.assertIn("Tests passed", report)
        for key in ("installed", "pushed", "renderer"):
            self.assertEqual(getattr(current, key), DELIVERY[key])
            self.assertIn(key.title() + "  " + DELIVERY[key], report)
            self.assertIn(DELIVERY[key], [line.note for line in view.items])
        self.assertNotIn("CODE UPDATE", str(self.feed._details("reply")))
        self.rollout(status="Push failed", installed="", renderer="")
        current, power = self.feed._reading()
        self.assertEqual((current.status, current.installed, current.renderer, power), ("Push failed", "", "", 0))
        self.assertEqual(current.pushed, DELIVERY["pushed"])
        self.assertNotIn("Installed", str(self.feed.inspect(life.KEY)))

    def test_real_updates_light_on_transitions_without_replaying_results(self):
        self.rollout()
        with patch.object(life.work.graph, "_light") as light:
            for stage in ("Testing", "Installing", "Verifying", "Pushing", "Checking GitHub"):
                self.rollout(active=stage, status="")
                light.reset_mock()
                self.show()
                self.assertEqual([c.args[3] for c in light.call_args_list], [13])
                self.assertEqual(self.strip(), ["UPDATE", stage])
                self.assertIn(stage, self.feed.inspect(life.KEY)[1])
                self.assertIn(stage, [line.text for line in self.feed._details(None)[0].items])
                self.now += 1
                self.rollout(active=stage, status="")
                self.assertEqual(self.feed._reading()[1], 0)
            self.rollout(status="GitHub confirmed")
            light.reset_mock()
            self.show()
            light.assert_not_called()
            self.assertEqual(self.strip(), ["QUIET", "No active work"])

    def test_parallel_work_has_independent_live_signals_and_keeps_real_lane_priority(self):
        self.reader.return_value = sample("reflecting", LATEST)
        self.rollout(active="Testing", status="")
        current, _ = self.feed._reading()
        self.assertEqual(current.signals, ("Testing", "reflecting"))
        self.assertEqual(current.engine, "qwen")
        self.assertEqual(self.strip(), ["UPDATE", "Testing"])
        self.assertIn("Reflecting · Qwen", str(self.feed.inspect(life.KEY)))
        life.panel.activity.emit("reply", "thinking", engine="bolt")
        self.rollout(active="Testing", status="")
        self.assertEqual(self.strip()[0], "LIVE")
        life.panel.activity.emit("reply", "complete")
        self.rollout()
        current, power = self.feed._reading()
        self.assertEqual((current.signals, power), (("", "reflecting"), 0))
        self.assertEqual(self.strip(), ["JOURNAL", "Reflecting"])
        self.delivery.side_effect = OSError
        self.update("writing", LATEST)
        self.assertEqual(self.strip(), ["JOURNAL", "Writing"])
        self.assertNotIn("CODE UPDATE", str(self.feed.inspect(life.KEY)))

    def test_stale_or_unknown_updates_drop_out_and_paint_does_not_read_files(self):
        self.reader.side_effect = OSError
        self.rollout(active="unexpected", status="")
        self.assertEqual(self.feed._reading(), (None, 0))
        self.rollout(active="Pushing", status="", pushed="not-a-revision")
        self.delivery.side_effect = AssertionError
        self.show()
        self.assertEqual(self.strip(), ["UPDATE", "Pushing"])
        self.assertNotIn("not-a-revision", str(self.feed.inspect(life.KEY)))
        self.now += life.work.strip.STALE + 1
        self.assertFalse(self.feed._life_content()[1])
        self.assertNotIn("CODE UPDATE", str(self.feed._details(None)))
        self.delivery.side_effect = None
        self.rollout(active="Pushing", status="")
        self.assertEqual(self.feed._reading()[1], 0)
        self.rollout(status="Progress unavailable")
        self.assertEqual(self.strip(), ["QUIET", "No active work"])

    def test_stable_search_and_recorded_entries_are_read_only(self):
        nodes = self.frame["nodes"]
        node = nodes[-1]
        self.assertEqual((node.key, node.title, node.kind), ("francis-life", "Life journal", "surface"))
        self.assertTrue(life.member(node))
        self.assertFalse(life.member(node._replace(source=object())))
        self.assertFalse(life.member(node._replace(parent="other")))
        world = {node.key: None}
        life.place(world, {"francis": [(node.key, False)]})
        self.assertEqual(world[node.key], life.SLOT)
        self.reader.return_value = sample("paused", LATEST, EARLIER)
        self.assertEqual(self.feed.nodes(Node), nodes)
        title, rows = self.feed.inspect(life.KEY)
        self.assertEqual(title, node.title)
        self.assertEqual(
            rows,
            [
                "Status  Paused",
                "RECORDED  " + LATEST["date"],
                LATEST["fact"],
                "Outcome · " + LATEST["outcome"],
                "WHAT IF  " + LATEST["reviewed"],
                LATEST["possibility"],
                "PROPOSED CHECK",
                LATEST["check"],
                "RECORDED  " + EARLIER["date"],
                EARLIER["fact"],
            ],
        )
        self.assertNotIn(LATEST["fact"], str(nodes))

    def test_four_distinct_records_and_no_invented_date_or_outcomes(self):
        more = [dict(EARLIER, date="Time unavailable", fact=f"Measurement {i}") for i in range(5)]
        undated = {key: value for key, value in LATEST.items() if key != "reviewed"}
        self.update("waiting", undated, dict(undated), EARLIER, *more)
        rows = self.feed.inspect(life.KEY)[1]
        self.assertEqual(rows.count(LATEST["fact"]), 1)
        self.assertEqual(rows.count("RECORDED  Time unavailable"), 2)
        self.assertEqual(rows[-1], "Measurement 1")
        self.assertEqual(rows.count("WHAT IF"), 1)
        self.assertEqual(rows.count("PROPOSED CHECK"), 1)
        self.assertEqual(sum(row.startswith("Outcome") for row in rows), 1)

    def test_no_journal_and_empty_journal_are_distinct(self):
        self.assertEqual(self.feed.inspect(life.KEY)[1], ["Journal unavailable"])
        self.update("waiting")
        self.assertIn("No entries recorded yet", self.feed.inspect(life.KEY)[1])
        self.assertFalse(self.feed._life_content()[1])
        self.reader.return_value = dict(phase="choosing", scene={"place": "old data"})
        self.feed._refresh()
        self.assertEqual(self.feed.inspect(life.KEY)[1], ["Journal unavailable"])
        self.assertFalse(self.feed._life_content()[1])

    def test_proposal_and_local_evidence_stay_distinct_even_after_saving(self):
        self.update("waiting", dict(LATEST, work=WORK))
        rows = self.feed.inspect(life.KEY)[1]
        self.assertEqual(
            rows[rows.index("PROPOSED CHECK") :],
            [
                "PROPOSED CHECK",
                LATEST["check"],
                "LOCAL WORK  " + WORK["when"],
                "Plan · " + WORK["plan"] + "  Saved privately",
                "Expected · " + WORK["expected"],
                "Observed · " + WORK["observed"],
                "Finding · " + WORK["verdict"],
                "Private file · " + WORK["artifact"],
                "Suggested next · " + WORK["next"],
            ],
        )
        self.assertNotIn("Not run", str(rows))
        self.assertNotIn("Verified", str(rows))
        summary, active = self.feed._details(None)
        self.assertFalse(active)
        self.assertEqual(summary.items[-2].text, "LOCAL RESULT")
        self.assertEqual(summary.items[-2].note, WORK["when"])
        self.assertEqual(summary.items[-1].text, WORK["observed"])
        for key in ("plan", "expected", "verdict", "artifact", "next"):
            self.assertNotIn(WORK[key], str(summary))

    def test_partial_or_planned_work_cannot_claim_completion_or_light_the_map(self):
        for status, label in (("planned", "Planned"), ("checking", "Check started"), ("incomplete", "Incomplete")):
            with self.subTest(status=status):
                self.update("paused", dict(LATEST, work=dict(WORK, status=status)))
                rows = self.feed.inspect(life.KEY)[1]
                self.assertIn(label, str(rows))
                self.assertNotIn("Saved privately", str(rows))
                self.assertNotIn(WORK["artifact"], str(rows))
                self.assertEqual(("Partial observation · " + WORK["observed"]) in rows, status != "planned")
                if status == "planned":
                    self.assertNotIn(WORK["verdict"], str(rows))
                self.assertNotIn("LOCAL RESULT", str(self.feed._details(None)))
                self.assertFalse(self.feed._life_content()[1])
                with patch.object(life.work.graph, "_light") as light:
                    self.show()
                    light.assert_not_called()

    def test_optional_fields_private_paths_and_missing_evidence(self):
        for action in (None, [], {}, {"status": "other"}, {"status": ["saved"]}):
            self.update("offline", dict(LATEST, work=action))
            rows = self.feed.inspect(life.KEY)[1]
            self.assertNotIn("LOCAL WORK", str(rows))
            self.assertIn(LATEST["fact"], rows)
        self.update("waiting", dict(LATEST, work=dict.fromkeys(WORK, "") | {"status": "verified"}))
        rows = self.feed.inspect(life.KEY)[1]
        self.assertIn("Status  No observation", rows)
        self.assertNotIn("Evidence verified", str(rows))
        self.assertNotIn("LOCAL RESULT", str(self.feed._details(None)))
        self.update("waiting", dict(LATEST, work=dict(WORK, artifact="private/folder/brief.md")))
        rows = self.feed.inspect(life.KEY)[1]
        self.assertIn("Private file · brief.md", rows)
        self.assertNotIn("private/folder", str(rows))
        self.update("waiting", dict(LATEST, work=dict(WORK, artifact="https://example.test/brief.md")))
        self.assertNotIn("brief.md", str(self.feed.inspect(life.KEY)))

    def test_overview_has_one_bounded_result_then_clears_when_the_sample_expires(self):
        action = dict(WORK, status="verified", observed="One sample. " * 30)
        self.update("waiting", LATEST, dict(EARLIER, work=action), dict(EARLIER, work=WORK))
        rows = self.feed.inspect(life.KEY)[1]
        self.assertIn("Evidence verified", str(rows))
        self.assertEqual(sum(row.startswith("LOCAL WORK") for row in rows), 2)
        view, active = self.feed._details(None)
        self.assertFalse(active)
        self.assertEqual([line.text for line in view.items].count("LOCAL RESULT"), 1)
        self.assertLessEqual(len(view.items[-1].text), 112)
        self.assertTrue(view.items[-1].text.endswith("…"))
        self.now += life.work.strip.STALE + 1
        self.assertNotIn("LOCAL RESULT", str(self.feed._details(None)))
        self.assertEqual(self.feed.inspect(life.KEY)[1], ["Journal unavailable"])

    def test_live_work_phases_only_light_while_verified_by_the_sampler(self):
        self.update("waiting")
        for phase in ("rehearsing", "checking", "verifying", "writing"):
            with self.subTest(phase=phase):
                self.update(phase, LATEST)
                ui = Mock()
                with patch.object(life.work.graph, "_light") as light:
                    self.show()
                    self.assertEqual([call.args[3] for call in light.call_args_list], [4.25, 13, 13])
                self.feed.paint(Mock(), 1680, 1050, ui)
                self.assertEqual([call.args[3] for call in ui.label.call_args_list], ["JOURNAL", phase.title()])
                self.assertIn("Status  " + phase.title() + " · Qwen", self.feed.inspect(life.KEY)[1])
        self.now += life.work.strip.STALE + 1
        with patch.object(life.work.graph, "_light") as light:
            self.show()
            light.assert_not_called()

    def test_hot_reload_and_focus_share_only_the_committed_category(self):
        focus = life.synapses.francis_focus
        with patch.object(focus, "TOPICS", frozenset({"map"})), patch.object(life.synapses.Feed, "enable"):
            self.feed.enable()
            self.assertEqual(focus.TOPICS, {"life", "map", *("lesson." + t for t in life.growth.TITLES)})
        self.show()
        self.assertEqual(self.feed.focus, (REV, "life"))
        self.show(life.work.KEY)
        self.assertEqual(self.feed.focus, (None, None))
        self.frame["nodes"].append(self.frame["nodes"][-1])
        self.show()
        self.assertEqual(self.feed.focus, (None, None))
        self.frame["nodes"].pop()
        self.frame["hit_keys"].remove(life.KEY)
        self.show()
        self.assertEqual(self.feed.focus, (None, None))

    def test_review_clock_never_changes_dates_or_suggests_work_is_faster(self):
        self.update("waiting", LATEST, **CLOCK)
        rows = self.feed.inspect(life.KEY)[1]
        self.assertEqual(
            rows[:5],
            [
                "Local time  Thu · 10:45 pm CST",
                "Review clock · 7×  Day 6 · 11:45 pm",
                "Status  Waiting",
                "Next window  Thu · 10:47 pm CST",
                "RECORDED  " + LATEST["date"],
            ],
        )
        view, active = self.feed._details(None)
        self.assertFalse(active)
        self.assertNotIn("7×", str(view.items))
        self.update("waiting", LATEST, **dict(CLOCK, next_local="", sim_day=7, sim_time="7:31 am"))
        rows = self.feed.inspect(life.KEY)[1]
        self.assertEqual(rows[1], "Review clock · 7×  Day 7 · 7:31 am")
        self.assertEqual(rows[3:5], ["Next window  Due now", "RECORDED  " + LATEST["date"]])
        self.assertFalse(self.feed._life_content()[1])

    def test_clocks_never_invent_a_schedule_or_reuse_old_readings(self):
        for phase in ("paused", "offline", "preparing", "choosing", "reflecting"):
            self.update(phase, **CLOCK)
            rows = self.feed.inspect(life.KEY)[1]
            self.assertIn(CLOCK["local_time"], rows[0])
            self.assertIn(CLOCK["sim_time"], rows[1])
            self.assertNotIn("Next window", str(rows))
        self.update("waiting", local_time=CLOCK["local_time"])
        rows = self.feed.inspect(life.KEY)[1]
        self.assertNotIn("7×", str(rows))
        self.assertNotIn("Due now", str(rows))
        self.update("waiting")
        rows = self.feed.inspect(life.KEY)[1]
        self.assertEqual(rows[0], "Status  Waiting")
        self.assertNotIn("Local time", str(rows))
        self.assertNotIn("Next window", str(rows))

    def test_overview_keeps_all_work_tabs_and_their_own_inspectors(self):
        self.update("waiting", LATEST, EARLIER)
        view, active = self.feed._details(None)
        self.assertFalse(active)
        self.assertIn("LIFE JOURNAL", [item.text for item in view.items])
        self.assertIn(LATEST["fact"], [item.text for item in view.items])
        self.assertIn(LATEST["date"], [item.note for item in view.items])
        self.assertNotIn(EARLIER["fact"], str(view.items))
        self.assertNotIn(LATEST["possibility"], str(view.items))
        self.assertNotIn(LATEST["check"], str(view.items))
        self.assertEqual(view.codes, ("QUIET",) * 6)
        detail = life.panel.TITLE, life.work.Rows(None, view.items)
        for lane, (x, y, _, _) in life.work.tabs(RECT).items():
            self.assertEqual(life.work.target(RECT, detail, x, y), life.work.lanes.KEYS[lane])
            self.assertIsNone(life.work.target(RECT, self.feed.inspect(life.KEY), x, y))
            self.assertNotIn("LIFE JOURNAL", str(self.feed._details(lane)))
        self.update("reflecting", LATEST)
        view, active = self.feed._details(None)
        self.assertTrue(active)
        self.assertNotIn("No active work", str(view.items))
        self.assertEqual(view.codes, ("QUIET",) * 6)

    def test_green_only_while_verified_and_ring_only_at_phase_changes(self):
        with patch.object(life.work.graph, "_light") as light:

            def lights():
                light.reset_mock()
                self.show()
                return [(call.args[1], call.args[3]) for call in light.call_args_list]

            steady = [((628, 506), 4.25)]
            ring = [((628, 506), 13), ((628, 266), 13)]
            self.update("preparing")
            self.assertEqual(lights(), steady)
            self.update("choosing")
            self.assertEqual(lights(), steady + ring)
            self.now += 1
            self.update("choosing")
            self.assertEqual(lights(), steady)
            self.update("reflecting")
            self.assertEqual(lights(), steady + ring)
            for phase in ("waiting", "paused", "offline"):
                self.update(phase, LATEST)
                self.assertEqual(lights(), [])
            self.update("preparing")
            self.now += life.work.strip.STALE + 1
            self.assertEqual(lights(), [])
            self.assertNotIn("LIFE JOURNAL", str(self.feed._details(None)))
            self.update("choosing")
            self.assertEqual(lights(), steady)
            with patch.object(life.state, "view", side_effect=OSError):
                self.feed._refresh()
            self.assertEqual(lights(), [])

    def test_overlay_labels_leave_live_work_and_lane_glyphs_intact(self):
        self.update("choosing")
        self.show()
        branch = life.work.graph.draw.call_args.args[3]
        self.assertEqual(branch[0].detail, "Journal · Choosing")
        self.assertEqual([n.detail for n in branch[1:]], ["No active work"] * 6)
        ui = Mock()
        with patch.object(life.work.graph, "glyph") as glyph:

            def render():
                ui.reset_mock()
                glyph.reset_mock()
                self.feed.paint(Mock(), 1680, 1050, ui)
                self.assertEqual([call.args[1] for call in glyph.call_args_list], [None, *life.work.TABS])
                return [call.args[3] for call in ui.label.call_args_list]

            self.assertEqual(render(), ["JOURNAL", "Choosing"])
            life.panel.activity.emit("reply", "thinking", engine="bolt")
            self.update("choosing")
            self.assertEqual(render()[0], "LIVE")
            self.assertIn("LIFE JOURNAL", str(self.feed._details(None)))
            life.panel.activity.emit("reply", "complete")
            self.update("waiting")
            self.assertEqual(render(), ["QUIET", "No active work"])

    def test_pause_and_late_worker_cannot_relight_a_completed_turn(self):
        self.update("waiting")
        self.show()
        window = Mock()
        window.get_allocated_width.return_value = 1280
        window.get_allocated_height.return_value = 800
        self.feed._window_size = (1280, 800)
        self.assertTrue(self.feed._pulse(window))
        window.reset_mock()
        self.assertTrue(self.feed._pulse(window))
        window.queue_draw_area.assert_not_called()
        self.update("choosing")
        self.assertTrue(self.feed._pulse(window))
        window.queue_draw_area.assert_any_call(*life.work.activity_rect(1280, 800))
        for rect in self.feed._life_areas:
            window.queue_draw_area.assert_any_call(*rect)

        def delayed():
            self.update("paused", LATEST)
            return sample("reflecting")

        with patch.object(life.state, "view", side_effect=delayed):
            self.feed._refresh()
        self.assertFalse(self.feed._life_content()[1])
        self.assertIn("Paused", str(self.feed.inspect(life.KEY)))
        self.assertTrue(self.feed._pulse(window))
        self.show()
        window.reset_mock()
        self.assertTrue(self.feed._pulse(window))
        window.queue_draw_area.assert_not_called()

    def test_inspector_updates_in_place_and_paint_never_reads_the_journal(self):
        self.update("preparing", LATEST, EARLIER, **CLOCK)
        c, ui, cairo = Mock(), Mock(), Mock()
        c.text_extents.side_effect = lambda text: SimpleNamespace(x_advance=7 * len(text))
        c.get_target.return_value.get_width.return_value = RECT[2] + 5
        c.get_target.return_value.get_height.return_value = RECT[3] + 5
        c.user_to_device.return_value = (2, 2)
        cairo.Context.return_value = c
        with patch.object(life.state, "view", side_effect=AssertionError):
            detail = self.feed.inspect(life.KEY)
            self.assertTrue(self.feed.inspector(c, RECT, detail, ui))
            self.assertEqual(ui.label.call_args_list[0].args[3], life.TITLE)
            self.assertGreater(self.feed.limit(RECT, detail, cairo, ui), 0)
            self.feed._repaint()
            c.set_operator.assert_not_called()
            self.update("waiting", EARLIER)
            self.show()
            self.feed.paint(Mock(), 1280, 800, ui)
            c.set_operator.assert_called_once_with(0)
            self.assertIn(EARLIER["fact"], str(self.feed._cache[4]))
            self.assertNotIn(LATEST["fact"], str(self.feed._cache[4]))
            self.assertFalse(self.feed._cache[5])
            self.assertFalse(self.feed.inspector(c, RECT, (life.TITLE, ["other"]), ui))


if __name__ == "__main__":
    unittest.main()
