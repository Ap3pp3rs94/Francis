"""Exercise simulations against disposable, synthetic state only."""

import os
from pathlib import Path
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_paper as paper


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.file = self.root / "paper.sqlite3"

    def run_command(self, command):
        result = paper.reply("/paper " + command, self.root)
        self.assertTrue(result.startswith("Paper simulation only."), result)
        self.assertLessEqual(len(result), 1800)
        return result

    def new(self, name="demo", amount="1000"):
        result = self.run_command("new " + name + " " + amount)
        self.assertIn("Created a simulated portfolio.", result)
        self.assertIn("net P&L $0.00", result)
        return result

    def rejected(self, command):
        result = self.run_command(command)
        self.assertIn("No change.", result)

    def test_only_direct_commands_and_help_without_storage(self):
        for text in (
            None,
            5,
            "",
            "buy demo SIM-X 1 1",
            "please /paper new demo 1",
            '"/paper new demo 1"',
            "/paperclip",
            " /paper new demo 1",
            "/PAPER new demo 1",
        ):
            self.assertIsNone(paper.reply(text, self.root))
        self.assertEqual(paper.reply("/paper", self.root), self.run_command("help"))
        self.assertIn("No simulations yet", self.run_command("compare"))
        self.assertIn("No simulations yet", self.run_command("show demo"))
        self.assertFalse(self.file.exists())

    def test_invalid_syntax_never_writes(self):
        for command in (
            "new",
            "new demo",
            "new 123 5",
            "new de/mo 5",
            "new demo 0",
            "new  demo 4",
            "new demo 1.001",
            "new demo 1.5 looks good",
            "new demo 05",
            "new demo -1",
            "new demo +1",
            "new demo 1,000",
            "new demo ١",
            "new demo nan",
            "new demo 1e9",
            "new demo 1\n/paper new demo 2",
            "new demo 1\t",
            "new demo " + "9" * 800,
        ):
            with self.subTest(command=command):
                self.rejected(command)
        self.assertFalse(self.file.exists())

    def test_buy_mark_sell_including_deposits_and_fees(self):
        self.new()
        self.run_command("fund DEMO 50")
        b = self.run_command("buy demo SIM-RED 4 25 1")
        self.assertIn("Cash $949.00 · funded $1,050.00 · fees $1.00", b)
        self.assertIn("value $1,049.00 · net P&L -$1.00", b)
        self.assertIn("net P&L $11.00", self.run_command("mark demo sim-red 28"))
        s = self.run_command("sell demo SIM-RED 2 28 1")
        self.assertIn("Realized $4.50 · unrealized $5.50", s)
        self.assertIn("net P&L $10.00", self.run_command("show demo"))
        self.run_command("sell demo SIM-RED 2 20 1")
        closed = self.run_command("show demo")
        self.assertNotIn("SIM-RED", closed)
        self.assertIn("Realized -$7.00 · unrealized $0.00", closed)
        self.assertIn("Cash $1,043.00", closed)

    def test_averaged_cost_partial_sales_and_integer_cents(self):
        self.new(amount="1.00")
        self.run_command("buy demo SIM-A 2 0.10 0.01")
        self.run_command("buy demo SIM-A 1 0.20")
        part = self.run_command("sell demo SIM-A 1 0.20")
        self.assertIn("Realized $0.06 · unrealized $0.13", part)
        self.assertIn("net P&L -$0.21", self.run_command("mark demo SIM-A 0"))
        final = self.run_command("sell demo SIM-A 2 0.10")
        self.assertIn("Realized -$0.01 · unrealized $0.00", final)

    def test_no_overdraft_shorting_real_symbols_or_duplicate_portfolio(self):
        self.new(amount="20")
        self.run_command("buy demo SIM-ABC 2 10")
        before = self.run_command("show demo")
        for command in (
            "buy demo SIM-A 1 1",
            "sell demo SIM-ABC 1 10 11",
            "sell demo SIM-ABC 3 10",
            "mark demo SIM-Z 10",
            "sell demo SIM-ABC 0 10",
            "buy demo SIM-ABC -1 1",
            "sell demo SIM-ABC 1.5 10",
            "sell demo SIM-ABC 1 10 -1",
            "sell demo SIM-ABC 1 0",
            "fund demo -10",
            "new Demo 50",
            "mark demo SIM-ABC -1",
            "fund other 5",
            "sell demo SIM-ABC 1 10 then",
            "sell demo SIM-ABC 1 10 0 1",
            "show demo now",
        ):
            with self.subTest(command=command):
                self.rejected(command)
                self.assertEqual(before, self.run_command("show demo"))
        self.run_command("fund demo 10")
        self.rejected("buy demo XYZ 1 10")
        self.rejected("buy demo SIM-A 1 10 0.01")
        self.assertIn("Cash $10.00", self.run_command("show demo"))

    def test_separate_prices_and_compare(self):
        self.new("blue")
        self.new("red", "200")
        self.run_command("buy blue SIM-1 2 10 3")
        self.run_command("buy red SIM-1 1 20")
        self.run_command("mark red SIM-1 5")
        report = self.run_command("compare")
        self.assertIn("blue · funded $1,000.00 · value $997.00 · net P&L -$3.00", report)
        self.assertIn("red · funded $200.00 · value $185.00 · net P&L -$15.00", report)
        self.assertIn("2 units × $10.00", self.run_command("show blue"))
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(list(self.root.iterdir()), [self.file])

    def test_bounded_holdings_cash_and_output(self):
        for i in range(8):
            self.new("a" + str(i), "999999999.99")
        self.rejected("new other 1")
        self.run_command("compare")
        for i in range(8):
            self.assertIn("Bought", self.run_command(f"buy a0 SIM-X{i} 1000000 1"))
        self.rejected("buy a0 SIM-X0 1 1")
        self.rejected("buy a0 SIM-X99 1 1")
        self.run_command("mark a0 SIM-X0 10000000")
        self.rejected("mark a0 SIM-X0 999999999.99")
        self.assertIn("1,000,000 units × $10,000,000.00", self.run_command("show a0"))

    def test_storage_rejects_public_or_linked_paths(self):
        self.new()
        before = self.file.read_bytes()
        self.root.chmod(0o755)
        self.assertIn("couldn’t verify", self.run_command("fund demo 100"))
        self.root.chmod(0o700)
        self.file.chmod(0o644)
        self.assertIn("couldn’t verify", self.run_command("fund demo 100"))
        self.file.chmod(0o600)
        other = self.root / "other"
        os.link(self.file, other)
        self.assertIn("couldn’t verify", self.run_command("fund demo 100"))
        self.file.unlink()
        self.file.symlink_to(other)
        self.assertIn("couldn’t verify", self.run_command("fund demo 100"))
        self.assertEqual(before, other.read_bytes())

    def test_sidecar_link_or_corrupt_database_fails_closed(self):
        self.new()
        link = self.root / "paper.sqlite3-wal"
        link.symlink_to(self.file)
        self.assertIn("couldn’t verify", self.run_command("fund demo 1"))
        link.unlink()
        self.file.write_bytes(b"not a simulation")
        self.assertIn("couldn’t verify", self.run_command("fund demo 1"))
        self.assertEqual(self.file.read_bytes(), b"not a simulation")

    def test_holding_failure_rolls_back_cash_and_fees(self):
        self.new()
        db = sqlite3.connect(self.file)
        with db:
            db.execute("CREATE TRIGGER refuse BEFORE INSERT ON holding BEGIN SELECT RAISE(ABORT,'fixture'); END")
        db.close()
        self.assertIn("couldn’t verify", self.run_command("buy demo SIM-X 1 30 1"))
        self.assertIn("Cash $1,000.00 · funded $1,000.00 · fees $0.00", self.run_command("show demo"))


if __name__ == "__main__":

    def offline(event, args):
        if event.startswith(("subprocess.", "socket.")) or event in ("os.system", "os.exec", "os.posix_spawn"):
            raise AssertionError("Unexpected external activity in simulation test")

    sys.addaudithook(offline)
    unittest.main(verbosity=2)
