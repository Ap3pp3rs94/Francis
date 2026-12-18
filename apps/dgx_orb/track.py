"""Track one explicit rollout command. No command or output is stored in the progress file.

    track.py {test,install,push} -- COMMAND [ARG ...]
    track.py verify FULL_COMMIT INSTALLED_RENDERER -- CHECK_COMMAND [ARG ...]
    track.py remote FULL_COMMIT

The operator supplies the actual installation check, including any host-specific
comparisons. Only an explicit remote check contacts origin on the helper’s behalf.
"""

import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "candidate"))
import francis_delivery as delivery  # noqa: E402


def _run(argv, pulse, *, capture=False):
    options = {"cwd": HERE, "stdout": subprocess.PIPE} if capture else {}
    with subprocess.Popen(argv, **options) as child:
        try:
            while True:
                try:
                    output, _ = child.communicate(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    if child.poll() is None:
                        pulse()
        except BaseException:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
            raise
    if child.returncode:
        raise subprocess.CalledProcessError(child.returncode, argv)
    return output


def _renderer(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or not 0 < info.st_size <= 262144:
            raise ValueError
        return hashlib.sha256(source.read(262145)).hexdigest()


def _checkout(revision, pulse):
    head = _run(["git", "rev-parse", "--verify", "HEAD^{commit}"], pulse, capture=True)
    if head != (revision + "\n").encode():
        raise ValueError
    status = ["git", "--no-optional-locks", "status", "--porcelain=v1", "--untracked-files=all", "--", "."]
    if _run(status, pulse, capture=True):
        raise ValueError


def _track(step, revision, renderer, command):
    digest = _renderer(renderer) if step == "verify" else ""
    with delivery.stage(step, revision=revision, renderer=digest[:12]) as pulse:
        if step == "remote":
            ref = "refs/heads/main"
            actual = _run(["git", "ls-remote", "--exit-code", "--refs", "origin", ref], pulse, capture=True)
            if actual != f"{revision}\t{ref}\n".encode():
                raise ValueError
            return
        if step == "verify":
            _checkout(revision, pulse)
        _run(command, pulse)
        if step == "verify":
            _checkout(revision, pulse)
            if _renderer(renderer) != digest:
                raise ValueError


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("test", "install", "verify", "push", "remote"))
    parser.add_argument("revision", nargs="?", default="")
    parser.add_argument("renderer", nargs="?", type=Path)
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    command = argv[split + 1 :]
    if args.step in ("remote", "verify"):
        if not re.fullmatch("[0-9a-f]{40}", args.revision):
            parser.error("A full 40-character commit is required.")
    elif args.revision:
        parser.error("Unexpected revision.")
    if (args.renderer is not None) != (args.step == "verify"):
        parser.error("Only verify requires an installed renderer path.")
    if (args.step == "remote" and split < len(argv)) or (args.step != "remote" and not command):
        parser.error("Supply -- COMMAND for every step except remote.")
    try:
        _track(args.step, args.revision, args.renderer, command)
    except subprocess.CalledProcessError as exc:
        return exc.returncode if exc.returncode > 0 else 128 - exc.returncode
    except (OSError, ValueError):
        print("The rollout step could not be completed or verified.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
