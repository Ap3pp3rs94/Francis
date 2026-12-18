"""Only temporary fixtures supply machine readings and the text-free activity trail."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_dgx_review as review


class SystemReview(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for module, name, path in (
            (review, "_PROC", "proc"),
            (review, "_SYS", "class"),
            (review, "_STATUS", "status.json"),
            (review, "_INSTALL", "app"),
            (review.activity, "ROOT", "activity"),
        ):
            self.enterContext(patch.object(module, name, self.root / path))
        self.disk = self.enterContext(patch.object(review.os, "statvfs", side_effect=OSError))
        self.gpu = self.enterContext(patch.object(review.subprocess, "run", side_effect=FileNotFoundError))
        self.cpu = self.enterContext(patch.object(review.os, "cpu_count", return_value=None))
        self.enterContext(patch.object(review, "time", SimpleNamespace(monotonic=lambda: 200.0)))
        self.enterContext(patch.object(review.activity, "_boot", return_value="test-boot"))
        self.enterContext(patch.object(review.activity, "_started", return_value=30))
        self.enterContext(patch.object(review.activity.time, "clock_gettime_ns", return_value=100_000_000_000))

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(value)
        path.chmod(0o600)
        return path

    def status(self, **changes):
        value = dict(
            kind="francis.linux_orb_adapter.status.v1",
            status="ready",
            updated_at=datetime.now(UTC).isoformat(),
            screen=[1200, 800],
            orb_center=[54, 54],
            tool_tip_offset=[2, 3],
            activity_last_refresh_mono=198.25,
            snapshot_error=False,
            renderer_reload_error=None,
            map_failed_frame_count=0,
            map_committed_frame_count=141,
            activity_refresh_count=5,
            private_label="secret",
            pid=54321,
        )
        self.write("status.json", json.dumps(value | changes))

    def trail(self, steps, token="test-boot"):
        phase, engine, stamp = steps[-1]
        self.write("activity/reply.json", json.dumps(["test-boot", [[phase, engine, 0, stamp, 123, 30, ""]]]))
        self.write("activity/reply-trail.json", json.dumps([token, 123, 30, stamp, steps]))

    def test_missing_probes_create_nothing(self):
        self.assertEqual(review.sample(), {})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_host_memory_filesystem_and_load(self):
        self.write("proc/meminfo", "MemTotal: 24576 kB\nMemFree: 0 kB\nMemAvailable: 10752 kB\n")
        self.write("proc/loadavg", "2.07 2.0 1.0 3/22 1324\n")
        self.disk.side_effect = None
        self.disk.return_value = SimpleNamespace(f_frsize=4096, f_blocks=8192, f_bavail=512, f_bfree=6000)
        self.cpu.return_value = 12
        self.assertEqual(
            review.sample(),
            dict(total_mib=24, free_mib=10, disk_free_mib=2, disk_total_mib=32, cpu_count=12, load_1m_x100=207),
        )
        self.disk.assert_called_once_with(review._INSTALL)

    def test_gpu_single_device_only_with_fixed_query_and_deadline(self):
        self.gpu.side_effect = None
        self.gpu.return_value.stdout = b"95, 61, 44.02\n"
        self.assertEqual(review.sample(), dict(gpu_percent=95, gpu_temp_c=61, gpu_mw=44020))
        args, opts = self.gpu.call_args
        self.assertEqual(args[0][0], "/usr/bin/nvidia-smi")
        self.assertFalse(opts.get("shell"))
        self.assertLessEqual(opts["timeout"], 2)
        self.assertNotIn("HOME", opts["env"])
        self.gpu.return_value.stdout = b"0, [N/A], [N/A]\n"
        self.assertEqual(review.sample(), {"gpu_percent": 0})
        for raw in (b"101, 999, nan", b"1, 45, 20\n2, 55, 22", b"bad", b"9" * 150):
            self.gpu.return_value.stdout = raw
            self.assertEqual(review.sample(), {})
        self.gpu.side_effect = review.subprocess.TimeoutExpired("query", 1.5)
        self.assertEqual(review.sample(), {})

    def test_omit_unknown_conflicting_and_out_of_range_readings(self):
        self.write("proc/meminfo", "MemTotal: 4096 kB\nMemAvailable: 8192 kB")
        self.write("proc/loadavg", "nan 0.00 0.00")
        self.cpu.return_value = True
        self.disk.side_effect = None
        self.disk.return_value = SimpleNamespace(f_frsize=4096, f_blocks=256, f_bavail=-1)
        self.assertEqual(review.sample(), dict(total_mib=4, disk_total_mib=1))
        self.write("proc/meminfo", "MemTotal: 4096 kB\nMemTotal: 1024 kB")
        self.assertEqual(review.sample(), dict(disk_total_mib=1))

    def test_temperature_requires_an_identifiable_sensor(self):
        for index, (label, value) in enumerate(
            (("CPU-therm", 54000), ("board", 99000), ("gpu", 999000), ("soc", 62000))
        ):
            self.write(f"class/thermal/thermal_zone{index}/type", label)
            self.write(f"class/thermal/thermal_zone{index}/temp", str(value))
        group = "class/hwmon/hwmon0/"
        for index, (label, value) in enumerate(
            (("GPU", 71300), ("CPU package", 56500), ("VRAM", 90000), ("GPU", "bad"))
        ):
            self.write(group + f"temp{index}_label", label)
            self.write(group + f"temp{index}_input", str(value))
        self.write(group + "temp8_label", "GPU")
        (self.root / group / "temp8_input").symlink_to(self.write("unrelated", "140000"))
        self.assertEqual(review.sample(), dict(cpu_temp_c=56, gpu_temp_c=71))

    def test_renderer_rejects_old_heartbeats_and_distinguishes_stale_snapshots(self):
        self.status()
        self.assertEqual(
            review.sample(),
            dict(
                failed_frame_count=0, committed_frame_count=141, refresh_count=5, renderer_stale=0, refresh_age_ms=1750
            ),
        )
        self.status(activity_last_refresh_mono=191)
        self.assertEqual(review.sample()["renderer_stale"], 1)
        self.status(snapshot_error=True)
        self.assertEqual(review.sample()["renderer_stale"], 1)
        self.status(renderer_reload_error="private diagnostic")
        self.assertEqual(review.sample()["renderer_stale"], 1)
        self.status(updated_at=(datetime.now(UTC) - timedelta(minutes=2)).isoformat())
        self.assertEqual(review.sample(), {})
        self.status(
            activity_last_refresh_mono=201,
            map_failed_frame_count=True,
            map_committed_frame_count=-5,
            activity_refresh_count="1",
        )
        self.assertEqual(review.sample(), {})

    def test_verified_turn_has_one_latency_and_age_without_message_data(self):
        steps = [
            ["reading", "", 94_000_000_000],
            ["thinking", "qwen", 94_500_000_000],
            ["answering", "qwen", 96_000_000_000],
            ["complete", "qwen", 96_125_000_000],
        ]
        self.trail(steps)
        before = {p: p.read_bytes() for p in review.activity.ROOT.iterdir()}
        expected = dict(reply_ms=2125, reply_age_ms=3875)
        self.assertEqual(review.sample(), expected)
        self.assertEqual(review.sample(), expected)
        self.assertEqual(before, {p: p.read_bytes() for p in review.activity.ROOT.iterdir()})
        self.trail(steps, token="previous boot")
        self.assertEqual(review.sample(), {})
        for incomplete in (steps[1:], steps[:-1], steps[::3], steps[:-1] + [["cancelled", "qwen", 96_125_000_000]]):
            self.trail(incomplete)
            self.assertEqual(review.sample(), {})

    def test_malformed_probe_cannot_hide_independent_results_or_escape_the_allowlist(self):
        self.cpu.return_value = 20
        self.write("status.json", "[" * 1025)
        self.write("proc/meminfo", "x" * 17000)
        with patch.object(review, "_disk", return_value=[("untrusted_name", 42), ("total_mib", 1.5)]):
            self.assertEqual(review.sample(), {"cpu_count": 20})


if __name__ == "__main__":
    unittest.main()
