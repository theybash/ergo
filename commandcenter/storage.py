"""Durable replacement for state files."""

from contextlib import contextmanager
import os
from pathlib import Path
import stat
import tempfile


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def atomic_text(path, *, mode=None, before_replace=None):
    """Write to a new file, then replace the old file after the content reaches disk."""
    path = Path(path)
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            mode = 0o600
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}.", delete=False) as stream:
        temp = Path(stream.name)
        try:
            yield stream
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            stream.close()
            if before_replace is not None:
                before_replace()
            temp.replace(path)
            sync_directory(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def write_text(path, text, *, mode=None, before_replace=None):
    with atomic_text(path, mode=mode, before_replace=before_replace) as stream:
        stream.write(text)
