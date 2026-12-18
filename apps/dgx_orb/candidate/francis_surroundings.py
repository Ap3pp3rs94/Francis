"""One coarse, read-only Xorg layout. No image, title, retained state or input."""

import ctypes as C
from dataclasses import asdict
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
from time import monotonic

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import francis_context as ctx

_ZONES = ("left", "center", "right")
_CATEGORIES = frozenset(ctx._CLASSES.values()) | {"other"}
_I, _U, _P = C.c_int, C.c_ulong, C.c_void_p


def _visible(width, height, rows):
    # Top to bottom. Each sampled point belongs to the highest mapped rectangle.
    remaining = {(int((x + 0.5) * width / 48), int((y + 0.5) * height / 30)) for x in range(48) for y in range(30)}
    result = []
    for x, y, w, h, category, active in rows:
        hit = {(a, b) for a, b in remaining if x <= a < x + w and y <= b < y + h}
        remaining -= hit
        if hit and category:
            zone = min(2, 3 * sum(a for a, b in hit) // (len(hit) * width))
            result.append((category, _ZONES[zone], active))
        if len(result) == 12 or not remaining:
            break
    return tuple(result)


class _Attrs(C.Structure):
    _fields_ = [
        ("x", _I),
        ("y", _I),
        ("width", _I),
        ("height", _I),
        ("border", _I),
        ("depth", _I),
        ("visual", _P),
        ("root", _U),
        ("klass", _I),
        ("gravity", _I),
        ("window_gravity", _I),
        ("backing", _I),
        ("planes", _U),
        ("pixel", _U),
        ("save_under", _I),
        ("colormap", _U),
        ("installed", _I),
        ("map_state", _I),
        ("all_events", C.c_long),
        ("own_events", C.c_long),
        ("no_prop", C.c_long),
        ("override", _I),
        ("screen", _P),
    ]


def _layout(display, owner):
    lib = C.CDLL("libX11.so.6")

    def function(name, result, *types):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, types
        return f

    display_ptr = function("XOpenDisplay", _P, C.c_char_p)(display.encode("ascii"))
    if not display_ptr:
        raise ValueError
    d = display_ptr
    try:
        root = function("XDefaultRootWindow", _U, _P)(d)
        intern = function("XInternAtom", _U, _P, C.c_char_p, _I)
        get = function("XGetWindowProperty", _I, _P, _U, _U, C.c_long, C.c_long, _I, _U, _P, _P, _P, _P, _P)
        free = function("XFree", _I, _P)
        attr = function("XGetWindowAttributes", _I, _P, _U, _P)
        translate = function("XTranslateCoordinates", _I, _P, _U, _U, _I, _I, _P, _P, _P)
        atoms = {}

        def prop(win, name, kind=6, limit=1):
            if name not in atoms:
                atoms[name] = intern(d, name.encode("ascii"), 1)
            if not atoms[name]:
                return ()
            typ, fmt, n, left, p = _U(), _I(), _U(), _U(), _P()
            try:
                if get(d, win, atoms[name], 0, limit, 0, kind, *map(C.byref, (typ, fmt, n, left, p))):
                    raise ValueError
                if not typ.value:
                    return ()
                if kind == 31 and (typ.value != kind or left.value or fmt.value != 8):
                    return ()
                if typ.value != kind or left.value or fmt.value != (8 if kind == 31 else 32):
                    raise ValueError
                if kind == 31:
                    return C.string_at(p, n.value)
                return tuple(C.cast(p, C.POINTER(_U))[: n.value])
            finally:
                if p.value:
                    free(p)

        def state():
            (desk,) = prop(root, "_NET_CURRENT_DESKTOP")
            (active,) = prop(root, "_NET_ACTIVE_WINDOW", 33)
            stack = prop(root, "_NET_CLIENT_LIST_STACKING", 33, 128)
            if not stack or len(set(stack)) != len(stack):
                raise ValueError
            return desk, active, stack

        before = desk, active, stack = state()
        screen = _Attrs()
        if not attr(d, root, C.byref(screen)):
            raise ValueError
        rows = []
        for win in reversed(stack):
            a = _Attrs()
            if not attr(d, win, C.byref(a)):
                raise ValueError
            if a.map_state != 2 or a.klass != 1 or prop(win, "_NET_WM_DESKTOP") not in ((desk,), (0xFFFFFFFF,)):
                continue
            x, y, child = _I(), _I(), _U()
            if not translate(d, win, root, 0, 0, C.byref(x), C.byref(y), C.byref(child)):
                raise ValueError
            category = None
            if prop(win, "_NET_WM_PID") != (owner,):
                raw = prop(win, "WM_CLASS", 31, 64)
                pair = raw[:-1].lower().split(b"\0") if raw and raw.endswith(b"\0") else []
                category = ctx._CLASSES.get(tuple(v.decode("ascii", "replace") for v in pair), "other")
            rows.append((x.value, y.value, a.width, a.height, category, win == active))
        if before != state():
            raise ValueError
        return _visible(screen.width, screen.height, rows)
    finally:
        function("XCloseDisplay", _I, _P)(d)


def _probe(binding):
    if not ctx.ready(binding):
        return None
    result = _layout(binding.display, os.getppid())
    return result if ctx.ready(binding) else None


def sense(binding):
    """Call only with current session opt-in. None includes a stale or locked session."""
    try:
        if not ctx._explicit(binding) or not os.path.isabs(binding.xauthority):
            return None
        p = subprocess.run(
            ["/usr/bin/python3", "-IBS", str(Path(__file__).resolve())],
            input=json.dumps(asdict(binding)).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3.6,
            cwd="/",
            env=dict(ctx._ENV, XAUTHORITY=binding.xauthority),
        )
        if p.returncode or len(p.stdout) > 1024:
            return None
        rows = json.loads(p.stdout)
        if (
            type(rows) is list
            and len(rows) <= 12
            and all(
                type(row) is list
                and len(row) == 3
                and row[0] in _CATEGORIES
                and row[1] in _ZONES
                and type(row[2]) is bool
                for row in rows
            )
            and sum(r[2] for r in rows) <= 1
        ):
            return tuple(map(tuple, rows))
    except (ValueError, TypeError, OSError, RecursionError, subprocess.SubprocessError):
        pass
    return None


_MARKER = "layout-v1"
_ON = b"francis.desktop.layout.v1\n"
_PREF_ERROR = "Cannot verify the layout setting. Check This DGX before trying again."


def _enabled_at(fd):
    from francis_initiative import _identity

    try:
        info = os.stat(_MARKER, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    expected = _identity(info)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with os.fdopen(os.open(_MARKER, flags, dir_fd=fd), "rb") as f:
        if (
            _identity(os.fstat(f.fileno())) != expected
            or f.read(len(_ON) + 1) != _ON
            or _identity(os.stat(_MARKER, dir_fd=fd, follow_symlinks=False)) != expected
        ):
            raise ValueError(_PREF_ERROR)
    return True


def preferred(root):
    """A private opt-in shared only by future controllers of this profile."""
    from francis_initiative import _Storage

    opened = False
    try:
        with _Storage(root)._open() as fd:
            opened = True
            return _enabled_at(fd)
    except FileNotFoundError:
        if not opened:
            return False
        raise ValueError(_PREF_ERROR) from None
    except (ValueError, TypeError, OSError):
        raise ValueError(_PREF_ERROR) from None


def remember(root, enabled, *, expected):
    from francis_initiative import _Storage

    if type(enabled) is not bool or type(expected) is not bool:
        raise ValueError(_PREF_ERROR)
    try:
        with _Storage(root)._open(create=True) as fd:
            if _enabled_at(fd) != expected:
                raise ValueError(_PREF_ERROR)
            if expected == enabled:
                return
            if enabled:
                name = ".layout-" + os.urandom(12).hex()
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
                with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), "wb") as f:
                    try:
                        f.write(_ON)
                        f.flush()
                        os.fsync(f.fileno())
                        if not os.path.samestat(os.fstat(f.fileno()), os.stat(name, dir_fd=fd, follow_symlinks=False)):
                            raise ValueError(_PREF_ERROR)
                        os.link(name, _MARKER, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                    finally:
                        os.unlink(name, dir_fd=fd)
            else:
                os.unlink(_MARKER, dir_fd=fd)
            os.fsync(fd)
            if _enabled_at(fd) != enabled:
                raise ValueError(_PREF_ERROR)
    except (OSError, TypeError, ValueError):
        raise ValueError(_PREF_ERROR) from None


class Peripheral:
    """Voluntary transient layout readings. No history, pending queue or control channel."""

    def __init__(self):
        self._lock = threading.Lock()
        self._enabled = self._closed = False
        self._worker = None
        self._epoch = 0
        self._reset()

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    def _reset(self, binding=None):
        self._epoch += 1
        self._binding = binding
        self._next = 0.0
        self._rows = self._front = self._stamp = None
        self._stable = False

    def start(self):
        with self._lock:
            if not self._closed:
                self._enabled = True

    def clear(self):
        with self._lock:
            self._enabled = False
            self._reset()

    def close(self):
        # A bounded in-flight read can finish without holding up the UI.
        with self._lock:
            self._closed = True
            self._enabled = False
            self._reset()

    def _recent(self, now):
        return self._stamp is not None and 0 <= now - self._stamp <= 8.0

    def poll(self, binding, allowed):
        if allowed is not True:
            self.clear()
            return
        with self._lock:
            if not self._enabled:
                return
            if not ctx._explicit(binding):
                self._reset()
                return
            if binding != self._binding:
                self._reset(binding)
            now = monotonic()
            if now < self._next or (self._worker and self._worker.is_alive()):
                return
            self._next = now + 5.0
            self._worker = threading.Thread(
                target=self._read, args=(self._epoch, binding), name="francis-layout", daemon=True
            )
            try:
                self._worker.start()
            except RuntimeError:
                self._worker = None
                self._rows = self._front = self._stamp = None
                self._stable = False

    def _read(self, epoch, binding):
        with self._lock:
            if epoch != self._epoch:
                return
        started = monotonic()
        try:
            rows = sense(binding)
            front = next((kind for kind, _, active in rows or () if active), None)
        except Exception:
            rows = front = None
        with self._lock:
            if epoch != self._epoch:
                return
            # The immediately preceding foreground must agree. Background
            # arrangement, geometry and changes in stacking order do not count.
            self._stable = bool(front and front == self._front and self._recent(started))
            self._rows, self._front, self._stamp = rows, front, started

    def settled(self, category):
        with self._lock:
            return not self._enabled or (self._stable and self._recent(monotonic()) and category == self._front)

    def health(self):
        """No window names, positions, counts, classes or pixels in health data."""
        with self._lock:
            if not self._enabled:
                return "off"
            if self._stamp is None:
                return "starting"
            if not self._recent(monotonic()):
                return "stale"
            if self._rows is None:
                return "waiting"
            return "ready"

    def describe(self):
        with self._lock:
            if not self._enabled:
                return "Layout awareness is off."
            rows = self._rows if self._recent(monotonic()) else None
        if rows is None:
            return "No recent layout reading."
        if not rows:
            return "No visible app windows detected."
        result = "Approximate layout."
        for i, (kind, zone, active) in enumerate(sorted(rows, key=lambda r: not r[2])):
            app = "Another app" if kind == "other" else kind.capitalize()
            where = "in the center" if zone == "center" else "on the " + zone
            line = " " + app + (" in the foreground" if active else "") + " " + where + "."
            if len(result + line) > 180:
                n = len(rows) - i
                return result + f" {n} more window" + ("s." if n > 1 else ".")
            result += line
        return result


if __name__ == "__main__":
    # Interrupt Python waits before the parent's hard stop. This lets
    # subprocess.run clean up a stalled logind or session-bus check.
    def expired(*_):
        raise TimeoutError

    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 3.0)
    try:
        binding = ctx.DesktopBinding(**json.loads(sys.stdin.buffer.read(8192)))
        if os.environ.get("XAUTHORITY") != binding.xauthority:
            raise ValueError
        print(json.dumps(_probe(binding)))
    except Exception:
        sys.exit(1)
