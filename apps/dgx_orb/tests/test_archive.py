"""Exercise the optional encrypted journal copy on mock mounts in disposable directories."""

import base64
import hashlib
import json
import os
import struct
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_archive as archive
import francis_life_state as state
import francis_tuning as tuning
import francis_nightly as nightly
import francis_discretion as timing

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:
    AESGCM = None


class JournalArchive(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(state, "ROOT", self.home / "journal"))
        state.ROOT.mkdir(mode=0o700)
        (state.ROOT / "work").mkdir(mode=0o700)
        self.mount = self.home / "removable drive"
        self.probe = self.enterContext(patch.object(archive.os.path, "ismount", return_value=True))
        self.folder = self.mount / "Francis/archive-v1"
        self.folder.mkdir(parents=True)
        self.marker = self.folder / "volume.id"
        self.config = state.ROOT / "archive.json"
        self.key = state.ROOT / "archive.key"
        self.settings = {"mount": str(self.mount), "volume": "a" * 32}
        self.config.write_text(json.dumps(self.settings))
        self.config.chmod(0o600)
        self.key.write_bytes(bytes(range(32)))
        self.key.chmod(0o600)
        self.marker.write_text(self.settings["volume"] + "\n")
        self.raw = b"# Evidence review\nPrivate fixture text\n"
        self.item, self.source = self.brief(self.raw)

    def brief(self, raw):
        digest = hashlib.sha256(raw).hexdigest()
        filename = f"review-{digest[:16]}.md"
        path = state.ROOT / "work" / filename
        path.write_bytes(raw)
        path.chmod(0o600)
        item = dict(
            status="saved",
            artifact=filename,
            digest=digest,
            plan="Check the fixture.",
            expected="An expectation.",
            observed="An observation.",
            verdict="Still open.",
            next="Check again.",
            when="A private timestamp",
        )
        return item, path

    def blobs(self):
        return [p for p in self.folder.iterdir() if p != self.marker]

    def reject(self):
        self.assertFalse(archive.store(self.item))
        self.assertIsNone(archive.read(self.item))

    def test_no_mount_no_marker_or_no_configuration_never_provisions_storage(self):
        self.probe.return_value = False
        self.reject()
        self.probe.return_value = True
        self.marker.write_text("b" * 32)
        self.reject()
        self.marker.unlink()
        self.reject()
        self.assertEqual(self.blobs(), [])
        self.folder.rmdir()
        self.reject()
        self.assertFalse(self.folder.exists())
        self.config.unlink()
        self.reject()
        self.assertFalse(self.config.exists())

    def test_key_and_config_must_be_private_and_well_formed(self):
        for path in (self.key, self.config):
            path.chmod(0o644)
            self.reject()
            path.chmod(0o600)
            alias = path.with_suffix(".alias")
            alias.hardlink_to(path)
            self.reject()
            alias.unlink()
        self.key.chmod(0o400)
        self.reject()
        self.key.chmod(0o600)
        for size in (0, 31, 33):
            self.key.write_bytes(bytes(size))
            self.reject()
        self.key.write_bytes(bytes(range(32)))
        for content in (
            "{}",
            "not json",
            json.dumps(dict(self.settings, volume="a" * 31)),
            json.dumps(dict(self.settings, mount="relative")),
            json.dumps(dict(self.settings, mount="/")),
            json.dumps(dict(self.settings, mount=str(self.mount) + "/.")),
            json.dumps(self.settings)[:-1] + ', "volume":"' + "a" * 32 + '"}',
        ):
            self.config.write_text(content)
            self.reject()
        self.assertEqual(self.blobs(), [])

    def test_symlinked_inputs_or_archive_directories_are_not_followed(self):
        for path in (self.config, self.key, self.source, self.marker, self.folder, self.folder.parent, self.mount):
            with self.subTest(path=path.name):
                target = path.rename(path.with_name("relocated"))
                path.symlink_to(target)
                self.reject()
                path.unlink()
                target.rename(path)
        self.assertEqual(self.blobs(), [])

    def test_only_a_verified_bounded_markdown_report_can_be_stored(self):
        for bad in (None, {}, dict(self.item, status="incomplete"), dict(self.item, artifact="../archive.key")):
            self.assertFalse(archive.store(bad))
            self.assertIsNone(archive.read(bad))
        for size in (0, 32769):
            item, _ = self.brief(b"x" * size)
            self.assertFalse(archive.store(item))
        self.source.write_bytes(b"changed")
        self.reject()
        # Re-read and hash the actual bytes even after the primary verifier returns.
        with patch.object(state, "work_file", return_value=self.source):
            self.assertFalse(archive.store(self.item))
        self.assertEqual(self.blobs(), [])

    def test_unavailable_crypto_never_falls_back_to_plaintext(self):
        with patch.dict(sys.modules, {"cryptography.hazmat.primitives.ciphers.aead": None}):
            self.reject()
        self.assertEqual(self.blobs(), [])

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_opaque_round_trip_idempotence_and_recovery_without_primary(self):
        # External filesystem mode bits are not a confidentiality guarantee.
        self.folder.chmod(0o777)
        self.marker.chmod(0o666)
        self.assertTrue(archive.store(self.item))
        (copy,) = self.blobs()
        self.assertRegex(copy.name, "^[a-f0-9]{64}$")
        self.assertNotEqual(copy.name, self.item["digest"])
        payload = copy.read_bytes()
        self.assertEqual(len(payload), 32798)
        for value in (self.raw, self.item["artifact"].encode(), self.item["digest"].encode(), b"Private fixture"):
            self.assertNotIn(value, payload)
        copy.chmod(0o666)
        self.assertTrue(archive.store(self.item))
        self.assertEqual(self.blobs(), [copy])
        self.assertEqual(copy.read_bytes(), payload)
        self.source.unlink()
        self.assertFalse(archive.store(self.item))
        self.assertEqual(archive.read(self.item), self.raw)
        self.probe.return_value = False
        self.assertIsNone(archive.read(self.item))
        self.probe.return_value = True
        self.marker.write_text("b" * 32)
        self.assertIsNone(archive.read(self.item))

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_tampering_swaps_and_hostile_existing_targets_are_never_replaced(self):
        self.assertTrue(archive.store(self.item))
        (one,) = self.blobs()
        raw = b"x" * 32768
        item, _ = self.brief(raw)
        self.assertTrue(archive.store(item))
        self.assertEqual(archive.read(item), raw)
        (two,) = [p for p in self.blobs() if p != one]
        payload = one.read_bytes()
        self.assertEqual(len(payload), two.stat().st_size)
        for bad in (
            payload[:-1],
            payload + b"x",
            bytes([payload[0] ^ 1]) + payload[1:],
            payload[:-1] + bytes([payload[-1] ^ 1]),
            two.read_bytes(),
        ):
            one.write_bytes(bad)
            self.reject()
            self.assertEqual(one.read_bytes(), bad)
        one.write_bytes(payload)
        self.key.write_bytes(b"z" * 32)
        self.assertIsNone(archive.read(self.item))
        self.key.write_bytes(bytes(range(32)))
        self.assertEqual(archive.read(self.item), self.raw)
        one.unlink()
        one.symlink_to(self.source)
        self.reject()
        self.assertEqual(self.source.read_bytes(), self.raw)
        self.assertTrue(one.is_symlink())

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_disconnection_before_publication_or_failed_link_leaves_no_fallback(self):
        def detach(_fd):
            self.probe.return_value = False

        with patch.object(os, "fsync", side_effect=detach):
            self.reject()
        self.assertEqual(self.blobs(), [])
        self.probe.return_value = True
        with patch.object(os, "link", side_effect=OSError("No hard links")):
            self.reject()
        self.assertEqual(self.blobs(), [])
        self.assertEqual(self.source.read_bytes(), self.raw)

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_success_requires_readback_of_the_published_bytes(self):
        publish = archive._publish

        def corrupt(*args):
            publish(*args)
            (copy,) = self.blobs()
            copy.write_bytes(b"corrupt")

        with patch.object(archive, "_publish", side_effect=corrupt):
            self.reject()

    def training(self, *, keep=True):
        self.enterContext(patch.object(tuning.calls.activity, "ROOT", self.home / "activity"))
        self.enterContext(patch.object(nightly, "_permitted", return_value=True))
        self.enterContext(patch.object(nightly, "read", return_value=dict(enabled=True, always=True)))
        self.day = "2026-03-10"
        self.next = "2026-03-11"
        self.vector = base64.b64encode(struct.pack("<4096f", 0.01, *([0.0] * 4095))).decode()
        scores = ["10" * 12, "11" * 12 if keep else "01" * 12]
        self.row = dict(
            day=self.day, source=self.day, topic="constraints", reason="feedback", count=1, total=0, scores=scores
        )
        active = {"constraints": dict(proof=self.row, vector=self.vector)} if keep else {}
        self.state = dict(
            enabled=True, id="a" * 32, first=self.day, retry=0, pending=None, history=[self.row], active=active
        )
        tuning.records._save(self.state)
        self.assertFalse(tuning.sync())
        self.assertTrue(tuning.configure(True))

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_training_bundle_is_opaque_and_reuses_only_verified_study_pairs(self):
        self.training()
        self.assertTrue(tuning.sync())
        self.assertFalse(tuning.sync())
        (copy,) = self.blobs()
        self.assertRegex(copy.name, "^[0-9a-f]{64}$")
        self.assertEqual(len(copy.read_bytes()), tuning._SIZE + 28)
        self.assertNotIn(b"constraints", copy.read_bytes())
        pack = tuning.recover(self.day, "constraints")
        self.assertEqual(pack["vector"], self.vector)
        self.assertEqual(pack["scores"], self.row["scores"])
        self.assertNotIn("feedback", json.dumps(pack))
        self.assertEqual(tuning.replay("constraints", self.day), "")
        self.assertEqual(tuning.replay("numbers", self.next), "")
        prior = tuning.replay("constraints", self.next)
        self.assertEqual(prior, self.day)
        today = tuning.cases.training(self.next, "constraints")
        mixed = tuning.cases.training(self.next, "constraints", prior)
        borrowed = set(mixed) - set(today)
        self.assertGreater(len(borrowed), 0)
        self.assertLessEqual(len(borrowed), 12)
        self.assertTrue(borrowed <= set(map(tuple, pack["study"])))
        self.assertFalse(set(mixed) & set(map(tuple, pack["exam"])))
        self.assertEqual(len(set(mixed)), 48)
        self.assertEqual(sum(b for _, b in mixed), 24)
        self.assertTrue(tuning.configure(False))
        self.assertFalse(tuning.replay("constraints", self.next))
        self.assertTrue(tuning.configure(True))
        self.assertTrue(nightly.forget())
        self.assertIsNone(tuning._read())
        self.assertIsNone(tuning.recover(self.day, "constraints"))

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_declined_weights_excluded_and_altered_archive_does_not_enter_training(self):
        self.training(keep=False)
        self.assertTrue(tuning.sync())
        self.assertEqual(tuning.recover(self.day, "constraints")["vector"], "")
        (copy,) = self.blobs()
        raw = bytearray(copy.read_bytes())
        raw[-1] ^= 1
        copy.write_bytes(raw)
        self.assertFalse(tuning.replay("constraints", self.next))
        self.assertFalse(tuning.sync())
        self.assertEqual(copy.read_bytes(), raw)
        self.assertEqual(tuning.records.read(), self.state)

    def test_missing_training_volume_backs_off_without_local_fallback(self):
        self.training()
        self.probe.return_value = False
        self.assertFalse(tuning.sync())
        self.assertEqual(self.blobs(), [])
        self.assertFalse(tuning._read()["entries"])
        self.assertIn("retry", tuning.status())
        self.assertEqual(tuning.records.read(), self.state)
        self.assertFalse(tuning.replay("constraints", self.next))

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_distinct_timing_key_and_verified_readback(self):
        self.training()
        scores = ["01" * 14, "11" * 14]
        test = dict(
            day=self.day, scores=scores, vector=self.vector, checksum=timing._digest([self.day, scores, self.vector])
        )
        timing._save(dict(id="b" * 32, enabled=True, cursor=0, last="", retry=0, decision="", test=test))
        self.assertTrue(tuning.sync())
        self.assertTrue(tuning.sync())
        self.assertEqual(len(self.blobs()), 2)
        with patch.object(timing, "read", return_value=None):
            self.assertEqual(tuning.recover(self.day, "timing")["vector"], self.vector)
        self.assertEqual(tuning.recover(self.day, "timing")["vector"], self.vector)
        self.assertIn("2 encrypted", tuning.status())
        timing.configure(False)
        self.assertIsNone(tuning.recover(self.day, "timing"))
        self.assertEqual(tuning.recover(self.day, "constraints")["vector"], self.vector)

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_unsuccessful_copy_yields_to_new_day_after_backoff(self):
        self.training(keep=False)
        self.state["history"].append(dict(self.row, day=self.next))
        tuning.records._save(self.state)
        with patch.object(tuning, "_copy", side_effect=ValueError):
            self.assertFalse(tuning.sync())
        self.assertFalse(tuning.sync())
        with patch.object(tuning.time, "time", return_value=tuning._read()["retry"] + 1):
            self.assertTrue(tuning.sync())
        self.assertIsNone(tuning.recover(self.day, "constraints"))
        self.assertIsNotNone(tuning.recover(self.next, "constraints"))

    @unittest.skipUnless(AESGCM, "optional AES-GCM unavailable")
    def test_disconnect_and_revocation_before_index_commit(self):
        self.training()
        publish = archive._publish

        def disable(*args):
            publish(*args)
            tuning.configure(False)

        with patch.object(archive, "_publish", side_effect=disable):
            self.assertFalse(tuning.sync())
        self.assertFalse(tuning._read()["entries"])
        self.assertTrue(tuning.configure(True))
        self.assertTrue(tuning.sync())
        self.assertEqual(len(self.blobs()), 1)
        self.marker.write_text("b" * 32)
        self.assertFalse(tuning.replay("constraints", self.next))


if __name__ == "__main__":
    unittest.main()
