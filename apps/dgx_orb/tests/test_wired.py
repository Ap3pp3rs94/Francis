"""A private background result reaches Reply and its exact map selection once."""

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_focus as focus
import francis_initiative as initiative
import francis_life as life
import francis_notice as notice
from orb_message_store import OrbMessages

state = life.state


class Wired(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chat = OrbMessages(home / "runtime")
        self.settings = initiative.Initiative(self.chat.file.parent)
        self.settings.configure(chat_context=True)
        self.enterContext(patch.object(state, "ROOT", home / "journal"))
        self.enterContext(patch.object(state.sources, "CHAT", self.chat.file))
        self.enterContext(patch.object(life, "STOP", home / "STOP"))
        self.quiet = self.enterContext(patch.object(initiative, "_quiet", return_value=False))
        self.row = dict(
            kind="review",
            key="a" * 64,
            day="2026-01-02",
            fact="I reviewed ATOM signup and access. The public notice listed signup as closed on 2026-01-02.",
            outcome="",
        )
        self.rows = self.enterContext(patch.object(state.sources, "read", return_value=[self.row]))
        self.enterContext(patch.object(state.sources, "_reviews", return_value=[self.row]))
        self.enterContext(patch.object(life.routes, "summary", return_value="Timing"))
        with state.edit() as data:
            self.item = life.work._save(
                dict(
                    plan="private",
                    expected="private",
                    when="private",
                    observed="The homepage still lists signup as closed.",
                    verdict="private",
                    next="private",
                ),
                "atom-access",
                b"PRIVATE RESULT",
            )
            data.update(
                paused_at=0,
                work_enabled=True,
                history=[
                    dict(
                        source=state.version(self.row),
                        at=10,
                        engine="qwen",
                        possibility="Could this be different?",
                        check="Compare items.",
                        work=self.item,
                    )
                ],
            )

    def test_update_without_a_prompt_once_without_starting_a_turn(self):
        self.assertTrue(life.announce())
        self.assertFalse(life.announce())
        (row,) = self.chat.rows()
        self.assertEqual((row["author"], row["status"], row["reply_to"]), ("Francis", "ready", None))
        self.assertIn("ATOM", row["body"])
        self.assertNotIn("private", row["body"].replace("private access brief", "").lower())
        self.assertIsNone(self.chat.pending_question())
        self.assertIn("closure", life.handle("What did you learn?"))
        self.assertIn("closure", life.grounding("What about ATOM?"))
        self.assertEqual(life.grounding("Make a shopping list"), "")

    def test_waits_for_idle_and_respects_privacy_controls(self):
        self.quiet.return_value = True
        self.assertFalse(life.announce())
        self.quiet.return_value = False
        self.settings.configure(muted=True)
        self.assertFalse(life.announce())
        self.settings.configure(muted=False, chat_context=False)
        self.assertFalse(life.announce())
        self.settings.configure(chat_context=True)
        self.assertEqual(self.chat.rows(), [])
        self.chat.post_human("unfinished")
        self.assertFalse(life.announce())
        self.assertEqual(len(self.chat.rows()), 1)

    def test_removed_or_edited_source_deactivates_all_three_surfaces(self):
        key = "francis-brief-" + hashlib.sha256(self.item["artifact"].encode()).hexdigest()[:24]
        rev = "123456789abc"
        selected = ("brief", focus.brief(key, rev), rev)
        self.assertTrue(focus.valid(selected[1]))
        self.assertNotIn(key, selected[1])
        self.assertIn("ATOM", notice._brief(selected))
        self.assertNotIn("ATOM", notice._brief((*selected[:2], "abcdef012345")))
        state.work_file(self.item).write_text("Altered")
        self.assertFalse(life.announce())
        self.assertIn("no longer verified", notice._brief(selected))
        self.assertEqual(life.grounding("More on ATOM"), "")
        self.assertEqual(state.view(fresh=True)["entries"][0]["work"]["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
