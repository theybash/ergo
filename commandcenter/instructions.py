"""The CLAUDE.md files, editable from Config, so the owner can change and trim the rules.

Every agent reads three layers: the global file every Claude reads, its house's file, and the file
in its own folder. All of them are listed here, read from disk each time, so an edit made anywhere
else shows at once.

    save       writes the file. The text it replaced is kept as the previous version, so Put back
               the previous swaps the two, the same as the front desk's prompt
    the log    every save is one line in var/instructions/edits.jsonl: when, which file, the text
               before and after. The master agent reads it to see what the owner changed, and why a rule went

An agent reads its CLAUDE.md when its session starts, so an edit reaches a running agent at its
next start, or its next fresh run.
"""

import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path

from . import clock, config, logs, storage

log = logs.get(__name__)

LIMIT = 100_000
_lock = threading.RLock()

HOME = Path.home()


def _houses():
    """The house folder, from ERGO_HOME. One house, so one entry."""
    return (("Ergo", Path(config.HOME)),)


def _dir():
    d = config.VAR / "instructions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(path):
    """A short name for the address: the path from the home folder, in plain letters."""
    try:
        rel = str(Path(path).relative_to(HOME))
    except ValueError:
        rel = str(path)
    return re.sub(r"[^a-z0-9]+", "-", rel.lower()).strip("-")


def files():
    """Every CLAUDE.md, in the order an agent reads them: global, the houses, the agents."""
    out = [("Global, every Claude", HOME / ".claude" / "CLAUDE.md")]
    out += [(f"{side} house", root / "CLAUDE.md") for side, root in _houses()]
    for side, root in _houses():
        out += [(f"{side}: {f.parent.name}", f) for f in sorted(root.glob("*/CLAUDE.md"))]
    return [{"key": _key(p), "name": n, "path": str(p)} for n, p in out if p.is_file()]


def listing():
    recover()
    rows = []
    for f in files():
        text = Path(f["path"]).read_text(encoding="utf-8")
        rows.append(dict(f, words=len(text.split())))
    return {"files": rows}


def _find(key):
    for f in files():
        if f["key"] == key:
            return f
    raise ValueError("There is no such CLAUDE.md.")


def _previous_file(key):
    return _dir() / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".previous.md")


def doc(key):
    with _lock:
        recover()
        f = _find(key)
        return dict(f, text=Path(f["path"]).read_text(encoding="utf-8"),
                    previous=_previous_file(key).is_file(), limit=LIMIT)


def _logged(path, edit_id):
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("id") == edit_id:
                    return True
    except FileNotFoundError:
        pass
    return False


class _EditConflict(Exception):
    pass


def _target_digest(key, target):
    try:
        path = Path(_find(key)["path"]).resolve(strict=True)
        if path == target:
            return hashlib.sha256(path.read_bytes()).digest()
    except (OSError, ValueError):
        pass
    raise _EditConflict


def _check_target(key, target, expected):
    if _target_digest(key, target) != expected:
        raise _EditConflict


def _finish(edit, pending, *, recovering=False):
    target = Path(edit["target"])
    key, before, after = edit["key"], edit["before"], edit["after"]
    expected = hashlib.sha256(before.encode("utf-8")).digest()
    try:
        current = _target_digest(key, target)
        already_written = recovering and current == hashlib.sha256(after.encode("utf-8")).digest()
        if not already_written:
            if current != expected:
                raise _EditConflict
            storage.write_text(target, after,
                               before_replace=lambda: _check_target(key, target, expected))
    except _EditConflict:
        pending.replace(pending.with_name(f"edit-conflict-{edit['id']}.broken"))
        storage.sync_directory(pending.parent)
        log.warning("instructions: kept a broken edit copy because %s no longer matches its saved base",
                    key)
        return

    storage.write_text(_previous_file(key), before)
    history = pending.parent / "edits.jsonl"
    if not recovering or not _logged(history, edit["id"]):
        logs.append_row(history, json.dumps({k: v for k, v in edit.items() if k != "target"}),
                        durable=True)
    else:
        with history.open("rb") as stream:
            os.fsync(stream.fileno())
    pending.unlink()
    storage.sync_directory(pending.parent)
    log.info("instructions: %s saved, %d to %d words", key, len(before.split()), len(after.split()))


def recover():
    """Finish a saved edit after a crash, before any new edit can replace it."""
    with _lock:
        pending = _dir() / "edit-pending.json"
        try:
            edit = json.loads(pending.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except ValueError:
            edit = None
        if (not isinstance(edit, dict)
                or not all(isinstance(edit.get(key), str)
                           for key in ("id", "key", "path", "target", "before", "after"))
                or not re.fullmatch(r"[a-f0-9]{32}", edit["id"])):
            pending.replace(pending.with_name(f"edit-unreadable-{uuid.uuid4().hex}.broken"))
            storage.sync_directory(pending.parent)
            log.error("instructions: saved edit could not be read")
            return
        _finish(edit, pending, recovering=True)


def save(key, text):
    text = str(text or "")
    if not text.strip():
        raise ValueError("An empty file would wipe the agent's rules. Nothing was saved.")
    if len(text) > LIMIT:
        raise ValueError(f"That is over {LIMIT} characters.")
    with _lock:
        recover()
        f = _find(key)
        path = Path(f["path"]).resolve(strict=True)
        before = path.read_bytes().decode("utf-8")
        if before == text:
            return doc(key)
        pending = _dir() / "edit-pending.json"
        edit = {"id": uuid.uuid4().hex, "at": clock.now(), "key": key, "path": f["path"],
                "target": str(path), "before": before, "after": text}
        storage.write_text(pending, json.dumps(edit))
        _finish(edit, pending)
        return doc(key)


def restore(key):
    """Put back the previous: the file and its previous version swap places."""
    with _lock:
        recover()
        prev = _previous_file(key)
        if not prev.is_file():
            raise ValueError("There is no previous version of this file.")
        return save(key, prev.read_text(encoding="utf-8"))
