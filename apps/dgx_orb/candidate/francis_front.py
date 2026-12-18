"""One bounded local X11 reading for a deliberate Presence visit.

The caller verifies the desktop session, policy and AT-SPI binding. The active
window is a hint only. It cannot authorize interaction. Never log or persist
these identifiers. Only a digest of the exact UTF-8 title leaves the child.
"""

from dataclasses import astuple, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


@dataclass(frozen=True)
class Front:
    xid: int
    pid: int
    start: str
    wm_class: tuple[str, str]
    bounds: tuple[int, int, int, int]
    frame: str
    title_hash: str


def _require(ok):
    if not ok:
        raise ValueError("Unverified foreground window")


def _auth(display, path):
    _require(
        type(display) is str and re.fullmatch(r":[0-9]{1,5}", display) and type(path) is str and os.path.isabs(path)
    )
    info = os.lstat(path)
    _require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == os.getuid()
        and info.st_mode & 0o400
        and not info.st_mode & 0o077
        and info.st_size > 0
    )
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def _decode(raw):
    _require(len(raw) <= 512)
    xid, pid, start, pair, bounds, frame, title_hash = json.loads(raw)
    _require(
        type(xid) is int
        and 0 < xid < 2**32
        and type(pid) is int
        and 1 < pid < 2**31
        and re.fullmatch("[0-9]{1,20}", start)
        and type(pair) is list
        and len(pair) == 2
        and all(re.fullmatch("[a-z0-9_.-]{1,64}", part) for part in pair)
        and type(bounds) is list
        and len(bounds) == 4
        and all(type(v) is int and -32768 <= v <= 32768 for v in bounds)
        and min(bounds[2:]) > 0
        and (frame == "" or re.fullmatch(r"_NET_FRAME_EXTENTS\(CARDINAL\) = [0-9]{1,4}(, [0-9]{1,4}){3}", frame))
        and re.fullmatch("[0-9a-f]{64}", title_hash)
    )
    return Front(xid, pid, start, tuple(pair), tuple(bounds), frame, title_hash)


def front(binding) -> Front | None:
    """Use on a worker. A missing, transient or ambiguous window returns None."""
    try:
        display, path = binding.display, binding.xauthority
        before = _auth(display, path)
        attrs = ("auth_device", "auth_inode", "auth_mtime_ns", "auth_size")
        _require(all(getattr(binding, key, value) == value for key, value in zip(attrs, before)))
        # A broken X connection can terminate an Xlib process. Never load it
        # here on behalf of the Home process, and never inherit an ambient X.
        worker = subprocess.run(
            ["/usr/bin/python3", "-IBS", str(Path(__file__).resolve()), "--read", display, path],
            cwd="/",
            timeout=0.75,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            close_fds=True,
            env=dict(PATH="/usr/bin:/bin", LC_ALL="C", LANG="C", DISPLAY=display, XAUTHORITY=path),
        )
        _require(worker.returncode == 0 and before == _auth(display, path))
        return _decode(worker.stdout)
    except (OSError, AttributeError, TypeError, ValueError, RecursionError, subprocess.SubprocessError):
        return None


def _start(pid):
    _require(1 < pid < 2**31)
    process = Path("/proc") / str(pid)
    _require(process.stat().st_uid == os.getuid())
    with (process / "stat").open("rb") as source:
        fields = source.read(4096).rsplit(b")", 1)[-1].split()
    _require(len(fields) >= 20 and fields[0] not in (b"Z", b"X") and fields[19].isdigit())
    return fields[19].decode("ascii")


def _selected(x, match):
    # Read titles only within the named process, never other applications.
    pid, title_hash, name = match
    managed = x.prop(x.root, "_NET_CLIENT_LIST", "WINDOW", 32, 128)
    _require(0 not in managed and len(set(managed)) == len(managed))
    hits = []
    for client in managed:
        if x.prop(client, "_NET_WM_PID", "CARDINAL", 32, 1, optional=True) != (pid,):
            continue
        title = x.prop(client, "_NET_WM_NAME", "UTF8_STRING", 8, 640)
        if hashlib.sha256(title).hexdigest() == title_hash:
            hits.append(client)
    _require(len(hits) == 1)
    point = _point(x, hits[0])
    _require((point.pid, point.title_hash, point.wm_class) == (pid, title_hash, (name, name)))
    shadows = x.prop(point.xid, "_GTK_FRAME_EXTENTS", "CARDINAL", 32, 4, optional=True)
    _require(not shadows or (len(shadows) == 4 and min(shadows) >= 0 and max(shadows) <= 1024))
    return point, shadows


