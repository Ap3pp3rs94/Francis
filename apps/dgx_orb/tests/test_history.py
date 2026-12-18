"""Exercise Reply continuity using disposable, synthetic conversation stores only."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

SOURCE = Path(__file__).resolve().parents[1] / "candidate"
sys.path.insert(0, str(SOURCE))
import francis_continuity as continuity  # noqa: E402
from orb_message_store import OrbMessages  # noqa: E402


class History(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = OrbMessages(self.root / "reply")

    def add(self, body, answer, store=None):
        db = store if store is not None else self.store
        item = db.post_human(body)
        db.settle(item["id"], reply=answer)
        return body, answer

    def read(self, body, fallback=()):
        current = self.store.post_human(body)
        before = self.store.file.read_bytes()
        result = continuity.recall(self.store.file, current["input_id"], body, list(fallback))
        self.assertTrue(self.store.file.read_bytes() == before, "Recall changed the message database")
        self.assertIsInstance(result, list)
        self.assertLessEqual(len(result), 16)
        self.assertLessEqual(sum(len(s.encode("utf-8")) for pair in result for s in pair), 12000)
        self.assertNotIn(body, [q for q, _ in result])
        return result

    def test_correction_crosses_old_five_pair_window_and_model_switches(self):
        original = self.add("Call the lantern project Cobalt.", "Cobalt it is.")
        self.add("/model qwen", "Qwen selected.")
        corrected = self.add("Correction, call the lantern project Marigold.", "I’ll use Marigold.")
        for i in range(7):
            self.add(f"Inventory line {i}", f"Checked line {i}.")
        self.add("Francis, switch to Flash Next", "Flash selected.")
        result = self.read("What is the current name of the lantern project?")
        self.assertIn(corrected, result)
        if original in result:
            self.assertLess(result.index(original), result.index(corrected))
        self.assertNotIn("selected.", str(result))

    def test_named_subject_recovers_an_older_pair_beyond_ui_rows(self):
        old = self.add(
            "The Project Windlass milestone is the violet prototype.",
            "We chose the violet prototype for Project Windlass.",
        )
        later = [self.add(f"Bicycle shipment {n} arrived.", f"Parcel number {n} arrived.") for n in range(24)]
        self.assertNotIn(old[0], [r["body"] for r in self.store.rows()])
        result = self.read("Which prototype did we pick for Project Windlass?", later[-5:])
        self.assertIn(old, result)
        self.assertIn(later[-1], result)
        source = [old, *later]
        indices = [source.index(pair) for pair in result]
        self.assertEqual(indices, sorted(set(indices)))

    def test_deleted_exchange_does_not_return_from_stale_fallback(self):
        keep = self.add("The lamp is green.", "Green confirmed.")
        forgotten = self.add("The Quartzbird prototype is blue.", "Quartzbird is blue.")
        shown = self.store.history(query="Quartzbird")
        self.assertTrue(shown.removable)
        self.store.forget_exchange(shown)
        self.assertEqual(self.read("What was the Quartzbird color?", [keep, forgotten]), [keep])

    def test_empty_authoritative_history_beats_stale_fallback(self):
        forgotten = self.add("Set the code word to Saffron.", "Saffron it is.")
        self.store.forget_exchange(self.store.history())
        self.assertEqual(self.read("What was the code word?", [forgotten]), [])

    def test_only_linked_completed_ordinary_turns_are_included(self):
        ordinary = self.add("What is the project color?", "Amber.")
        self.store.speak("An unsolicited notice.")
        question = self.store.ask("Should we review the latest change?", 60)
        self.store.post_human("A private answer.", expected_question=question)
        failed = self.store.post_human("Unconfirmed submission.")
        self.store.settle(failed["id"])
        with self.store._transaction() as db:
            event = self.store._append(db, "System", "Local status only.", "complete", input_id=uuid4().hex)
            self.store._append(db, "Francis", "Acknowledged local status.", reply_to=event)
        for text in ("/model", "/models", "/model auto", "/model bolt", "Use Qwen 27B", "Switch to Flash Next"):
            self.add(text, "A local control message.")
        latest = self.add("Is there a second color?", "Teal.")
        self.assertEqual(self.read("What colors did we choose?"), [ordinary, latest])

    def test_named_subject_brings_its_later_rename_and_no_unrelated_correction(self):
        base = self.add("The sailboat prototype is Copperfin.", "Understood.")
        self.add("What is 8 + 4?", "12.")
        renamed = self.add("We renamed Copperfin to Indigofox.", "Indigofox it is.")
        other = self.add("Correction, the dining chairs are blue.", "Blue it is.")
        for n in range(24):
            self.add(f"Inventory {n}", f"Item {n}.")
        result = self.read("Which sailboat did we choose?")
        self.assertIn(base, result)
        self.assertIn(renamed, result)
        self.assertNotIn(other, result)
        self.assertLess(result.index(base), result.index(renamed))

    def test_adjacent_correction_survives_command_and_intervening_chatter(self):
        self.add("The lighthouse is yellow.", "Yellow.")
        self.add("/model qwen", "Control message.")
        corrected = self.add("Actually make it blue instead.", "Blue.")
        for n in range(20):
            self.add(f"Inventory {n}", f"Item {n}.")
        self.assertIn(corrected, self.read("What color is the lighthouse?"))

    def test_short_name_change_is_scoped_to_explicit_address_and_respects_deletion(self):
        old = self.add("Call me Fox.", "Okay.")
        revised = self.add("Actually, call me Jay.", "Okay.")
        for i in range(19):
            self.add(f"Report {i}", "λ" * 790)
        query = "What should you call me?"
        current = self.store.post_human(query)
        self.assertIn(revised, continuity.recall(self.store.file, current["input_id"], query, []))
        self.store.settle(current["id"])
        self.store.forget_exchange(self.store.history(query="call me Jay"))
        result = self.read("What’s my name?", [old, revised])
        self.assertIn(old, result)
        self.assertNotIn(revised, result)

    def test_named_correction_beats_a_verbose_superseded_match(self):
        old = ("The lantern fixture has a yellow beam.", "灯" * 990)
        correction = ("Correction, the lantern is blue.", "Okay.")
        newest = ("Summarize.", "灯" * 2995)
        rows = [newest] + [(str(i), "sample") for i in range(15)] + [correction, old]
        result = continuity._select(rows, "Which yellow beam did we use for the lantern fixture?")
        self.assertEqual(result[-1], newest)
        self.assertIn(correction, result)
        self.assertNotIn(old, result)

    def test_large_turns_cannot_hide_an_older_renaming_chain(self):
        original = self.add("Name the sailboat prototype.", "I suggest Copperfin. " + "灯" * 930)
        self.add("/model qwen", "Control response")
        change = self.add("We renamed Copperfin to Indigofox.", "Indigofox.")
        self.add("Who discovered helium?", "Several researchers.")
        latest = self.add("Rename Indigofox to Juniper.", "Juniper it is.")
        other = self.add("Actually, rename the bicycle prototype to Cobalt instead.", "Cobalt.")
        for i in range(18):
            recent = self.add(f"Batch {i}", "λ" * 790)
        self.add("/model flash", "Control response")
        result = self.read("What did we call the sailboat prototype?")
        self.assertEqual(result[:3], [original, change, latest])
        self.assertEqual(result[-1], recent)
        self.assertNotIn(other, result)

    def test_follow_up_inherits_a_named_topic_after_mixed_work(self):
        base = self.add("The lighthouse uses an amber light.", "Amber.")
        update = self.add("Actually make it blue.", "Blue.")
        other = self.add("Correction, the cabin roof should be red.", "Red.")
        for i in range(18):
            self.add(f"Waiting room item {i}", "Details.")
        prior = self.add("Back to the lighthouse.", "We were deciding on the fixture.")
        self.add("/model qwen", "Control response")
        result = self.read("Keep going.")
        self.assertEqual(result[:2], [base, update])
        self.assertEqual(result[-1], prior)
        self.assertNotIn(other, result)

    def test_pronoun_can_refer_to_a_subject_in_the_latest_reply(self):
        old = self.add("We chose teak for the Windlass handle.", "Teak it is.")
        other = self.add("Correction, the table should use pine.", "Pine.")
        for i in range(19):
            self.add(f"Inventory row {i}", "Checked.")
        last = self.add("Which one did we pick?", "Windlass.")
        self.add("/model bolt", "Control")
        result = self.read("Explain that.")
        self.assertIn(old, result)
        self.assertEqual(result[-1], last)
        self.assertNotIn(other, result)

    def test_an_unrelated_correction_does_not_attach_via_shared_words_or_private_commands(self):
        original = self.add("The lighthouse project is blue.", "Keep it blue.")
        unrelated = self.add("Actually use blue for the piano project instead.", "Fine.")
        second = self.add("The lighthouse is on the coast.", "I see it.")
        self.add("/venture new PRIVATE", "A private draft")
        indirect = self.add("Actually rename it to Bamboo.", "Bamboo.")
        for i in range(19):
            self.add(f"Inventory row {i}", "Checked.")
        result = self.read("Tell me more about the lighthouse project.")
        self.assertIn(original, result)
        self.assertIn(second, result)
        self.assertNotIn(unrelated, result)
        self.assertNotIn(indirect, result)
        self.assertNotIn("PRIVATE", str(result))

    def test_oversized_context_does_not_trade_the_latest_reply_for_an_old_goal(self):
        direction = continuity.direction
        aim = (
            "/goal new",
            "My aim is to test the lamp.\n\nFirst, I’d try a shade. I’ll know it’s working when it dims.",
        )
        newest = ("Any update?", "灯" * 3995)
        filler = [(str(i), "sample") for i in range(20)]
        thread = direction.Thread()
        result = continuity._select([newest, *filler, aim], "Tell me more about your aim.", thread)
        self.assertEqual(thread.current, aim)
        self.assertEqual(result[-1], newest)
        self.assertNotIn(aim, result)
        self.assertLessEqual(sum(len(x.encode()) for pair in result for x in pair), 12000)
        small = ("Anything else?", "Check the lamp.")
        result = continuity._select([small, *filler, aim], "Tell me more about your aim.", direction.Thread())
        self.assertIn(aim, result)
        self.assertEqual(result[-1], small)
        closed = [small, *filler, ("/goal done", direction.FINISHED), aim]
        self.assertNotIn(aim, continuity._select(closed, "Tell me more about your aim.", direction.Thread()))

    def test_explicit_new_topic_does_not_restore_an_unrelated_aim(self):
        aim = (
            "/goal new",
            "My aim is to test the lamp.\n\nFirst, I’d try a shade. I’ll know it’s working when it dims.",
        )
        current = ("Compare sailboat hinges.", "Try the stainless hinge.")
        rows = [current, *((str(i), "sample") for i in range(20)), aim]
        for prompt in ("Keep going.", "What about the sailboat?"):
            self.assertNotIn(aim, continuity._select(rows, prompt, continuity.direction.Thread()))

    def test_real_reply_is_paired_by_id_not_proximity(self):
        question = "Which file should we use?"
        item = self.store.post_human(question)
        self.store.speak("Unrelated background message.")
        self.store.settle(item["id"], reply="Use the latest draft.")
        self.assertEqual(self.read("Repeat that answer."), [(question, "Use the latest draft.")])

    def test_matching_input_uses_specific_store_only(self):
        another = OrbMessages(self.root / "other")
        wrong = self.add("Color for the Delta display?", "Black.", another)
        right = self.add("Color for the Delta display?", "White.")
        self.assertEqual(self.read("What is the Delta display color?", [wrong]), [right])

    def test_wrong_identifier_body_or_completed_input_uses_filtered_fallback(self):
        self.add("Unrelated source.", "This should stay out.")
        item = self.store.post_human("What did we decide?")
        keep = ("How many boxes?", "Seven.")
        fallback = [("/model qwen", "Control message."), keep]
        for ident, text in ((uuid4().hex, item["text"]), (item["input_id"], "Different text")):
            with self.subTest(ident=ident, text=text):
                self.assertEqual(continuity.recall(self.store.file, ident, text, fallback), [keep])
        self.store.settle(item["id"], reply="A completed answer.")
        self.assertEqual(continuity.recall(self.store.file, item["input_id"], item["text"], fallback), [keep])

    def test_missing_store_uses_filtered_fallback_without_creating_database(self):
        path = self.root / "conversation" / "messages.sqlite3"
        pair = ("What color was it?", "Violet.")
        fallback = [("Switch to Qwen 27B", "Control response."), pair, ("/model", "Settings.")]
        self.assertEqual(continuity.recall(path, uuid4().hex, "Continue.", fallback), [pair])
        self.assertFalse(path.exists())

    def test_utf8_budget_preserves_whole_pairs_and_newest_turn(self):
        pairs = [self.add(f"Batch {n} " + "灯" * 320, f"Result {n} " + "☀" * 640) for n in range(9)]
        self.assertGreater(sum(len(s.encode("utf-8")) for p in pairs for s in p), 12000)
        result = self.read("What was the latest batch?")
        self.assertIn(pairs[-1], result)
        self.assertTrue(all(p in pairs for p in result))


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
            raise AssertionError("Unexpected external activity in history test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
