"""Offline checks against disposable writer-generated databases only."""

from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_paper as paper
import francis_ventures as ventures
import francis_work_snapshot as work


class WorkSnapshot(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(work, "ROOT", self.folder))
        self.ventures = self.folder / "ventures.sqlite3"
        self.paper = self.folder / "paper.sqlite3"

    def populate(self):
        for n in (1, 2, 3):
            fields = {k: f"Sensitive example {k} {n}" for k in ventures.FIELDS}
            self.assertTrue(ventures.add(self.folder, fields).startswith("Saved draft"))
        for command in ("log 1 100 0", "log 1 115 8", "log 2 30 0", "pause 2"):
            self.assertNotIn("couldn’t", ventures.reply("/venture " + command, self.folder))
        for command in (
            "new secretbook 7654",
            "new private 7654",
            "new unused 7654",
            "buy secretbook SIM-ONE 12 62",
            "buy private SIM-ONE 10 62",
            "buy private SIM-TWO 10 62",
        ):
            self.assertNotIn("No change", paper.reply("/paper " + command, self.folder))

    def files(self):
        return {p.name: (p.lstat().st_ctime_ns, p.read_bytes()) for p in self.folder.iterdir()}

    def test_missing_directory_and_stores_are_not_created(self):
        with patch.object(work, "ROOT", self.folder / "missing"):
            self.assertTrue(all("No saved" in line for line in work.snapshot()))
        self.assertTrue(all("No saved" in line for line in work.snapshot()))
        self.assertFalse(list(self.folder.iterdir()))

    def test_aggregate_only_one_immutable_read_per_store(self):
        self.populate()
        before = self.files()
        with patch.object(work.sqlite3, "connect", wraps=sqlite3.connect) as connect:
            drafts, simulations = work.snapshot()
        self.assertEqual(connect.call_count, 2)
        for call, path in zip(connect.call_args_list, (self.ventures, self.paper)):
            self.assertEqual(call.args, (path.as_uri() + "?mode=ro&immutable=1",))
            self.assertIs(call.kwargs["uri"], True)
        self.assertEqual(before, self.files())
        self.assertIn("3 total, 2 active, 1 paused", drafts)
        self.assertIn("2 with reported reviews, 1 with reported interest", drafts)
        self.assertIn("cannot confirm sales", drafts)
        self.assertIn("3 saved, 2 with open positions, 3 positions", simulations)
        self.assertIn("without timestamps", simulations)
        self.assertIn("Paper portfolios only", simulations)
        for line in (drafts, simulations):
            self.assertTrue(line.startswith("- **"))
            self.assertNotRegex(line.lower(), r"sensitive|secretbook|private|unused|sim-|7654|115|\$|#|\n")

    def test_untrusted_files_and_sidecars_isolate_the_affected_source(self):
        self.populate()
        drafts, simulations = work.snapshot()
        for suffix in ("-wal", "-shm", "-journal"):
            marker = self.ventures.with_name(self.ventures.name + suffix)
            marker.touch(mode=0o600)
            before = self.files()
            failed, intact = work.snapshot()
            self.assertIn("unavailable", failed)
            self.assertEqual(intact, simulations)
            self.assertEqual(before, self.files())
            marker.unlink()
        self.paper.chmod(0o644)
        self.assertEqual(work.snapshot()[0], drafts)
        self.assertIn("unavailable", work.snapshot()[1])
        self.paper.chmod(0o600)
        self.folder.chmod(0o755)
        self.assertTrue(all("unavailable" in line for line in work.snapshot()))

    def test_link_substitution_and_removal_do_not_restore_previous_counts(self):
        self.populate()
        backup = self.paper.rename(self.folder / "backup")
        self.paper.symlink_to(backup)
        self.assertIn("unavailable", work.snapshot()[1])
        self.paper.unlink()
        self.paper.hardlink_to(backup)
        self.assertIn("unavailable", work.snapshot()[1])
        self.paper.unlink()
        self.ventures.unlink()
        self.assertTrue(all("No saved" in line for line in work.snapshot()))

    def test_mismatching_reports_and_orphan_positions_are_unverified(self):
        self.populate()
        for path, sql in (
            (self.ventures, "DELETE FROM observation WHERE venture_id=1"),
            (self.paper, "UPDATE holding SET name='orphan' WHERE name='private'"),
        ):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("PRAGMA foreign_keys=OFF")
                db.execute(sql)
        self.assertTrue(all("unavailable" in line for line in work.snapshot()))

    def test_changed_during_read_and_invalid_database_are_unverified(self):
        self.populate()
        self.paper.write_bytes(b"invalid")
        original = work._ventures

        def change(db):
            result = original(db)
            self.ventures.touch()
            return result

        with patch.object(work, "_ventures", change):
            self.assertTrue(all("unavailable" in line for line in work.snapshot()))


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")):
            raise AssertionError("Offline tests only")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
