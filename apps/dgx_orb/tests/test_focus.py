"""The Map answers only an on-demand category query by its own user."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import select
import sys
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "candidate"))
import francis_focus as focus  # noqa: E402

REV = "123456789abc"


def status(**extras):
    return (
        dict(
            pid=os.getpid(),
            galaxy_open=True,
            galaxy_view="activity",
            capability_catalog={"view": "activity"},
            activity_last_refresh_mono=time.monotonic(),
            snapshot_error=False,
            renderer_revision=REV,
        )
        | extras
    )


class Channel(unittest.TestCase):
    def setUp(self):
        self.feed = Mock(focus=(REV, "business"))
        self.glib = Mock()
        self.channel = focus.Channel()
        self.channel.attach(self.feed, self.glib)
        self.addCleanup(self.close)

    def close(self):
        if self.channel._listener:
            self.channel._listener.close()

    def request(self, **extras):
        serve = self.glib.io_add_watch.call_args.args[-1]
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(focus.read, status(**extras))
            self.assertTrue(select.select([self.channel._listener], [], [], 1)[0])
            self.assertTrue(serve())
            return task.result(timeout=1)

    def test_only_fresh_category_not_a_node_key(self):
        self.assertEqual(self.request(), "business")
        self.feed.focus = (REV, "private title")
        self.assertIsNone(self.request())
        self.feed.focus = (REV, None)
        self.assertIsNone(self.request())
        self.feed.focus = (REV, "blocked")
        self.assertIsNone(self.request(renderer_revision="abcdef000000"))
        self.assertEqual(self.request(), "blocked")

    def test_replacement_retires_prior_socket_and_callback(self):
        old = self.channel._listener
        replacement = Mock(focus=(REV, "prediction"))
        self.channel.attach(replacement, self.glib)
        self.glib.source_remove.assert_called_once()
        self.assertEqual(old.fileno(), -1)
        self.assertEqual(self.request(), "prediction")

    def test_wrong_peer_is_not_trusted_in_either_direction(self):
        with patch.object(focus, "_peer", return_value=None):
            self.assertIsNone(self.request())
        with patch.object(focus, "_peer", side_effect=lambda sock: os.getpid() if sock.getsockname() == "" else None):
            self.assertIsNone(self.request())

    def test_failed_endpoint_and_stale_or_compact_status_yield_nothing(self):
        with patch.object(focus.socket, "socket", side_effect=AssertionError("no lookup")):
            for change in (
                {"galaxy_open": False},
                {"galaxy_view": "compact"},
                {"snapshot_error": True},
                {"pid": True},
                {"capability_catalog": {"view": "domains"}},
                {"renderer_reload_error": "SyntaxError"},
                {"activity_last_refresh_mono": time.monotonic() - 7},
                {"activity_last_refresh_mono": float("nan")},
                {"activity_last_refresh_mono": time.monotonic() + 3},
            ):
                self.assertIsNone(focus.read(status(**change)))
        self.close()
        self.assertIsNone(focus.read(status()))


if __name__ == "__main__":
    unittest.main()
