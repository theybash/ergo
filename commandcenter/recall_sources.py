"""Read the local sources Recall is allowed to search."""

import json
import os
import re
import time
from pathlib import Path

from . import config, posts, tasks, vault, whatsapp

SIDES = vault.SIDES
CHUNK = 1200
_PRIVATE_NAME = re.compile(r"(?:^|[-_. ])(?:key|keys|credential[s]?|password[s]?|secret[s]?|token[s]?)(?:$|[-_. ])", re.I)
_PRIVATE_LINE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-|gh[pousr]_|github_pat_|AIza)[A-Za-z0-9_-]{16,}"
)


def house_side(folder):
    if not folder:
        return None
    path = Path(folder).resolve()
    for side in SIDES:
        if path.is_relative_to(Path(config.HOUSE_ROOTS[side]).resolve()):
            return side
    return None


def _local_file(path, root):
    return not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(root.resolve())


def _rows(path, root):
    if not _local_file(path, root):
        return
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return
    with handle:
        for line, raw in enumerate(handle, 1):
            try:
                value = json.loads(raw)
            except ValueError:
                continue
            if isinstance(value, dict):
                yield line, value


def _chunks(lines):
    budget = CHUNK - 80
    block = []
    size = 0
    first = 1
    for number, line in enumerate(lines, 1):
        for offset in range(0, len(line) or 1, budget):
            part = line[offset:offset + budget]
            if block and size + len(part) > budget:
                if text := "\n".join(block).strip():
                    yield first, text
                block.clear()
                size = 0
            if not block:
                first = number
            block.append(part)
            size += len(part) + 1
    if text := "\n".join(block).strip():
        yield first, text


def _mixed_logs(side, agents):
    with tasks._lock:
        current_tasks = dict(tasks._held()["tasks"])
    path = config.VAR / "tasks.jsonl"
    for line, row in _rows(path, config.VAR):
        item = current_tasks.get(row.get("id"))
        if not item or row.get("side") != side or item.get("side") != side:
            continue
        author = item.get("by") or item.get("agent")
        if author and author != tasks.OWNER_ID and agents.get(author) != side:
            continue
        if item.get("state") == "dismissed":
            continue
        if row.get("event") not in {"offered", "mine", "owed"}:
            continue
        text = "\n".join(str(item[k]) for k in ("title", "source", "deliverable", "prep",
                                                "result", "due") if item.get(k))
        yield text, {"kind": "task", "file": str(path), "line": line,
                     "id": item["id"], "state": item["state"]}

    with posts._lock:
        current_posts = dict(posts._held()["posts"])
    path = config.VAR / "posts.jsonl"
    for line, row in _rows(path, config.VAR):
        item = current_posts.get(row.get("id"))
        if (row.get("event") != "post" or not item or row.get("side") != side
                or agents.get(item.get("agent")) != side):
            continue
        yield item.get("text", ""), {"kind": "feed", "file": str(path), "line": line,
                                     "id": row["id"], "time": row.get("at")}


def _whatsapp(side, agents):
    directory = config.VAR / "whatsapp"
    routes = {cid: route for cid, route in whatsapp.allowlist().items()
              if isinstance(route, dict) and route.get("side") == side
              and agents.get(route.get("agent")) == side}
    names = whatsapp.labels(routes)
    cutoff = time.time() - whatsapp.KEEP_DAYS * 86400
    for cid, route in routes.items():
        since = max(cutoff, whatsapp.message_cutoff(route))
        path = directory / "messages" / f"{whatsapp.safe_id(cid)}.jsonl"
        for _, item in _rows(path, directory):
            if item.get("chat") != cid:
                continue
            at = item.get("at")
            if not isinstance(at, (int, float)) or at < since or not item.get("text"):
                continue
            name = names[cid]
            yield f"{name}, {whatsapp.sender(item)}: {item['text']}", {
                "kind": "whatsapp", "chat": name, "chat_id": cid, "time": at,
                "time_local": whatsapp._when(at), "id": item.get("id")}




def _note_file(path, root):
    return not _PRIVATE_NAME.search(path.name) and _local_file(path, root)


def _notes(side):
    root = Path(config.HOUSE_ROOTS[side]).resolve()
    projects = config.PROJECTS.resolve()
    for folder, folders, names in os.walk(root):
        path = Path(folder)
        folders[:] = sorted(name for name in folders
                            if not name.startswith(".") and name not in {"node_modules", "venv", "dist"}
                            and not (path / name).is_symlink())
        if path != root and (path / ".git").exists():
            folders.clear()
            continue
        project = config.project_dir(path)
        memory = project / "memory"
        if (not project.is_symlink() and not memory.is_symlink()
                and memory.resolve().is_relative_to(projects)):
            for source in sorted(memory.glob("*.md")):
                if _note_file(source, projects):
                    yield source
        in_notes = any(part.lower() == "notes" for part in path.relative_to(root).parts)
        for name in sorted(names):
            source = path / name
            if (name == "MEMORY.md" or (in_notes and source.suffix == ".md")) and _note_file(source, root):
                yield source


def documents(side, records):
    agents = {rec["id"]: house_side(rec.get("cwd")) for rec in records}
    yield from _mixed_logs(side, agents)
    yield from _whatsapp(side, agents)
    for path in _notes(side):
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            continue
        if _PRIVATE_LINE.search(raw):
            continue
        for line, text in _chunks(raw.splitlines()):
            yield f"{path.stem}: {text}", {"kind": "memory", "file": str(path), "line": line}