def _read(x):
    # Some Xfwm builds return a zero-padded XID on 64-bit systems.
    current = x.prop(x.root, "_NET_ACTIVE_WINDOW", "WINDOW", 32, 2)
    _require(len(current) == 1 or len(current) == 2 and current[1] == 0)
    client = current[0]
    managed = x.prop(x.root, "_NET_CLIENT_LIST", "WINDOW", 32, 128)
    _require(client not in (0, x.root) and client in managed and 0 not in managed and len(managed) == len(set(managed)))
    point = _point(x, client)
    _require(x.prop(x.root, "_NET_ACTIVE_WINDOW", "WINDOW", 32, 2) == current)
    return point


def _point(x, client):
    (pid,) = x.prop(client, "_NET_WM_PID", "CARDINAL", 32, 1)
    start = _start(pid)
    raw = x.prop(client, "WM_CLASS", "STRING", 8, 130)
    _require(re.fullmatch(rb"[a-zA-Z0-9_.-]{1,64}\0[a-zA-Z0-9_.-]{1,64}\0", raw))
    pair = tuple(part.lower() for part in raw[:-1].decode("ascii").split("\0"))
    bounds = x.geometry(client)
    frame = x.prop(client, "_NET_FRAME_EXTENTS", "CARDINAL", 32, 4, optional=True)
    _require(not frame or (len(frame) == 4 and max(frame) <= 1024))
    text = "_NET_FRAME_EXTENTS(CARDINAL) = " + ", ".join(map(str, frame)) if frame else ""
    states = x.prop(client, "_NET_WM_STATE", "ATOM", 32, 64, optional=True)
    _require(x.atom("_NET_WM_STATE_HIDDEN") not in states)
    title = x.prop(client, "_NET_WM_NAME", "UTF8_STRING", 8, 640)
    name = title.decode("utf-8")
    _require(0 < len(name) <= 160 and name.isprintable())
    _require(_start(pid) == start)
    return Front(client, pid, start, pair, bounds, text, hashlib.sha256(title).hexdigest())


def _stable(x, match=None):
    def read():
        return _read(x) if match is None else _selected(x, match)

    first = read()
    _require(first == read())
    return first


def screen_bounds(display, pid, title, object_path, reported):
    # Called only by disposable helpers with an explicit desktop binding.
    # GTK4 can report window-local (0,0) even for CoordType.SCREEN. Do not
    # translate any other disagreement, infer scaling, or use this for input.
    from orb_window_identity import valid_path

    _require(valid_path(object_path, observation=True) and not valid_path(object_path))
    _require(os.environ["DISPLAY"] == display)
    auth = os.environ["XAUTHORITY"]
    before = _auth(display, auth)
    name = {"Calculator": "gnome-calculator", "TextEditor": "gnome-text-editor"}[object_path.split("/")[3]]
    match = (pid, hashlib.sha256(title.encode("utf-8")).hexdigest(), name)
    point, shadows = _child(display, match)
    _require(before == _auth(display, auth))
    _require(type(reported) is list and len(reported) == 4 and all(type(v) is int for v in reported))
    # The visual marker uses the actual managed X11 window center.
    # Client-side shadows can be excluded from GTK's accessibility size.
    # Only accept an exact, stable declaration, never a pixel tolerance.
    x, y, w, h = point.bounds
    left, right, top, bottom = shadows or (0, 0, 0, 0)
    width, height = w - left - right, h - top - bottom
    _require(width > 0 and height > 0)
    _require(tuple(reported) in (point.bounds, (0, 0, w, h), (0, 0, width, height), (x + left, y + top, width, height)))
    return list(point.bounds)


