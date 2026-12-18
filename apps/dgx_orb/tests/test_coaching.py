"""Codex may propose a reviewed comparison using only aggregate practice marks."""

from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_coach as c
import francis_nightly as n

FIRST = "011000011110"
SECOND = "010111111111"
FULL = "11" * 6
PART = "10" * 6
KEY = "v1.345"
WIN = dict(base=PART, scope=PART, source=FULL, check=PART, transfer=FULL)


def unchanged(bits):
    return dict.fromkeys(n.practice.STEPS, bits)


class Coaching(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        self.enterContext(patch.object(n.state, "ROOT", home / ".local/share/francis/life-journal"))
        self.enterContext(patch.object(n, "_permitted", return_value=True))
        self.enterContext(patch.object(n.signals, "relevant", return_value="numbers"))
        self.choose = self.enterContext(patch.object(n, "_choose", return_value=("numbers", "mismatch", 1, False)))
        self.check_ready = c._ready
        self.ready = self.enterContext(patch.object(c, "_ready", return_value=True))
        n.configure(True)
        n.set_continuous(True)
        self.assertTrue(c.enable(True))

    def begin(self):
        return n.begin_continuous(date.today())

    def save(self, run, qwen, bolt=None):
        run["scores"] = dict(qwen=dict(qwen), bolt=dict(bolt if bolt is not None else unchanged(FULL)))
        n.save_run(run)

    def no_request(self):
        result = c.request()
        self.assertEqual(set(result), {"status"})
        self.assertNotEqual(result["status"], "request")

    def request(self):
        self.save(self.begin(), unchanged(FIRST))
        self.save(self.begin(), unchanged(SECOND))
        result = c.request()
        self.assertEqual(result["status"], "request")
        return result

    def accepted(self):
        ticket = self.request()["ticket"]
        self.assertTrue(c.suggest(ticket, KEY))
        return ticket

    def test_brief_lock_contention_recovers_and_writes_only_once(self):
        args = ["--suggest", self.request()["ticket"], KEY]
        fd = n.state.lock(n._LOCK, create=False)
        with patch.object(c.time, "sleep", side_effect=lambda _: os.close(fd)) as wait:
            with patch.object(n, "_save", wraps=n._save) as save:
                self.assertEqual(c._response(args), ({"status": "queued"}, 0))
                self.assertEqual(c._response(args), ({"status": "declined"}, 0))
        wait.assert_called_once()
        save.assert_called_once()
        self.assertEqual(c.request(), {"status": "queued"})
        self.assertEqual(self.begin()["advice"], {"qwen": KEY})

    def test_command_defers_when_practice_stays_locked(self):
        args = ["--suggest", self.request()["ticket"], KEY]
        before = n.read()
        fd = n.state.lock(n._LOCK, create=False)
        try:
            result = subprocess.run(
                [sys.executable, "-IB", c.__file__, *args], capture_output=True, check=True, timeout=5
            )
        finally:
            os.close(fd)
        self.assertEqual(json.loads(result.stdout), {"status": "deferred"})
        self.assertEqual(result.stderr, b"")
        self.assertEqual(before, n.read())
        self.assertTrue(c.suggest(*args[1:]))

    def test_revocation_during_wait_prevents_writing(self):
        args = ["--suggest", self.request()["ticket"], KEY]
        fd = n.state.lock(n._LOCK, create=False)

        def revoke(_):
            os.close(fd)
            self.assertTrue(c.enable(False))

        with patch.object(c.time, "sleep", side_effect=revoke):
            self.assertEqual(c._response(args), ({"status": "declined"}, 0))
        self.assertEqual(c.request(), {"status": "off"})
        self.assertNotIn("proposal", n.read())

    def test_reply_writes_defer_both_steps_without_masking_invalid_state(self):
        import francis_dgx_review as probes
        import francis_practice_worker as worker

        args = ["--suggest", self.request()["ticket"], KEY]
        before = n.read()
        chat = worker.OrbMessages(Path.home() / "runtime").file
        self.enterContext(patch.object(n.state.sources, "CHAT", chat))
        self.enterContext(patch.object(worker, "_enabled", return_value=True))
        self.enterContext(patch.object(worker, "_allowed", return_value=True))
        self.enterContext(patch.object(probes, "read_live_status", return_value={"status": "ready"}))
        self.ready.side_effect = self.check_ready
        self.assertEqual(c.request()["status"], "request")
        journal = Path(str(chat) + "-journal")
        journal.touch(mode=0o600)
        for command in (["--request"], args):
            self.assertEqual(c._response(command), ({"status": "deferred"}, 0))
        journal.unlink()
        db = sqlite3.connect(chat)
        try:
            db.execute("BEGIN EXCLUSIVE")
            self.assertEqual(c._response(args), ({"status": "deferred"}, 0))
        finally:
            db.close()
        self.assertEqual(c.request()["status"], "request")
        journal.touch(mode=0o600)
        wal = Path(str(chat) + "-wal")
        wal.touch(mode=0o600)
        self.assertEqual(c._response(args), ({"status": "unavailable", "reason": "validation"}, 1))
        wal.unlink()
        os.utime(journal, (1, 1))
        self.assertEqual(c._response(args), ({"status": "unavailable", "reason": "validation"}, 1))
        self.assertTrue(journal.exists())
        self.assertEqual(before, n.read())

    def test_unconfirmed_save_and_storage_errors_never_report_queued_or_repeat_a_write(self):
        args = ["--suggest", self.request()["ticket"], KEY]
        before = n.read()
        for error, reason in (
            (None, "unverified"),
            (PermissionError("private path"), "storage"),
            (BlockingIOError("late write error"), "storage"),
            (sqlite3.OperationalError("private details"), "database"),
        ):
            with patch.object(n, "_save", side_effect=error) as save:
                self.assertEqual(c._response(args), ({"status": "unavailable", "reason": reason}, 1))
                save.assert_called_once()
            self.assertEqual(before, n.read())
        self.assertTrue(c.suggest(*args[1:]))

    def test_only_two_completed_missed_rounds_release_aggregate_marks(self):
        self.no_request()
        self.save(self.begin(), unchanged(FIRST))
        self.no_request()
        second = self.begin()
        self.save(second, unchanged(SECOND), {})
        self.no_request()
        self.save(second, unchanged(SECOND))
        result = c.request()
        self.assertEqual(set(result), {"status", "ticket", "skill", "engine", "misses", "exclude"})
        self.assertEqual(result["status"], "request")
        self.assertEqual((result["skill"], result["engine"]), ("numbers", "qwen"))
        self.assertEqual(result["misses"], [4, 2, 1])
        self.assertIs(type(result["ticket"]), str)
        self.assertTrue(result["ticket"])
        self.assertIs(type(result["exclude"]), list)
        self.assertTrue(all(n.methods.valid(k) for k in result["exclude"]))
        self.assertNotIn(KEY, result["exclude"])

    def test_holdout_values_cannot_steer_the_ticket(self):
        result = self.request()
        book = n.read()
        for r in book["cycles"]:
            r["scores"]["qwen"].update(check=FULL, transfer=FULL)
        n._save(book)
        self.assertEqual(c.request(), result)
        self.assertTrue(c.suggest(result["ticket"], KEY))

    def test_clean_base_or_verified_gain_does_not_request_help(self):
        self.save(self.begin(), unchanged(FIRST))
        self.save(self.begin(), dict(unchanged(FULL), check=PART, transfer=PART))
        self.no_request()
        self.save(self.begin(), unchanged(SECOND))
        self.save(self.begin(), WIN)
        self.no_request()

    def test_misses_must_repeat_in_the_same_category_for_the_same_engine(self):
        self.save(self.begin(), unchanged(SECOND))
        self.save(self.begin(), unchanged(PART), unchanged(SECOND))
        self.no_request()
        self.save(self.begin(), unchanged(FULL), unchanged(SECOND))
        offer = c.request()
        self.assertEqual((offer["engine"], offer["misses"]), ("bolt", [4, 0, 0]))
        self.assertTrue(c.suggest(offer["ticket"], KEY))
        self.assertEqual(self.begin()["advice"], {"bolt": KEY})

    def test_rejects_text_unknown_keys_stale_tickets_and_replay(self):
        result = self.request()
        ticket = result["ticket"]
        self.assertFalse(c.suggest(ticket + "x", KEY))
        for key in (
            "",
            "scope",
            "plain",
            "source",
            "v1.055",
            "v1.876",
            "v1.013\n",
            "do this instead",
            *result["exclude"],
        ):
            self.assertFalse(c.suggest(ticket, key))
        self.assertTrue(c.suggest(ticket, KEY))
        self.assertFalse(c.suggest(ticket, "v1.123"))
        self.assertEqual(self.begin()["advice"], {"qwen": KEY})

    def test_gates_disable_and_forget_cannot_activate_a_pending_key(self):
        ticket = self.request()["ticket"]
        self.ready.return_value = False
        self.no_request()
        self.assertFalse(c.suggest(ticket, KEY))
        self.ready.return_value = True
        self.assertTrue(c.suggest(c.request()["ticket"], KEY))
        self.assertTrue(c.enable(False))
        self.no_request()
        self.assertFalse(c.suggest(ticket, KEY))
        self.assertFalse(self.begin().get("advice"))
        n.forget()
        self.no_request()
        self.assertFalse(c.suggest(ticket, KEY))

    def test_no_retrofit_when_a_round_has_started(self):
        ticket = self.request()["ticket"]
        current = self.begin()
        self.no_request()
        self.assertFalse(c.suggest(ticket, KEY))
        self.assertEqual(n.continuous(), current)
        self.assertFalse(current.get("advice"))

    def test_disable_rotates_the_ticket_and_expiry_discards_the_offer(self):
        old = self.accepted()
        self.assertTrue(c.enable(False))
        self.assertTrue(c.enable(True))
        new = c.request()["ticket"]
        self.assertNotEqual(old, new)
        self.assertFalse(c.suggest(old, KEY))
        self.assertTrue(c.suggest(new, KEY))
        self.assertEqual(c.request(), {"status": "queued"})
        with patch.object(c.time, "time", return_value=c.time.time() + c._TTL + 1):
            self.assertFalse(self.begin().get("advice"))
        self.assertNotIn("proposal", n.read())

    def test_matching_round_freezes_one_engine_and_only_changes_the_source_slot(self):
        self.accepted()
        self.choose.return_value = ("evidence", "rotation", 0, False)
        unrelated = self.begin()
        self.assertFalse(unrelated.get("advice"))
        self.save(unrelated, unchanged(FULL))
        self.choose.return_value = ("numbers", "mismatch", 1, False)
        current = self.begin()
        self.assertEqual(current["advice"], {"qwen": KEY})
        expected = n.methods.instruction("numbers", KEY)
        for step in ("base", "check"):
            self.assertEqual(n.test_instruction(current, "qwen", step, WIN), "")
        self.assertEqual(n.test_instruction(current, "qwen", "scope", WIN), n.drills.TACTICS["numbers"]["scope"])
        self.assertEqual(n.test_instruction(current, "qwen", "source", WIN), expected)
        self.assertEqual(n.test_instruction(current, "qwen", "transfer", WIN), expected)
        local = n.methods.compose("numbers", PART, "")
        self.assertEqual(n.test_instruction(current, "bolt", "source", WIN), n.methods.instruction("numbers", local))
        for replacement in (None, {"qwen": "v1.012"}, {"bolt": KEY}):
            forged = deepcopy(current)
            if replacement is None:
                del forged["advice"]
            else:
                forged["advice"] = replacement
            with self.assertRaises(ValueError):
                n.save_run(forged)
        self.assertEqual(n.continuous(), current)

    def test_expired_ticket_cannot_requeue_the_same_advice(self):
        old = self.accepted()
        with patch.object(c.time, "time", return_value=c.time.time() + c._TTL + 2):
            self.assertNotEqual(c.request()["ticket"], old)
            self.assertFalse(c.suggest(old, KEY))

    def test_scores_only_controls_and_map_status(self):
        import francis_growth as growth
        import francis_life as life

        self.accepted()
        self.assertIn("suggestion", life.handle("What did Codex suggest?"))
        self.assertIn(n.methods.instruction("numbers", KEY), life.handle("What did Codex suggest?"))
        run = self.begin()
        self.save(run, {"base": PART}, {})

        def label():
            view = growth.decode(growth.project("", n.progress()))
            return " ".join(view.goals[0].describe())

        self.assertIn("comparing it locally", label())
        self.save(run, WIN)
        self.assertIn("adopted it", label())
        self.assertIn("adopted it", life.handle("/life coach"))
        self.assertIn(n.methods.instruction("numbers", KEY), life.handle("/life coach"))
        self.assertIn("stopped", life.handle("/life coach off"))
        self.assertEqual(c.request(), {"status": "off"})
        self.assertIn("Codex", life.handle("/life coach on"))

    def test_held_out_loss_visible_in_map_but_arbitrary_credit_is_rejected(self):
        import francis_growth as growth

        self.accepted()
        self.save(self.begin(), dict(WIN, transfer=PART))
        goal = n.progress()["goals"][0]
        self.assertEqual(goal[-1], "qwen.declined")
        for forged in ("qwen.adopted", "text", "qwen.testing", "bolt.invalid", True):
            with self.assertRaises(ValueError):
                growth._goals([[*goal[:-1], forged]])

    def test_win_requires_transfer_and_restores_exact_proof_without_ticket_or_prompt(self):
        ticket = self.accepted()
        run = self.begin()
        self.save(run, {k: v for k, v in WIN.items() if k != "transfer"})
        self.assertFalse(n.guidance("qwen", "", []))
        self.save(run, WIN)
        expected = n.methods.instruction("numbers", KEY)
        self.assertEqual(n.guidance("qwen", "", []), "\n" + expected)
        self.assertFalse(n.guidance("bolt", "", []))
        self.assertEqual(n._method(n.read(), "qwen", "numbers"), KEY)
        proof = str(n.read()["methods"]["qwen"]["numbers"])
        self.assertNotIn(ticket, proof)
        self.assertNotIn(expected, proof)
        following = self.begin()
        self.assertFalse(following.get("advice"))
        self.assertEqual(following["prior"]["qwen"], KEY)
        self.assertEqual(n.test_instruction(following, "qwen", "check", WIN), expected)

    def test_higher_total_losing_a_correct_detail_fails_and_is_not_retried(self):
        self.accepted()
        run = self.begin()
        damaged = "0" + "1" * 11
        self.save(run, dict(WIN, transfer=damaged))
        self.assertFalse(n.guidance("qwen", "", []))
        self.assertNotIn("numbers", n.read()["methods"]["qwen"])
        self.no_request()
        self.assertFalse(self.begin().get("advice"))

    def test_control_wins_a_training_tie_and_advice_cannot_claim_its_proof(self):
        self.accepted()
        run = self.begin()
        tie = dict(WIN, scope=FULL)
        self.assertEqual(n.test_instruction(run, "qwen", "transfer", tie), n.drills.TACTICS["numbers"]["scope"])
        self.save(run, tie)
        book = n.read()
        self.assertEqual(n._method(book, "qwen", "numbers"), "scope")
        proof = book["methods"]["qwen"]["numbers"]
        self.assertNotIn("advice", proof)
        proof["advice"] = KEY
        with self.assertRaises(ValueError):
            n._validate(book)

    def test_rejects_unreviewed_or_multiple_saved_suggestions(self):
        self.accepted()
        self.begin()
        book = n.read()
        run = book["cycles"][-1]
        for advice in ({}, {"qwen": KEY, "bolt": KEY}, {"qwen": "extra text"}, {"other": KEY}, {"bolt": "v1.111"}):
            run["advice"] = advice
            with self.assertRaises(ValueError):
                n._validate(book)
        run.update(advice={"qwen": KEY}, adaptive=False)
        with self.assertRaises(ValueError):
            n._validate(book)


if __name__ == "__main__":
    unittest.main()
