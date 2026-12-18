"""One mathematical worker for a local desktop review. No input before sealing.

Imports one fixed implementation before restricting the process. The role is
supplied by the coordinator. Only the anonymous graph arrives through stdin.
"""

import ctypes as c
import errno
import json
import os
from pathlib import Path
import resource
import socket
import stat
import sys

READY = b"local-calculation-v1\n"
IN = 524288
OUT = 32768


def require(ok):
    if not ok:
        raise RuntimeError("Calculation unavailable")


def limits():
    for key, n in (
        (resource.RLIMIT_AS, 96 << 20),
        (resource.RLIMIT_CPU, 1),
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 24),
    ):
        old, hard = resource.getrlimit(key)
        n = min([n] + [x for x in (old, hard) if x != resource.RLIM_INFINITY])
        resource.setrlimit(key, (n, n))


def seal(peak_fd):
    # Default deny. No file opens, networking, process creation, execution,
    # desktop APIs, signals to peers or persistent storage after this point.
    lib = c.CDLL("libseccomp.so.2")

    class Arg(c.Structure):
        _fields_ = [("index", c.c_uint), ("op", c.c_int), ("value", c.c_uint64), ("unused", c.c_uint64)]

    def interface(name, ret, *args):
        f = getattr(lib, "seccomp_" + name)
        f.restype = ret
        f.argtypes = args
        return f

    ctx_t = c.c_void_p
    init = interface("init", ctx_t, c.c_uint32)
    number = interface("syscall_resolve_name", c.c_int, c.c_char_p)
    add = interface("rule_add_array", c.c_int, ctx_t, c.c_uint32, c.c_int, c.c_uint, c.POINTER(Arg))
    load = interface("load", c.c_int, ctx_t)
    free = interface("release", None, ctx_t)
    deny = 0x00050000 | errno.EPERM
    allow = 0x7FFF0000
    ctx = init(deny)
    require(ctx)
    try:
        for name in (
            "read",
            "write",
            "close",
            "brk",
            "mmap",
            "munmap",
            "mremap",
            "madvise",
            "futex",
            "clock_gettime",
            "getrusage",
            "rt_sigreturn",
            "exit",
            "exit_group",
        ):
            ident = number(name.encode("ascii"))
            require(ident >= 0)
            if name in ("read", "write"):
                # SCMP_CMP_EQ on the first argument. Only stdin, read-only
                # self statistics and stdout. No new handles after sealing.
                for fd in (0, peak_fd) if name == "read" else (1,):
                    arg = Arg(0, 4, fd, 0)
                    require(add(ctx, allow, ident, 1, c.byref(arg)) == 0)
            else:
                require(add(ctx, allow, ident, 0, None) == 0)
        require(load(ctx) == 0)
    finally:
        free(ctx)


def attest():
    # Probe only the private process and /dev/null. No host or peer address.
    for probe in (
        lambda: os.open("/dev/null", os.O_RDONLY),
        lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM),
        lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM),
        lambda: os.write(2, b""),
    ):
        try:
            probe()
        except OSError as error:
            require(error.errno == errno.EPERM)
        else:
            raise RuntimeError("Restriction missing")


def send(payload):
    while payload:
        n = os.write(1, payload)
        require(n > 0)
        payload = payload[n:]


def main():
    require(
        sys.flags.isolated
        and sys.flags.no_site
        and sys.dont_write_bytecode
        and __debug__
        and os.getcwd() == "/"
        and len(sys.argv) == 2
    )
    require(not set(os.environ).difference({"LC_CTYPE"}))
    require(all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1)))
    role = sys.argv[1]
    source = {"specialist": "francis_horizon", "reviewer": "francis_countercheck"}[role]
    here = Path(__file__).resolve().parent
    limits()
    for name in ("francis_arithmetic", "francis_hive_worker", source):
        path = here / (name + ".py")
        info = path.lstat()
        require(
            path.resolve() == path
            and stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and not info.st_mode & 0o002
        )
    # No general import directory from an input field.
    sys.path.insert(0, str(here))
    import francis_hive_worker as job

    chosen = __import__(source)
    require(all(Path(module.__file__).resolve().parent == here for module in (job, chosen)))
    sys.path.pop(0)
    # ru_maxrss may retain the launcher's pre-exec footprint. Read this
    # worker's post-exec high-water mark from a fixed read-only descriptor.
    peak_fd = os.open("/proc/self/status", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    require(peak_fd == 3)
    seal(peak_fd)
    attest()
    send(READY)
    raw = bytearray()
    while True:
        data = os.read(0, min(65536, IN + 1 - len(raw)))
        if not data:
            break
        raw.extend(data)
        require(len(raw) <= IN)
    request = json.loads(raw)
    require(request["envelope"]["receiver_role"] == role)
    result = job.execute(request)
    info = os.read(peak_fd, 16384)
    os.close(peak_fd)
    (peak,) = tuple(line.split() for line in info.splitlines() if line.startswith(b"VmHWM:"))
    require(len(peak) == 3 and peak[1].isdigit() and peak[2] == b"kB")
    result["rss_kib"] = int(peak[1])
    require(0 < result["rss_kib"] <= 98304)
    report = json.dumps(result, separators=(",", ":")).encode()
    require(len(report) <= OUT)
    send(report)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        os._exit(1)
    os._exit(0)
