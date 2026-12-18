"""On-demand, same-user question about the current Linux Map selection.

No history or polling. The renderer only sends a fixed category and its
revision. Neither the node key nor any display text crosses this boundary.
"""

import hashlib
import os
import re
import socket
import struct
import sys
import time
import weakref

TOPICS = frozenset(
    "activity reply warmup model review prediction business board task blocked skills "
    "sessions schedule capabilities system map life lesson.numbers lesson.constraints lesson.correction "
    "lesson.reference lesson.evidence lesson.capability".split()
)


def _address(pid):
    return f"\0francis.map.focus.{os.getuid()}.{pid}"


def _peer(peer):
    pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    return pid if uid == os.getuid() else None


def _revision(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{12}", value)


def brief(key, revision):
    """Short, renderer-specific comparison token. No paths, node keys or text on the wire."""
    return "brief." + hashlib.sha256(f"{revision}/{key}".encode()).hexdigest()[:24]


def valid(topic):
    return isinstance(topic, str) and (topic in TOPICS or bool(re.fullmatch(r"brief\.[0-9a-f]{24}", topic)))


def read(status):
    """Accept only a fresh read_live_status result and the matching renderer."""
    if sys.platform != "linux" or not isinstance(status, dict):
        return None
    pid = status.get("pid")
    rev = status.get("renderer_revision")
    catalog = status.get("capability_catalog")
    stamp = status.get("activity_last_refresh_mono")
    if (
        type(pid) is not int
        or pid <= 0
        or not _revision(rev)
        or status.get("galaxy_open") is not True
        or status.get("galaxy_view") != "activity"
        or not isinstance(catalog, dict)
        or catalog.get("view") != "activity"
        or status.get("snapshot_error") is not False
        or status.get("renderer_reload_error")
        or type(stamp) not in (int, float)
        or not 0 <= time.monotonic() - stamp <= 6
    ):
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
            peer.settimeout(0.12)
            peer.connect(_address(pid))
            if _peer(peer) != pid:
                return None
            version, _, topic = peer.recv(64).decode("ascii").partition(" ")
            return topic if version == rev and valid(topic) else None
    except (OSError, UnicodeError, OverflowError):
        return None


class Channel:
    """The GTK loop answers local reads. Never receive commands or parse client data."""

    def __init__(self):
        self._listener = self._source = None

    def attach(self, feed, glib):
        if self._source is not None:
            glib.source_remove(self._source)
            self._listener.close()
            self._listener = self._source = None
        if sys.platform != "linux":
            return
        ref = weakref.ref(feed)

        def serve(*_):
            owner = ref()
            if owner is None:
                self._listener.close()
                self._listener = self._source = None
                return False
            try:
                with self._listener.accept()[0] as peer:
                    peer.setblocking(False)
                    rev, topic = owner.focus
                    if _peer(peer) and _revision(rev) and valid(topic):
                        peer.send(f"{rev} {topic}".encode("ascii"))
            except OSError:
                pass
            return True

        listener = None
        try:
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            listener.setblocking(False)
            listener.bind(_address(os.getpid()))
            listener.listen(2)
            self._listener = listener
            self._source = glib.io_add_watch(listener.fileno(), glib.PRIORITY_DEFAULT, glib.IO_IN, serve)
        except (AttributeError, OSError, TypeError, ValueError):
            if listener:
                listener.close()
            self._listener = None


channel = Channel()
