"""Timing decisions are optional and yield to the person using Reply."""

import base64
from collections import namedtuple
from datetime import date
from pathlib import Path
import os
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "candidate"), str(root / "map")]
import francis_bolt_chat as chat  # noqa:E402
import francis_discretion as timing  # noqa:E402
import francis_practice_worker as w  # noqa:E402
import francis_capability_view as cap  # noqa:E402

model = timing.model
DAY = date.today().isoformat()
VECTOR = struct.pack("<4096f", 0.01, *([0.0] * 4095))
ALL = "1" * 28
WIN = dict(base="10" * 6, scope="11" * 6, source="10" * 6, check="10" * 6, transfer="11" * 6)
Node = namedtuple("Node", "key parent title detail kind epoch source", defaults=(0, None))


def proof():
    scores = ["0" + ALL[1:], ALL]
    vector = base64.b64encode(VECTOR).decode()
    return dict(day=DAY, scores=scores, vector=vector, checksum=timing._digest([DAY, scores, vector]))


class Weights(unittest.TestCase):
    def test_optimizer_and_adapter_only_change_the_two_choice_logits(self):
        vectors = [[1.0, sign] + [0.0] * (model.WIDTH - 2) for sign in (-1.0, 1.0)]
        weights = model.fit(vectors, [False, True], [0.0] * model.WIDTH)
        values = struct.unpack("<4096f", weights)
        self.assertLess(sum(x * y for x, y in zip(values, vectors[0])), 0)
        self.assertGreater(sum(x * y for x, y in zip(values, vectors[1])), 0)
        raw = model.adapter(weights)
        self.assertEqual(raw[:4], b"GGUF")
        self.assertEqual(raw[-model.VOCAB * 4 - len(weights) : -model.VOCAB * 4], weights)
        row = struct.unpack("<131072f", raw[-model.VOCAB * 4 :])
        self.assertEqual([(i, v) for i, v in enumerate(row) if v], [(model.YES, 0.5), (model.NO, -0.5)])
        for bad in (b"bad", bytes(len(weights)), struct.pack("<f", float("nan")) + weights[4:]):
            with self.assertRaises(ValueError):
                model.adapter(bad)

    def test_disjoint_examples_and_strict_acceptance(self):
        train = dict(model.examples(evaluation=False))
        checks = dict(model.examples(evaluation=True))
        self.assertEqual((len(train), len(checks)), (56, 28))
        self.assertTrue(set(train).isdisjoint(checks))
        self.assertFalse(timing.won([ALL, ALL]))
        self.assertTrue(timing.won(["0" + ALL[1:], ALL]))
        self.assertFalse(timing.won(["00" + ALL[2:], "110" + ALL[3:]]))
        i = list(checks.values()).index(False)
        self.assertFalse(timing.won(["0" * 28, ALL[:i] + "0" + ALL[i + 1 :]]))
        self.assertFalse(timing.won(["0" * 28, "1" * 24 + "0000"]))
        for params in (("private", "feedback", 1), ("reference", "message", 1), ("reference", "feedback", True)):
            with self.assertRaises((ValueError, KeyError)):
                model.prompt(*params)

    def test_native_choice_must_be_one_complete_token_with_matching_scale(self):
        session = model.Session(100, VECTOR)
        ok = dict(content="A", tokens_predicted=1, truncated=False)
        with patch.object(session, "_post", return_value=ok) as call:
            for apply in (False, True):
                self.assertTrue(session.choose("Synthetic", apply=apply))
                self.assertEqual(call.call_args.kwargs["lora"], [dict(id=0, scale=float(apply))])
            for bad in (dict(ok, content="Maybe"), dict(ok, truncated=True), dict(ok, tokens_predicted=2)):
                call.return_value = bad
                with self.assertRaises(ValueError):
                    session.choose("Synthetic")

    def test_malformed_layout_stops_before_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "model"
            target.write_bytes(b"other")
            with patch.object(model.pm, "_model_path", return_value=target), self.assertRaises(ValueError):
                model.frozen()


