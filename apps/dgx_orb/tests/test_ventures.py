"""Offline tests of the owner-only venture tracker. No integration, model or real data."""

from contextlib import closing
from html.parser import HTMLParser
import os
from pathlib import Path
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_ventures as v


def idea(i):
    return dict(
        name=f"Cut & Fold {i}",
        buyer=f"Owners of small paper shops in district {i}",
        problem="Inventory counts include scrap paper.",
        offer='A printed guide for marking "usable" and "scrap" pieces.',
        test="Sort a mock stack with and without the guide.",
        success="At least 8 out of 10 sample stacks are sorted correctly.",
    )


class StaticPage(HTMLParser):
    def handle_starttag(self, tag, attrs):
        assert tag in (
            "html",
            "head",
            "meta",
            "title",
            "style",
            "body",
            "main",
            "header",
            "h1",
            "h2",
            "p",
            "section",
            "footer",
        )
        for name, value in attrs:
            assert name in ("charset", "name", "content", "http-equiv", "lang")
            assert name != "http-equiv" or value == "Content-Security-Policy"


class Ventures(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = self.folder / "ventures.sqlite3"
        self.preview = self.folder / "offer-1.html"

    def ask(self, action=""):
        return v.reply(("/venture " + action).strip(), self.folder)

    def add(self, i=1):
        answer = v.add(self.folder, idea(i))
        self.assertTrue(answer.startswith(f"Saved draft #{i} ·"), answer)
        return answer

    def observations(self):
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT venture_id,views,interested FROM observation ORDER BY id").fetchall()

    def test_full_namespace_only(self):
        for text in (
            "/venture",
            "/venture list",
            "/VENTURE new an offer",
            " /venture help ",
            "/venture log 1 10 2",
            "/venture pause 1\nanything",
        ):
            self.assertTrue(v.is_command(text))
        for text in (None, "", "show /venture list", "/ventures", "/venture!", "/venture-new", '"/venture"'):
            self.assertFalse(v.is_command(text))
        for cmd in (
            "delete 1",
            "show 1; drop table",
            "pause 1 1 1",
            "log 1",
            "log 1 1 2 words",
            "pause 1\nanything",
            "log 1 -1 0",
            "pause 3 and resume 1",
            "list 0",
            "new a product",
        ):
            self.assertEqual(self.ask(cmd), v.HELP)
        self.assertFalse(list(self.folder.iterdir()))

    def test_no_side_effects_on_empty_folder(self):
        for cmd in ("", "show 1", "list", "pause 2", "resume 1", "log 1 1 1"):
            self.assertEqual(self.ask(cmd), v.EMPTY)
        self.assertEqual(v.summary(self.folder), v.EMPTY)
        self.assertFalse(list(self.folder.iterdir()))

    def test_private_static_preview_and_no_fake_results(self):
        result = self.add()
        self.assertIn(str(self.preview), result)
        self.assertIn("0 interested out of 0 reviewers", result)
        self.assertIn("No sales recorded here", result)
        self.assertIn(idea(1)["test"], result)
        self.assertIn(idea(1)["success"], result)
        self.assertFalse(self.observations())
        for p in (self.db, self.preview):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertEqual(p.stat().st_uid, os.getuid())
        page = self.preview.read_text()
        StaticPage().feed(page)
        for expected in (
            "Cut &amp; Fold 1",
            "&quot;usable&quot;",
            "PRIVATE DRAFT",
            "UNPUBLISHED",
            "default-src 'none'",
            "form-action 'none'",
            "collects no data",
            "no orders",
        ):
            self.assertIn(expected, page)
        for forbidden in ("<script", "http://", "https://", "url(", "mailto:", "<a ", "<form", "<input"):
            self.assertNotIn(forbidden, page)
        before = [(p.stat().st_mtime_ns, p.read_bytes()) for p in (self.db, self.preview)]
        for cmd in ("", "show #1", "list 1", "list 4", "show 20"):
            self.assertNotEqual(self.ask(cmd), v.UNAVAILABLE)
        self.assertEqual(before, [(p.stat().st_mtime_ns, p.read_bytes()) for p in (self.db, self.preview)])

    def test_bad_fields_rejected_before_storage(self):
        for invalid in (
            None,
            [],
            {},
            dict(idea(1), extra="no"),
            dict(idea(1), test=False),
            dict(idea(1), name="x" * 91),
            dict(idea(1), buyer="A" * 321),
        ):
            self.assertEqual(v.add(self.folder, invalid), v.INVALID)
        for value in (
            "",
            "   ",
            "red\nnew",
            "1234",
            "https://demo.invalid",
            "john@demo.invalid",
            "example.com/demo",
            "+1 (555) 234-5678",
            "123 Main Street",
            "Ms. Smith",
            "Local 127.0.0.1",
            "/home/contact/one",
            "mcp__write",
            "orb_operator_",
            "<script>alert(1)</script>",
            "email the shop",
            "collect names",
            "API key is abc",
            "javascript:alert(1)",
            "file:///etc/",
            "text\u200bwith control",
        ):
            with self.subTest(value=value):
                self.assertEqual(v.add(self.folder, dict(idea(1), test=value)), v.INVALID)
        self.assertFalse(list(self.folder.iterdir()))

    def test_duplicate_name_or_concept_is_deduplicated(self):
        self.add()
        self.ask("log 1 12 2")
        original = self.preview.read_bytes()
        for fields in (
            idea(1),
            dict(idea(2), name=" CUT--fold 1 "),
            dict(idea(1), name="Another title", test="New draft experiment"),
        ):
            result = v.add(self.folder, fields)
            self.assertTrue(result.startswith("Existing draft #1 ·"), result)
            self.assertIn("2 interested out of 12", result)
        self.assertFalse((self.folder / "offer-2.html").exists())
        self.assertEqual(self.preview.read_bytes(), original)
        self.add(2)

    def test_log_only_cumulative_distinct_counts(self):
        self.add()
        self.assertIn("10 distinct", self.ask("log 1 5 1"))
        self.assertIn("Unchanged", self.ask("log 1 5 1"))
        for command in (
            "log 1 5 6",
            "log 1 4 1",
            "log 1 1000001 0",
            "log 1 8 0",
            "log 1 sale 100",
            "log 2 10 1",
            "log 1 9 2 and pause 1",
            "log 1 9 2 john@example.org",
        ):
            self.assertNotIn("Recorded", self.ask(command))
        self.assertEqual(self.observations(), [(1, 5, 1)])
        self.assertIn("narrower", self.ask("log 1 10 1"))
        self.assertIn("manual pilot", self.ask("log 1 10 2"))
        self.assertEqual(self.observations(), [(1, 5, 1), (1, 10, 1), (1, 10, 2)])
        self.assertIn("2 interested out of 10", self.ask("show 1"))

    def test_priorities_pause_resume_and_untested(self):
        for i in range(1, 5):
            self.add(i)
        self.assertIn("#1 ·", self.ask())
        self.assertIn("Recheck", self.ask("log 4 10 0"))
        self.assertIn("#4 ·", self.ask())
        self.ask("log 3 4 0")
        self.assertIn("#3 ·", self.ask())
        self.ask("log 2 15 3")
        self.assertIn("#2 ·", self.ask())
        self.assertIn("3 with reported counts", self.ask())
        self.ask("pause #2")
        self.assertIn("#3 ·", self.ask())
        self.assertIn("Paused", self.ask("log 2 20 8"))
        self.assertIn("3 interested out of 15", self.ask("show 2"))
        for i in (1, 3, 4):
            self.ask(f"pause {i}")
        self.assertIn("All paused", self.ask())
        self.ask("resume 2")
        self.assertIn("#2 ·", self.ask())
        self.assertIn("1 active · 3 paused", self.ask())

    def test_private_paths_and_rollback_if_preview_unavailable(self):
        self.folder.chmod(0o755)
        self.assertEqual(v.add(self.folder, idea(1)), v.UNAVAILABLE)
        self.folder.chmod(0o700)
        decoy = self.folder / "untouched"
        decoy.write_text("original")
        self.preview.symlink_to(decoy)
        self.assertEqual(v.add(self.folder, idea(1)), v.UNAVAILABLE)
        self.assertEqual(decoy.read_text(), "original")
        self.assertTrue(self.preview.is_symlink())
        self.preview.unlink()
        self.add()
        self.db.chmod(0o644)
        self.assertEqual(self.ask("show 1"), v.UNAVAILABLE)
        self.db.chmod(0o600)
        another = self.folder / "linked"
        os.link(self.db, another)
        self.assertEqual(self.ask(), v.UNAVAILABLE)
        another.unlink()
        journal = self.folder / "ventures.sqlite3-journal"
        journal.symlink_to(decoy)
        self.assertEqual(self.ask("pause 1"), v.UNAVAILABLE)
        journal.unlink()
        self.assertIn("1 active", self.ask())

    def test_thousand_independent_private_offers_with_pagination(self):
        for i in range(1, 1002):
            self.add(i)
        self.assertEqual(len(list(self.folder.glob("offer-*.html"))), 1001)
        self.assertIn("1001 private drafts", self.ask())
        first, last = self.ask("list"), self.ask("list 101")
        self.assertIn("Page 1 of 101", first)
        self.assertNotIn("#11 ·", first)
        self.assertIn("Page 101 of 101", last)
        self.assertIn("#1001 ·", last)
        self.assertNotIn("#1000 ·", last)
        self.assertIn("1 to 101", self.ask("list 102"))
        self.ask("log 1001 20 7")
        self.assertIn("#1001 ·", self.ask())
        self.assertIn("7 interested out of 20", self.ask("show 1001"))
        self.assertIn("Existing draft #1001 ·", v.add(self.folder, idea(1001)))
        self.assertLess(len(first), 4000)


if __name__ == "__main__":

    def offline(event, fields):
        if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
            raise AssertionError("Unexpected external activity in venture tests")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
