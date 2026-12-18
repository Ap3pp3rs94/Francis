"""Local-day selection, private adaptation, recovery and the ordinary Reply boundary."""

import base64
from datetime import date, timedelta
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, Mock

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_weights as weights  # noqa: E402
import francis_skill_record as records  # noqa: E402
import francis_bolt_chat as chat  # noqa: E402
import francis_practice_worker as w  # noqa:E402
import francis_lesson_view as lessons  # noqa:E402

DAY = date.today().isoformat()
NEXT = (date.today() + timedelta(days=1)).isoformat()
ALL = "1" * 24
PRIOR = "01" * 12
VECTOR = struct.pack("<4096f", 0.01, *([0.0] * 4095))
cases = weights.skills.cases


def cycle(topic, count):
    bits = "0" * count + "1" * (12 - count)
    return dict(day=DAY, topic=topic, prior=dict(bolt=""), scores=dict(bolt=dict.fromkeys(w.lesson.STEPS, bits)))


class Selection(unittest.TestCase):
    def test_fresh_disjoint_balanced_and_routable(self):
        self.assertEqual(cases.SKILLS.keys(), w.nightly._TOPICS.keys())
        for topic in cases.SKILLS:
            study = list(cases.examples(DAY, topic, exam=False))
            exam = list(cases.examples(DAY, topic, exam=True))
            self.assertNotEqual(exam, list(cases.examples(NEXT, topic, exam=True)))
            self.assertEqual((len(study), len(exam)), (48, 24))
            self.assertEqual((sum(b for _, b in study), sum(b for _, b in exam)), (24, 12))
            self.assertEqual(len(set(q for q, _ in study + exam)), 72)
            for q, _ in exam:
                self.assertEqual(w.nightly.signals.relevant(q, []), topic, q)

    def test_uses_kept_method_recent_days_and_other_unresolved_skills(self):
        old = dict(cycle("numbers", 12), day="2025-01-01")
        resolved = cycle("reference", 12)
        resolved["scores"]["bolt"].update(transfer="1" * 12, scope="1" * 12)
        book = dict(
            history=[old],
            cycles=[resolved, cycle("numbers", 12)]
            + [cycle("numbers", 0)] * 4
            + [cycle("correction", 2), cycle("constraints", 6)],
        )
        self.assertEqual(weights._gaps(book, DAY, dict(history=[])), [("constraints", 6, 12), ("correction", 2, 12)])
        self.assertEqual(
            weights._gaps(book, DAY, dict(history=[dict(topic="constraints", day=DAY)]))[0][0], "correction"
        )

    def test_strict_gate_against_base_and_incumbent(self):
        self.assertTrue(weights.won([PRIOR, "11" * 11 + "00", ALL]))
        for scores in (
            [PRIOR, PRIOR],
            [PRIOR, ALL, ALL],
            [PRIOR, "1" * 20 + "0" * 4],
            [PRIOR, "1" * 23 + "0"],
            ["1" * 23 + "0", "0" + "1" * 23, "1" * 23 + "0"],
        ):
            self.assertFalse(weights.won(scores))
        self.assertTrue(weights.won(["0" * 24, "1" * 21 + "0" * 3]))

    def test_decoder_refuses_wrong_adapter(self):
        result = dict(content="A", tokens_predicted=1, truncated=False, generation_settings=dict(lora=[]))
        with patch.object(weights.skills.model.Session, "_post", return_value=result) as send:
            self.assertTrue(weights.skills.choose(None, "text", None))
            with self.assertRaises(ValueError):
                weights.skills.choose(None, "text", 1)
            self.assertEqual(send.call_args.kwargs["lora"], [dict(id=1, scale=1.0)])


