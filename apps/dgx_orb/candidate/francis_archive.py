"""Optional encrypted second copies of verified journal briefs. Never provision a drive."""

from contextlib import ExitStack, contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import francis_life_state as state

_LIMIT = 32768
_NONCE = 12
_SIZE = _NONCE + 2 + _LIMIT + 16  # Nonce, authenticated length and padded content, GCM tag.
_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def _directory(stack, path, parent=None):
    fd = os.open(path, _FLAGS | os.O_DIRECTORY, dir_fd=parent)
    stack.callback(os.close, fd)
    if parent is not None and os.fstat(fd).st_dev != os.fstat(parent).st_dev:
        raise ValueError
    return fd


def _file(folder, name, limit, *, private=False):
    with os.fdopen(os.open(name, _FLAGS, dir_fd=folder), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_dev != os.fstat(folder).st_dev:
            raise ValueError
        if private:
            state._check(info)
            if name == "archive.key" and stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError
        raw = stream.read(limit + 1)
        if not 0 < len(raw) == info.st_size <= limit:
            raise ValueError
        return raw


def _check_mount(mount, folder, volume):
    target = mount / "Francis" / "archive-v1"
    if (
        not os.path.ismount(mount)
        or target.resolve(strict=True) != target
        or not os.path.samestat(target.lstat(), os.fstat(folder))
        or _file(folder, "volume.id", 34) not in (volume, volume + b"\n", volume + b"\r\n")
    ):
        raise ValueError


@contextmanager
def _volume():
    """Pin the already provisioned archive and verify its volume marker."""
    state._root()
    with ExitStack() as stack:
        root = _directory(stack, state.ROOT)
        state._check(os.fstat(root), True)
        config = json.loads(_file(root, "archive.json", 4096, private=True), object_pairs_hook=state.sources._unique)
        if type(config) is not dict or set(config) != {"mount", "volume"}:
            raise ValueError
        mount = Path(config["mount"])
        if (
            not mount.is_absolute()
            or mount.parent == mount
            or str(mount) != config["mount"]
            or mount.resolve(strict=True) != mount
            or not os.path.ismount(mount)
            or not re.fullmatch(r"[a-fA-F0-9]{32}", config["volume"])
        ):
            raise ValueError
        volume = config["volume"].encode("ascii")
        key = _file(root, "archive.key", 32, private=True)
        if len(key) != 32:
            raise ValueError

        drive = _directory(stack, mount)
        folder = _directory(stack, "archive-v1", _directory(stack, "Francis", drive))
        _check_mount(mount, folder, volume)
        yield root, folder, mount, volume, key


@contextmanager
def _archive(work):
    if not state._valid_work(work) or work["status"] != "saved":
        raise ValueError
    with _volume() as (root, folder, mount, volume, key):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        # Bind the original identity without storing it on the removable medium.
        label = b"Francis/archive-v1\0" + volume
        aad = label + b"\0" + work["artifact"].encode("ascii") + bytes.fromhex(work["digest"])
        name = hmac.digest(key, b"name\0" + aad, "sha256").hex()
        cipher = AESGCM(hmac.digest(key, b"key\0" + label, "sha256"))
        yield root, folder, mount, volume, name, cipher, aad


def _publish(folder, mount, volume, name, blob):
    # Every operation stays pinned to the opened directory, even across unmounts.
    tmp = os.urandom(32).hex()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        _check_mount(mount, folder, volume)
        try:
            os.link(tmp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        except FileExistsError:
            pass  # A concurrent writer must pass the same authenticated read-back.
    finally:
        os.unlink(tmp, dir_fd=folder)


def read(work):
    """Authenticate a copy against the saved journal record, even if its local file is gone."""
    try:
        with _archive(work) as (_, folder, mount, volume, name, cipher, aad):
            blob = _file(folder, name, _SIZE)
            if len(blob) != _SIZE:
                return None
            plain = cipher.decrypt(blob[:_NONCE], blob[_NONCE:], aad)
            length = int.from_bytes(plain[:2], "big")
            raw = plain[2 : 2 + length]
            if not 0 < length <= _LIMIT or hashlib.sha256(raw).hexdigest() != work["digest"]:
                return None
            _check_mount(mount, folder, volume)
            return raw
    except Exception:
        # Missing crypto support, disconnection and authentication errors all fail closed.
        return None


def store(work):
    """Return success only after an authenticated read-back. Never replace a destination."""
    try:
        path = state.work_file(work)
        if path is None:
            return False
        with _archive(work) as (root, folder, mount, volume, name, cipher, aad):
            with ExitStack() as stack:
                source = _directory(stack, "work", root)
                state._check(os.fstat(source), True)
                raw = _file(source, path.name, _LIMIT, private=True)
            if hashlib.sha256(raw).hexdigest() != work["digest"]:
                return False
            try:
                os.stat(name, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                nonce = os.urandom(_NONCE)
                padded = len(raw).to_bytes(2, "big") + raw.ljust(_LIMIT, b"\0")
                _publish(folder, mount, volume, name, nonce + cipher.encrypt(nonce, padded, aad))
        if read(work) != raw:
            return False
        # Keep the recovery record private and separate from the rolling learning window.
        index = state.ROOT / "recovery"
        index.mkdir(mode=0o700, exist_ok=True)
        state._check(index.lstat(), True)
        with tempfile.NamedTemporaryFile(dir=index, delete=False) as out:
            tmp = Path(out.name)
            try:
                out.write(json.dumps(work).encode())
                out.flush()
                os.fsync(out.fileno())
                os.replace(tmp, index / (work["digest"] + ".json"))
            finally:
                tmp.unlink(missing_ok=True)
        return True
    except Exception:
        # The optional copy must never interrupt the local journal.
        return False


def summary():
    data = state.read()
    for entry in reversed(data["history"] if data else []):
        result = entry.get("work")
        if result and result["status"] == "saved":
            if read(result) is not None:
                return "I verified the encrypted copy of my latest brief against its original digest."
            return "I couldn’t verify the encrypted copy of my latest brief."
    return "No retained brief to check yet."
