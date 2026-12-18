"""Rehearse the DGX packaging step without touching a desktop deployment."""

import contextlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from install import SOURCE, stage


class Staging(unittest.TestCase):
    def test_isolated_install_and_check(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(None):
            target = Path(folder) / "candidate"
            self.assertEqual(stage(target, create=True), len(list(SOURCE.glob("*.py"))))
            self.assertEqual(stage(target, create=False), len(list(target.glob("*.py"))))
            with self.assertRaises(FileExistsError):
                stage(target, create=True)
            changed = target / "francis_direction.py"
            changed.write_text("# local edit")
            with self.assertRaises(ValueError):
                stage(target, create=False)
            self.assertEqual(changed.read_text(), "# local edit")


if __name__ == "__main__":
    unittest.main()
