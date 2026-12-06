"""What happened on one task, in time order: its log, its reminders and the talk about it.

i wanna track convo of a task, and "the exact next agent reply to my
reply to a task can be used directly wo tagging".

The talk needs no new record. Prompt on a task card already sends his message with the task's id
in a bracket ("[About his own task 8b87e7f84d: ...]"), and the agent's session keeps it. His
message starts a turn, so whatever the agent writes before his next message is its answer. That
also makes the history reach back to every Prompt sent before this file existed.

A session file can be hundreds of megabytes, so it is read once, from the start, for the lines
that carry a task bracket, and after that only the part that grew. The index keeps where each
bracketed line starts; the answer is read from there when a card asks.
"""
import json
import re
import threading

from . import registry, tasks, transcript

# The brackets Prompt writes (web-react/src/data/taskPin.js takePrefix). A post or an OPEN.md line
# has a bracket of its own and is not a task.
TAG = re.compile(rb"\[About (?:his own )?task ([0-9a-f]{10})\b")
PREFIX = r"\[About (?:his own )?task {id}\b[^\]]*\]\s*"
# A thread's mark goes in front of the bracket (screens/chat/index.jsx send).
MARK = re.compile(r"^\[(?:Thread|In thread)[^\]]*\]\s*", re.I)
CHUNK = 4 << 20
# How far past his message the answer is looked for. One turn, even a long one, fits.
REPLY_LINES = 3000
REPLY_BYTES = 16 << 20
ANSWER_CHARS = 4000

_index = {}   # path -> {"size": bytes read, "hits": {task id: [byte offsets]}}
_lock = threading.Lock()


def _scan(path):
    """The byte offsets of the lines that carry a task bracket, kept up to date as the file grows."""
    key = str(path)
    with _lock:
        got = _index.setdefault(key, {"size": 0, "hits": {}})
        try:
            size = path.stat().st_size
        except OSError:
            return {}
        if size < got["size"]:            # a new file under the same name
            got.update(size=0, hits={})
        if size == got["size"]:
            return got["hits"]
        with open(path, "rb") as fh:
            fh.seek(got["size"])
            pos, carry = got["size"], b""
            while True:
                block = fh.read(CHUNK)
                if not block:
                    break
                data = carry + block
                start = pos - len(carry)
                lines = data.split(b"\n")
                carry = lines.pop()       # the last piece may not be a whole line yet
                off = start
                for line in lines:
                    if b"[About" in line:
                        for m in set(TAG.findall(line)):
                            got["hits"].setdefault(m.decode(), []).append(off)
                    off += len(line) + 1
                pos += len(block)
            # Only whole lines count as read; a line still being written is read next time.
            got["size"] = size - len(carry)
        return got["hits"]


def _operator_text(entry):
    """His words in a row, or None when the row is not a message from him."""
    kind = entry.get("type")
    if kind == "attachment":
        att = entry.get("attachment") or {}
        if att.get("type") == "queued_command" and att.get("commandMode", "prompt") == "prompt":
            return transcript._text_of(att.get("prompt")) or None
        return None
    if kind != "user" or entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    return transcript._text_of(content) or None


def _his_words(text, task_id):
    """His message with the bracket and the thread mark taken off. Several queued messages come
    as one row; only the one that names this task is his message about it."""
    m = re.search(PREFIX.format(id=task_id), text)
    if not m:
        return None
    rest = text[m.end():]
    # The next queued message starts on a "--- ... ---" line.
    rest = re.split(r"\n---[^\n]*---\n", rest)[0]
    return MARK.sub("", rest).strip()


