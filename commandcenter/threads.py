"""Threads: one topic of work in an agent's chat, open while the work is.

"a lot of activity between me and agents ... it is hard to understand
what's happening with what". He picked mock C: one chat (General) with threads stacked above it
while work is open; "when all of the open shit ends, it is again one chat".

This file keeps only the threads themselves: a title, open or closed, the steps of the work, what
it waits on him for. Which messages belong to which thread is read from the chat itself, by the
app (web-react/src/screens/chat/threads.js), from three marks:

    [Thread <id>]       at the start of a line in a message to the agent: his message sent inside
                        the thread, his tap on a thread's question, or a tagged job's result
    thread_open         the agent opened a thread in this turn
    thread_use          the agent said this turn belongs to a thread

the owner's routing order: a job tagged to a thread goes there, then the agent decides, and Jev is
the fallback after that.
"""

import json
import math
import re
import threading
import time
import uuid
from datetime import datetime

from . import config

_lock = threading.Lock()
ID = re.compile(r"^t[0-9a-f]{6}$")
KEEP_CLOSED = 7 * 86400          # closed threads stay listed a week, then only in the chat
MAX_OPEN = 12


def _path(agent):
    if not re.match(r"^[a-z0-9-]+$", agent or ""):
        raise ValueError("no such agent")
    d = config.VAR / "threads"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{agent}.json"


def _load(agent):
    try:
        return json.loads(_path(agent).read_text()).get("threads") or []
    except (OSError, ValueError):
        return []


def _save(agent, items):
    p = _path(agent)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"threads": items}, indent=1))
    tmp.replace(p)