class Timing(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chat = w.OrbMessages(home / "runtime")
        self.settings = w.Initiative(self.chat.file.parent)
        self.settings.configure(chat_context=True)
        for obj, attr, value in (
            (w.state, "ROOT", home / "journal"),
            (w.state.sources, "CHAT", self.chat.file),
            (w.activity, "ROOT", home / "activity"),
            (w.nightly, "STOP", home / "stop"),
            (w.watcher, "STOP", home / "stop"),
            (w.models, "STATE_DIR", home / "models"),
        ):
            self.enterContext(patch.object(obj, attr, value))
        for obj, attr, value in (
            (w.state, "watching", True),
            (w.watcher, "_available", True),
            (w.pm, "_available", 100000),
            (w, "_quiet", False),
            (w.models, "read", "auto"),
        ):
            self.enterContext(patch.object(obj, attr, return_value=value))
        self.focus = self.enterContext(patch.object(timing, "_unoccupied", return_value=True))
        with w.state.edit() as journal:
            journal.update(paused_at=0, work_enabled=True)
        w.nightly.configure(True)
        w.nightly.set_continuous(True)
        self.assertIn("plan to train", chat.life.handle("/life timing on"))
        past = time.time() - 300
        os.utime(self.chat.file, (past, past))
        self.launch = self.enterContext(patch.object(timing, "_supervise", return_value=proof()))

    def train(self):
        self.assertTrue(timing.check(w, defer=False))
        self.assertIn("28 times", timing.summary())
        self.assertFalse(self.chat.rows())

    def gain(self):
        run = w.nightly.begin_continuous(date.today())
        run["scores"] = {"bolt": WIN, "qwen": dict.fromkeys(WIN, "11" * 6)}
        w.nightly.save_run(run)
        self.assertIsNotNone(timing._best(run))
        return run

    def test_status_and_live_capability_are_the_same_in_reply_and_map(self):
        registry = cap.index(tuple(cap.local_nodes(Node)))
        for key, phrase in timing._PHASES.items():
            with w.capabilities.running(key):
                edges = cap.active(registry, w.capabilities.read(), [], None)
                self.assertEqual([e.b for e in edges], ["cap-@" + key])
                self.assertEqual(chat.learning.answer("How do you decide when to speak up?"), phrase)
            self.assertFalse(cap.active(registry, w.capabilities.read(), [], None))
        self.train()
        for text in ("Do you change your model weights?", "How do you know when to interrupt me?", "/life timing"):
            response = chat.respond(chat.companion.BUBBLE + text, None, [], lambda _: None)
            self.assertEqual(response["text"], timing.summary())
        self.assertIn("28 times", chat.learning.grounding("Tell me about your weights", None))

    def test_once_and_followup_uses_own_verified_result(self):
        self.train()
        run = self.gain()
        self.launch.return_value = True
        self.assertTrue(timing.check(w, defer=False))
        self.assertEqual(timing.read()["decision"], "shared")
        note = timing.note(run)
        self.assertEqual([m["body"] for m in self.chat.rows()], [note])
        self.assertNotEqual(note, timing.note(dict(run, cycle=run["cycle"] + 1)))
        self.assertFalse(timing.check(w, defer=False))
        self.assertIn("Practice cycle", chat.learning._posted_gain(note))
        self.assertFalse(chat.learning._posted_gain(note + "?"))
        self.assertFalse(chat.learning.direct("Why did you tell me that?"))
        with patch.object(chat.learning, "_previous", return_value=(None, note)):
            self.assertIn("Practice cycle", chat.learning.answer("Why did you tell me that?", "test"))
        with patch.object(chat.learning, "_previous", return_value=("unrelated", "different")):
            self.assertIsNone(chat.learning.answer("Why did you tell me that?", "test"))
        self.assertIsNone(timing._job(w.nightly.read(), timing.read(), DAY))
        timing.configure(False)
        self.assertEqual(timing.read()["last"], DAY)
        w.nightly.forget()
        self.assertIsNone(timing.read())
        self.assertFalse(chat.learning._posted_gain(note))

    def test_ambiguous_delivery_does_not_bypass_daily_limit(self):
        self.train()
        self.gain()
        self.launch.return_value = True
        with patch.object(w, "_deliver", side_effect=OSError), self.assertRaises(OSError):
            timing.check(w, defer=False)
        self.assertEqual(timing.read()["last"], DAY)
        self.assertEqual(timing.read()["decision"], "")
        self.assertIsNone(timing._job(w.nightly.read(), timing.read(), DAY))

    def test_quiet_choice_retains_the_lesson_and_never_replays(self):
        self.train()
        run = self.gain()
        self.launch.return_value = False
        self.assertTrue(timing.check(w, defer=False))
        self.assertFalse(self.chat.rows())
        self.assertFalse(w.nightly.continuous()["posted"])
        self.assertEqual(timing.read()["cursor"], run["cycle"])
        self.assertIn("kept on the map", timing.summary())
        self.assertFalse(timing.check(w, defer=False))

    def test_focus_pressure_active_chat_and_revocation_preempt(self):
        self.assertFalse(timing.check(w, defer=True))
        self.focus.return_value = False
        self.assertFalse(timing.check(w, defer=False))
        self.focus.return_value = True
        with patch.object(w.pm, "_available", return_value=65535):
            self.assertFalse(timing.check(w, defer=False))
        self.launch.assert_not_called()
        self.train()
        self.gain()
        with patch.object(w, "_quiet", return_value=True):
            self.assertFalse(timing.check(w, defer=False))

        def revoke(*args):
            chat.life.handle("/life timing off")
            return True

        self.launch.side_effect = revoke
        self.assertTrue(timing.check(w, defer=False))
        self.assertFalse(self.chat.rows())
        self.assertFalse(timing.read()["enabled"])
        self.assertIsNone(timing.read()["test"])

    def test_chat_during_run_reaps_child_and_discards_output(self):
        child = Mock()
        child.poll.return_value = None
        child.__enter__ = lambda c: c
        child.__exit__ = lambda *args: False
        with (
            patch.object(timing.subprocess, "Popen", return_value=child),
            patch.object(timing, "_ready", return_value=False),
        ):
            self.assertIsNone(supervise(w, "train", timing.read(), w._chat_stamp()))
        child.terminate.assert_called_once()
        child.wait.assert_called_once()
        self.assertFalse(self.chat.rows())

    def test_tampering_and_silent_state_do_not_fall_back_to_unsolicited_reports(self):
        self.train()
        state = timing.read()
        state["test"]["vector"] = "changed"
        timing.practice._write_private(timing._NAME, state)
        self.assertIn("can’t verify", timing.summary())
        with (
            patch.object(w, "_share_gain") as share,
            patch.object(w, "tick") as tick,
            patch("francis_improvement.review", return_value=False),
        ):
            w.scheduled()
            share.assert_not_called()
            tick.assert_called_once_with(ongoing=True)


supervise = timing._supervise
if __name__ == "__main__":
    unittest.main()