def _talk(path, offsets, task_id, agent_name):
    rows = []
    with open(path, "rb") as fh:
        for off in offsets:
            fh.seek(off)
            first = fh.readline()
            try:
                entry = json.loads(first)
            except Exception:
                continue
            said = _operator_text(entry)
            his = _his_words(said, task_id) if said else None
            if his is None:
                continue          # the id was only quoted, in a tool result or a report
            rows.append({"at": _secs(entry.get("timestamp")), "kind": "his", "text": his})
            answer, at, read = [], None, 0
            for _ in range(REPLY_LINES):
                raw = fh.readline()
                read += len(raw)
                if not raw or read > REPLY_BYTES:
                    break
                try:
                    e = json.loads(raw)
                except Exception:
                    continue
                if e.get("isSidechain"):
                    continue
                if _operator_text(e) is not None:
                    break         # his next message: the answer is over
                if e.get("type") != "assistant":
                    continue
                for b in transcript._blocks((e.get("message") or {}).get("content")):
                    if b.get("type") == "text" and (b.get("text") or "").strip():
                        answer = [b["text"].strip()]   # the last words of the turn are the answer
                        at = e.get("timestamp")
            if answer:
                text = answer[-1]
                rows.append({"at": _secs(at), "kind": "agent", "agent": agent_name,
                             "text": text if len(text) <= ANSWER_CHARS else text[:ANSWER_CHARS] + "..."})
    return rows


def _secs(stamp):
    """A session timestamp ("2026-11-15T06:54:36.807Z") as seconds, like the task log's."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _log(task_id):
    """The task's own events, as short lines."""
    rows = []
    try:
        lines = (tasks._log_file()).read_text().splitlines()
    except OSError:
        return rows
    modes = {"ring": "Alarm", "note": "Notify", "off": "Silent"}
    for raw in lines:
        if task_id not in raw:
            continue
        try:
            ev = json.loads(raw)
        except Exception:
            continue
        if ev.get("id") != task_id or not ev.get("at"):
            continue
        kind, text = ev.get("event"), None
        if kind in ("mine", "offered", "owed"):
            who = ev.get("by") or ev.get("agent") or tasks.OWNER_ID
            text = ("You" if who == tasks.OWNER_ID else tasks._name(who)) + " added this"
        elif kind == "moved":
            text = "Moved"
            if ev.get("due"):
                rows.append({"at": ev["at"], "kind": "event", "text": text, "due": ev["due"]})
                continue
        elif kind == "ticked":
            text = "Done"
        elif kind == "dismissed":
            text = "Dropped"
        elif kind == "reopened":
            text = "Taken up again"
        elif kind == "reminder_mode":
            text = "Set to " + modes.get(ev.get("mode"), str(ev.get("mode")))
        elif kind == "done":
            text = "Marked done by the agent"
        elif kind == "said" and ev.get("text"):
            rows.append({"at": ev["at"], "kind": "his" if ev.get("who") == "owner" else "agent",
                         "agent": tasks._name(ev.get("who")), "text": ev["text"]})
            continue
        if text:
            rows.append({"at": ev["at"], "kind": "event", "text": text})
    return rows


def _reminders(task_id):
    try:
        from . import phone
        items = phone.alarm_listing().get("items", [])
    except Exception:
        return []
    out = []
    for r in items:
        if r.get("task") != task_id or not r.get("due"):
            continue
        what = "Notification" if r.get("kind") == "note" else "Alarm"
        out.append({"at": r["due"], "kind": "event", "text": f"{what} {r.get('state', '')}".strip()})
    return out


def history(task_id):
    """Everything on one task, oldest first, or None when there is no such task."""
    task = tasks.get(task_id)
    if not task:
        return None
    # Prompt sends to the agent that owns it (Board.jsx onPrompt).
    to = task["agent"] if task["agent"] != tasks.OWNER_ID else (task.get("owner") or "personal-assistant")
    rows = _log(task_id) + _reminders(task_id)
    rec = registry.get(to)
    if rec and rec.get("engine") not in ("codex", "opencode"):
        path = transcript.session_file(rec)
        if path is not None:
            offsets = _scan(path).get(task_id, [])
            rows += _talk(path, offsets, task_id, rec.get("name") or to)
    rows.sort(key=lambda r: r.get("at") or 0)
    return {"task": task_id, "agent": to, "agent_name": (rec or {}).get("name") or to, "rows": rows}