def _read_signals(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _write_signals(path, state):
    state["rev"] = max(state["rev"] + 1, time.time_ns() // 1000)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state) + "\n")
    tmp.replace(path)


def signals(agent=None, change=None):
    """One reply-dot switch and a read position for each thread."""
    settings_file = _path("settings").with_name(".thread-signals.json")
    with _lock:
        saved = _read_signals(settings_file)
        settings = {"enabled_at": saved.get("enabled_at"), "rev": saved.get("rev") or 0}
        if agent is None:
            if change:
                value = change.get("on")
                if type(value) is not bool:
                    raise ValueError("on is true or false")
                if value != bool(settings["enabled_at"]):
                    settings["enabled_at"] = time.time() if value else None
                    _write_signals(settings_file, settings)
            return settings

        path = _path(agent).with_suffix(".signals.json")
        state = _read_signals(path)
        read = {"seen": state.get("seen") or {}, "rev": state.get("rev") or 0}
        if change:
            tid = change.get("read")
            if not isinstance(tid, str) or not ID.fullmatch(tid) or not any(
                    item["id"] == tid for item in _load(agent)):
                raise ValueError("No such thread")
            at = change.get("at")
            if (type(at) not in (int, float) or not math.isfinite(at)
                    or not 0 < at <= time.time() + 5):
                raise ValueError("Give the time of the reply that was read")
            if at > read["seen"].get(tid, 0):
                read["seen"][tid] = at
                _write_signals(path, read)
        return {**read, "enabled_at": settings["enabled_at"], "rev": max(settings["rev"], read["rev"])}


def _words(value, what, limit):
    text = " ".join(str(value or "").split())
    if not text:
        raise ValueError(f"{what} is empty")
    if len(text) > limit:
        raise ValueError(f"{what} is over {limit} characters")
    return text


def _steps(steps):
    if steps is None:
        return None
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("steps is a list of 1 to 6 short labels")
    return [_words(s, "a step", 30) for s in steps]


def _waiting(value):
    """What the thread waits on him for: a question and up to three one-tap answers."""
    if value in (None, "", {}):
        return None
    if not isinstance(value, dict):
        raise ValueError("waiting is {question, options}")
    options = value.get("options") or []
    if not isinstance(options, list) or len(options) > 3:
        raise ValueError("waiting has up to 3 options")
    return {"question": _words(value.get("question"), "the question", 120),
            "options": [_words(o, "an option", 30) for o in options]}


def listing(agent, now=None):
    """Open threads first, newest first; then those closed in the last week."""
    now = now or time.time()
    items = _load(agent)
    live = [t for t in items if t["state"] == "open"]
    shut = [t for t in items if t["state"] == "closed" and now - (t.get("closed") or 0) < KEEP_CLOSED]
    live.sort(key=lambda t: (t.get("waiting") is None, -(t.get("touched") or 0)))
    shut.sort(key=lambda t: -(t.get("closed") or 0))
    return live + shut


def get(agent, tid):
    for t in _load(agent):
        if t["id"] == tid:
            return t
    return None


def open_thread(agent, title, steps=None, by="agent", status=None):
    title = _words(title, "the title", 60)
    steps = _steps(steps)
    now = time.time()
    with _lock:
        items = _load(agent)
        for t in items:
            if t["state"] == "open" and t["title"].lower() == title.lower():
                return t
        if sum(1 for t in items if t["state"] == "open") >= MAX_OPEN:
            raise ValueError(f"{MAX_OPEN} threads are open already; close one first")
        rec = {"id": "t" + uuid.uuid4().hex[:6], "title": title, "state": "open", "by": by,
               "opened": now, "touched": now, "closed": None, "result": None,
               "steps": steps or [], "step": 0, "status": status and _words(status, "status", 160),
               "waiting": None}
        items.append(rec)
        _save(agent, items)
    return rec


def update(agent, tid, status=None, steps=None, step=None, waiting="keep", title=None):
    with _lock:
        items = _load(agent)
        rec = next((t for t in items if t["id"] == tid), None)
        if rec is None:
            raise KeyError(f"no thread {tid}")
        if title is not None:
            rec["title"] = _words(title, "the title", 60)
        if status is not None:
            rec["status"] = _words(status, "status", 160)
        if steps is not None:
            rec["steps"] = _steps(steps)
            rec["step"] = min(rec.get("step") or 0, len(rec["steps"]))
        if step is not None:
            step = int(step)
            if not 0 <= step <= len(rec["steps"]):
                raise ValueError(f"step is 0 to {len(rec['steps'])}: how many steps are done")
            rec["step"] = step
        if waiting != "keep":
            rec["waiting"] = _waiting(waiting)
        rec["touched"] = time.time()
        _save(agent, items)
    return rec


def close(agent, tid, result=None):
    with _lock:
        items = _load(agent)
        rec = next((t for t in items if t["id"] == tid), None)
        if rec is None:
            raise KeyError(f"no thread {tid}")
        rec.update(state="closed", closed=time.time(), waiting=None,
                   result=_words(result, "the result", 160) if result else rec.get("result"))
        if rec["steps"]:
            rec["step"] = len(rec["steps"])
        _save(agent, items)
    return rec


def reopen(agent, tid):
    with _lock:
        items = _load(agent)
        rec = next((t for t in items if t["id"] == tid), None)
        if rec is None:
            raise KeyError(f"no thread {tid}")
        if rec["state"] == "closed" and sum(t["state"] == "open" for t in items) >= MAX_OPEN:
            raise ValueError(f"{MAX_OPEN} threads are open already; close one first")
        rec.update(state="open", closed=None, touched=time.time())
        _save(agent, items)
    return rec


def tag(tid, agent=None):
    """The mark that files a message under a thread, with its title when the agent is known, so
    the agent reads the topic at once. Checked, so a tag never names nothing."""
    if not (tid and ID.match(tid)):
        return ""
    rec = get(agent, tid) if agent else None
    if not rec:
        return f"[Thread {tid}]"
    return f"[Thread {tid} · {rec['title'].replace(']', ' ')}{where(rec)}]"


def where(rec):
    """" · Your pick 3/5" or " · closed": where the thread stands, for the mark, so an agent that
    lost its context after a compaction still knows."""
    if rec.get("state") != "open":
        return " · closed"
    steps = rec.get("steps") or []
    if not steps:
        return ""
    at = min(rec.get("step") or 0, len(steps))
    name = steps[at] if at < len(steps) else "done"
    return f" · {name.replace(']', ' ')} {min(at + 1, len(steps))}/{len(steps)}"


# Which turns of the chat belong to which thread, kept by the daemon (an
# empty or old thread made the app page through the whole chat, and "Loading this thread..." never
# ended). A turn is his message and everything after it until his next one, the same turn the app
# draws (web-react/src/screens/chat/threadRows.js). Each one filed under a thread is kept as the
# byte range of its lines in the session file. The file only grows at the end, so a range never
# moves, and each read scans only what was written since the last one. The first read of an old
# chat builds the list from the whole file once.

_index_lock = threading.Lock()
TAG = re.compile(r"(?:^|\n)\[Thread (t[0-9a-f]{6})(?: · [^\]\n]*)?\]")
OPENED = re.compile(r'"thread":\s*"(t[0-9a-f]{6})"')
CHOICE = re.compile(r"^\[Choice [A-Za-z0-9_-]+\] .*? picked: ", re.S)


def _index_path(agent):
    return _path(agent).with_suffix(".turns.json")


def _load_index(agent):
    try:
        got = json.loads(_index_path(agent).read_text())
        return {key: got.get(key) or {} for key in ("files", "turns", "replies")}
    except (OSError, ValueError):
        return {"files": {}, "turns": {}, "replies": {}}


def _his_words(entry):
    """His message if this line starts a turn, else None. The same rows the chat draws as his:
    a prompt queued mid turn, or a user line that is not Claude Code's own note, not a summary,
    and not a pick on a choice card (the chat folds a pick onto its card, so it starts nothing)."""
    from . import transcript
    kind = entry.get("type")
    if kind == "attachment":
        att = entry.get("attachment") or {}
        if att.get("type") == "queued_command" and att.get("commandMode", "prompt") == "prompt":
            return transcript._text_of(att.get("prompt")) or None
        return None
    if kind != "user" or entry.get("isMeta") or entry.get("isCompactSummary"):
        return None
    msg = entry.get("message")
    text = transcript._text_of(msg.get("content")) if isinstance(msg, dict) else ""
    if not text.strip() or CHOICE.match(text.strip()):
        return None
    return text


def _settle(cur):
    """The one thread a turn belongs to, or None, by the app's rule: his mark first, else the
    one thread the agent opened or named in it. Two or more stay in General."""
    if cur.get("tag"):
        return cur["tag"]
    named = set(cur.get("named") or [])
    return named.pop() if len(named) == 1 else None


def _scan(state, path):
    """Reads the session file from where the last scan stopped and files every finished turn."""
    key = str(path)
    f = state["files"].setdefault(key, {"to": 0, "cur": None})
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size < f["to"]:          # the file was replaced: start it again
        f.update(to=0, cur=None)
    if size == f["to"]:
        return f
    at, cur = f["to"], f["cur"]
    with open(path, "rb") as fh:
        fh.seek(at)
        # Line by line, never the whole file: an old chat can be most of a gigabyte.
        for raw in fh:
            if not raw.endswith(b"\n"):
                break           # a line still being written: the next scan reads it whole
            off, at = at, at + len(raw)
            cur = _line(state, key, cur, off, raw)
    f.update(to=at, cur=cur)
    return f


def _line(state, key, cur, off, raw):
    # Most lines are tool calls and results that name no thread: skip them unparsed.
    if (b'"type":"assistant"' in raw and b"thread_" not in raw
            and b'"type":"text"' not in raw and b'"type":"output_text"' not in raw):
        return cur
    if b'"tool_result"' in raw and b"thread" not in raw:
        return cur
    try:
        entry = json.loads(raw)
    except ValueError:
        return cur
    if entry.get("isSidechain"):
        return cur
    words = _his_words(entry)
    if words is not None:
        if cur:
            _file(state, key, cur, off)
        m = TAG.match(words.lstrip()) or TAG.search(words)
        cur = {"start": off, "tag": m.group(1) if m else None, "named": [], "opens": []}
        return cur
    if cur is None:
        return cur
    msg = entry.get("message")
    if entry.get("type") == "assistant" and isinstance(msg, dict):
        from . import transcript
        if transcript._text_of(msg.get("content")):
            try:
                at = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
                cur["reply"] = max(cur.get("reply", 0), at)
            except (AttributeError, KeyError, ValueError):
                pass
    for b in (msg.get("content") if isinstance(msg, dict) else None) or []:
        if not isinstance(b, dict):
            continue
        name = b.get("name") or ""
        if b.get("type") == "tool_use" and re.search(r"(^|__)thread_use$", name):
            tid = (b.get("input") or {}).get("thread")
            if tid and tid not in cur["named"]:
                cur["named"].append(tid)
        elif b.get("type") == "tool_use" and re.search(r"(^|__)thread_open$", name):
            cur["opens"].append(b.get("id"))
        elif b.get("type") == "tool_result" and b.get("tool_use_id") in cur["opens"]:
            m = OPENED.search(json.dumps(b.get("content")))
            if m and m.group(1) not in cur["named"]:
                cur["named"].append(m.group(1))
    return cur


def _file(state, key, cur, end):
    tid = _settle(cur)
    if tid:
        state["turns"].setdefault(tid, []).append([key, cur["start"], end])
        if cur.get("reply"):
            state["replies"][tid] = max(state["replies"].get(tid, 0), cur["reply"])


def _index(agent, path):
    with _index_lock:
        state = _load_index(agent)
        f = _scan(state, path) if path else None
        p = _index_path(agent)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(p)
    return state, f


def reply_times(agent, rec):
    """Reply times for the thread list. Read only the additions to Claude's transcript."""
    from . import transcript
    if rec.get("engine") in ("codex", "opencode"):
        return None
    state, active = _index(agent, transcript.session_file(rec))
    replies = state["replies"]
    if active and (cur := active.get("cur")) and (tid := _settle(cur)) and cur.get("reply"):
        replies[tid] = max(replies.get(tid, 0), cur["reply"])
    return replies


def messages(agent, rec, tid, most=2000):
    """The chat rows of one thread, oldest first, from its turns alone. The turn still running
    counts when it already belongs to the thread."""
    from . import transcript
    if rec.get("engine") in ("codex", "opencode"):
        return None             # their files are not Claude Code's: the app pages the chat
    path = transcript.session_file(rec)
    state, f = _index(agent, path)
    spans = list(state["turns"].get(tid) or [])
    if f and f.get("cur") and _settle(f["cur"]) == tid:
        spans.append([str(path), f["cur"]["start"], f["to"]])
    rows = []
    for key, start, end in spans:
        try:
            with open(key, "rb") as fh:
                fh.seek(start)
                data = fh.read(end - start)
        except OSError:
            continue
        lines, at = [], start
        for raw in data.split(b"\n"):
            if raw.strip():
                lines.append((at, raw))
            at += len(raw) + 1
        rows.extend(transcript.rows_of(lines))
    rows = transcript._fold_choices(rows)
    return {"messages": rows[-most:], "more": len(rows) > most}
