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