class Daily(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for obj, name, value in (
            (w.state, "ROOT", self.home / "journal"),
            (w.activity, "ROOT", self.home / "activity"),
            (w.nightly, "STOP", self.home / "stop"),
            (chat, "STOP", self.home / "stop"),
        ):
            self.enterContext(patch.object(obj, name, value))
        self.enterContext(patch.object(w.nightly, "_permitted", return_value=True))
        self.enterContext(patch.object(w.nightly, "_misses", return_value=0))
        self.enterContext(patch.object(w.nightly, "_retained", return_value=[]))
        self.enterContext(patch.object(w, "_chat_stamp", return_value=(1, 2)))
        self.enterContext(patch.object(w.pm, "_reserve"))
        self.ready = self.enterContext(patch.object(weights.timing, "_ready", return_value=True))
        self.launch = self.enterContext(patch.object(weights.timing, "_supervise"))
        w.nightly.configure(True)
        w.nightly.set_continuous(True)
        self.assertIn("evidence of a difficulty", chat.life.handle("/life weights on"))
        self.book = w.nightly.read()
        self.enterContext(patch.object(w.nightly, "read", side_effect=lambda: self.book))

    def plan(self, day=DAY):
        return weights._plan(self.book, weights.read(), day)

    def receipt(self, scores, day=DAY):
        return dict(
            proof=dict(self.plan(day), scores=scores),
            vector=base64.b64encode(VECTOR).decode() if weights.won(scores) else "",
        )

    def train(self):
        self.book["cycles"] = [cycle("constraints", 5)]
        self.launch.return_value = self.receipt([PRIOR, ALL])
        self.assertTrue(weights.check(w))
        self.assertEqual(self.launch.call_args.kwargs["action"], "--weight-step")
        self.assertEqual(records._decode(weights.read()["active"]["constraints"]), VECTOR)

    def test_user_evidence_first_no_rotation_or_requested_topic_alone(self):
        self.book["choice"] = [DAY, "X", "numbers"]
        self.assertIsNone(self.plan())
        self.assertFalse(weights.check(w))
        self.book["cycles"] = [cycle("numbers", 6)]
        self.book["events"] = [[DAY, "private-id", "evidence", "feedback"]]
        with patch.object(w.nightly, "_retained", return_value=[("evidence", "feedback")]):
            self.assertEqual(self.plan()["topic"], "evidence")
            self.assertNotIn("private-id", json.dumps(self.plan()))
        self.assertEqual(self.plan()["topic"], "numbers")

    def test_reservation_interrupted_and_revoked(self):
        self.book["cycles"] = [cycle("numbers", 8)]
        with patch.object(w.pm, "_reserve", side_effect=w.pm.PrivateUnavailable()):
            self.assertFalse(weights.check(w))
        self.assertEqual(weights.read()["retry"], 0)
        self.ready.return_value = False
        self.assertFalse(weights.check(w))
        self.ready.return_value = True
        receipt = self.receipt([PRIOR, ALL])

        def revoke(*a, **kw):
            chat.life.handle("/life weights off")
            return receipt

        self.launch.side_effect = revoke
        self.assertTrue(weights.check(w))
        self.assertFalse(weights.read()["history"])
        self.assertFalse(weights.read()["enabled"])

    def test_once_then_rollover_and_preserve_winner_on_tie(self):
        self.train()
        self.assertFalse(weights.check(w))
        self.assertFalse(weights.report(DAY))
        self.assertIn("24 separate", chat.learning.answer("Do you change your model weights?"))
        self.assertIn("kept", str(lessons.weight_results()))
        weights.rollover(self.book, NEXT, DAY)
        self.assertIsNone(self.plan(NEXT))
        self.book["history"] = [dict(day=NEXT, posted=False)]
        self.book["cycles"] = []
        self.assertEqual(self.plan(NEXT)["source"], DAY)
        with patch.object(weights, "date") as now:
            now.today.return_value = date.fromisoformat(NEXT)
            self.launch.return_value = self.receipt([PRIOR, ALL, ALL], NEXT)
            self.assertTrue(weights.check(w))
        self.assertEqual(weights.read()["active"]["constraints"]["proof"]["day"], DAY)
        self.assertIn("previous approach", weights.report(NEXT))
        self.assertEqual(len(weights.read()["history"]), 2)

    def test_warm_generation_and_pause_forget(self):
        self.train()
        engine = w.pm.PrivateModel("bolt", time.monotonic() + 10)
        engine._address = self.home / "sock"
        engine._stack = True
        engine._remaining = lambda: 8
        layer = self.home / "skill-0.gguf"
        with patch.object(weights.skills.model, "frozen"):
            layer.write_bytes(weights.layers()[0])
        with patch.object(weights.skills, "choose", return_value=True) as choose:
            question = "Format the list without Cedar."
            self.assertEqual(
                weights.apply(engine, question, []), ("constraints", cases.SKILLS["constraints"].checks[0])
            )
            self.assertIn(question, choose.call_args.args[1])
            self.assertIsNone(weights.apply(engine, "hello", []))
            layer.write_bytes(b"x" * layer.stat().st_size)
            self.assertIsNone(weights.apply(engine, question, []))
            self.assertEqual(choose.call_count, 1)
            self.book["always"] = False
            self.assertFalse(weights.layers())
            self.book["always"] = True
            self.assertIn("off", chat.life.handle("/life weights off"))
            self.assertFalse(weights.layers())
            self.assertTrue(w.nightly.forget())
            self.assertIsNone(weights.read())

    def test_corruption_fails_closed(self):
        self.train()
        record = weights.read()
        record["active"]["constraints"]["vector"] = "altered"
        w.lesson._write_private(records._NAME, record)
        self.assertEqual(weights.layers(), ())
        self.assertIn("can’t verify", weights.summary())
        self.assertEqual(lessons.weight_results(), ())

    def test_reply_uses_fixed_check_in_auto_only(self):
        engine = Mock()
        engine.generate.return_value = {
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "- Elm"}}]
        }
        check = cases.SKILLS["constraints"].checks[0]
        with (
            patch.object(chat, "HERE", self.home),
            patch.object(chat.models.Choice, "engine", return_value=engine),
            patch.object(chat.models, "remember"),
            patch.object(chat.models, "choose") as choose,
            patch.object(weights, "apply", return_value=("constraints", check)) as use,
        ):
            for key, auto in (("bolt", True), ("bolt", False), ("qwen", True)):
                choose.return_value = chat.models.Choice(key, auto)
                result = chat.respond(
                    chat.companion.BUBBLE + "Format as bullets. Keep only Elm.", None, [], lambda *_: None
                )
                self.assertEqual(result["text"], "- Elm")
                system = engine.generate.call_args.args[0][0]["content"]
                self.assertEqual(check in system, auto and key == "bolt")
        self.assertEqual(use.call_count, 1)

    def test_live_examples_must_match_worker(self):
        with w.capabilities.running("lesson.weights.constraints"):
            self.assertIsNone(lessons.live_step(w.capabilities.read()))
            with w.capabilities.running("local.weight_test"), w.capabilities.running("lesson.sample.test.n23"):
                keys = w.capabilities.read()
                step = lessons.live_step(keys)
                self.assertEqual(step.caption[2], "Case 23/24")
                self.assertIn("comparing", weights.summary())
                self.assertEqual(
                    lessons.active(Mock(topics=[], continuous=None), keys, step)[0].a, lessons.ACTIVE + "weight_test"
                )
                self.assertIsNone(lessons.live_step([*keys, "lesson.weights.evidence"]))
        self.assertIsNone(lessons.live_step(w.capabilities.read()))


if __name__ == "__main__":
    unittest.main()
