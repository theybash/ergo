"""Which tasks have an answer he has not seen ("if I am messaged a task
and the reply has come ... just a small mint dot").

His message about a task carries its bracket ("[About his own task <id>: ...]", or "[About task
<id>: ...]" for an offer). When the agent's turn after it ends, the task is marked answered. When
he opens the task, it is marked seen. The dot shows while answered is later than seen. Nothing
else lights it: nags, reports and the agent's own updates carry no bracket of his.
"""
import json
import re
import threading

from . import clock, config

ABOUT = re.compile(r"\[About (?:his own )?task ([0-9a-f]{10})\b")
_lock = threading.Lock()
_waiting = {}      # agent -> task id his last message was about


def _path():
    return config.VAR / "task-replies.json"


def _load():
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def _save(data):
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(_path())


def asked(agent, text):
    """He sent this agent a message. Remember the task it is about, if any."""
    m = ABOUT.search(text or "")
    with _lock:
        if m:
            _waiting[agent] = m.group(1)
        else:
            _waiting.pop(agent, None)


def answered(agent):
    """The agent's turn ended. If it answered a task message of his, the task gets its dot."""
    with _lock:
        tid = _waiting.pop(agent, None)
        if not tid:
            return None
        data = _load()
        data.setdefault(tid, {})["replied"] = clock.now()
        _save(data)
    return tid


def seen(task_id):
    with _lock:
        data = _load()
        if task_id in data:
            data[task_id]["seen"] = clock.now()
            _save(data)
    return {"ok": True}


def unseen():
    """Task ids with an answer newer than his last look."""
    with _lock:
        data = _load()
    return [t for t, d in data.items() if d.get("replied", 0) > d.get("seen", 0)]
