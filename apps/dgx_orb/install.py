"""Stage a private copy of the DGX source modules or verify an existing copy."""

import argparse
import hashlib
import os
from pathlib import Path
import stat

SOURCE = Path(__file__).resolve().parent / "candidate"


def stage(destination: Path, *, create: bool) -> int:
    paths = sorted(SOURCE.glob("*.py"))
    if not paths:
        raise ValueError("Missing candidate sources.")
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected source: {path.name}")
        compile(path.read_bytes(), path.name, "exec")

    if create:
        destination.mkdir(mode=0o700, exist_ok=False)
    info = destination.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Use a private directory owned by this user.")

    for path in paths:
        target = destination / path.name
        data = path.read_bytes()
        if create:
            with os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or target.read_bytes() != data
        ):
            raise ValueError(f"Unexpected module: {path.name}")
        print(hashlib.sha256(data).hexdigest(), path.name)
    return len(paths)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "check"))
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        count = stage(args.destination, create=args.action == "install")
    except (OSError, ValueError, SyntaxError) as exc:
        parser.error(str(exc))
    print(f"Verified {count} modules.")