def _child(display, match=None):
    # Private helper process only. Request existing atoms without creating any.
    import ctypes as c

    CInt, U, L, P = c.c_int, c.c_ulong, c.c_long, c.c_void_p

    class Attributes(c.Structure):
        _fields_ = [
            ("x", CInt),
            ("y", CInt),
            ("width", CInt),
            ("height", CInt),
            ("border", CInt),
            ("depth", CInt),
            ("visual", P),
            ("root", U),
            ("kind", CInt),
            ("bit_gravity", CInt),
            ("win_gravity", CInt),
            ("backing_store", CInt),
            ("planes", U),
            ("pixel", U),
            ("save_under", CInt),
            ("colormap", U),
            ("installed", CInt),
            ("map_state", CInt),
            ("all_masks", L),
            ("our_mask", L),
            ("propagation", L),
            ("override", CInt),
            ("screen", P),
        ]

    lib = c.CDLL("libX11.so.6")

    def api(name, result, *args):
        fn = getattr(lib, "X" + name)
        fn.restype, fn.argtypes = result, args
        return fn

    conn = api("OpenDisplay", P, c.c_char_p)(display.encode("ascii"))
    _require(conn)
    intern = api("InternAtom", U, P, c.c_char_p, CInt)
    get = api(
        "GetWindowProperty",
        CInt,
        P,
        U,
        U,
        L,
        L,
        CInt,
        U,
        c.POINTER(U),
        c.POINTER(CInt),
        c.POINTER(U),
        c.POINTER(U),
        c.POINTER(P),
    )
    free = api("Free", CInt, P)
    geometry = api("GetWindowAttributes", CInt, P, U, c.POINTER(Attributes))
    translate = api("TranslateCoordinates", CInt, P, U, U, CInt, CInt, c.POINTER(CInt), c.POINTER(CInt), c.POINTER(U))

    class Reader:
        root = api("DefaultRootWindow", U, P)(conn)
        atoms = {}

        def atom(self, name):
            if name not in self.atoms:
                self.atoms[name] = intern(conn, name.encode("ascii"), 1)
            return self.atoms[name]

        def prop(self, xid, name, kind, bits, cap, optional=False):
            key = self.atom(name)
            if not key and optional:
                return ()
            _require(key)
            actual, fmt, count, left, data = U(), CInt(), U(), U(), P()
            try:
                code = get(
                    conn,
                    xid,
                    key,
                    0,
                    (bits * cap + 31) // 32,
                    0,
                    0,
                    c.byref(actual),
                    c.byref(fmt),
                    c.byref(count),
                    c.byref(left),
                    c.byref(data),
                )
                _require(code == 0 and left.value == 0)
                if optional and not actual.value:
                    return ()
                _require(
                    actual.value
                    and actual.value == self.atom(kind)
                    and fmt.value == bits
                    and count.value <= cap
                    and (data.value or count.value == 0)
                )
                if bits == 8:
                    return c.string_at(data, count.value)
                # Xlib returns a native unsigned long per 32-bit property item.
                return tuple(c.cast(data, c.POINTER(U))[: count.value]) if count.value else ()
            finally:
                if data.value:
                    free(data)

        def geometry(self, xid):
            win, root, x, y, child = Attributes(), Attributes(), CInt(), CInt(), U()
            _require(
                geometry(conn, xid, c.byref(win))
                and geometry(conn, self.root, c.byref(root))
                and win.root == self.root
                and win.kind == 1
                and win.map_state == 2
                and not win.override
            )
            _require(translate(conn, xid, self.root, 0, 0, c.byref(x), c.byref(y), c.byref(child)))
            _require(-win.width < x.value < root.width and -win.height < y.value < root.height)
            return x.value, y.value, win.width, win.height

    try:
        return _stable(Reader(), match)
    finally:
        api("CloseDisplay", CInt, P)(conn)


if __name__ == "__main__":
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        _, flag, display, path = sys.argv
        _require(flag == "--read" and display == os.environ.get("DISPLAY") and path == os.environ.get("XAUTHORITY"))
        _auth(display, path)
        print(json.dumps(astuple(_child(display))))
    except Exception:
        sys.exit(1)
