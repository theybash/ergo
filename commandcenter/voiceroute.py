"""His words on an agent's call, sent to the agent itself, and its answer spoken back.

the voice is not smart enough to answer work questions itself. On a call
he places from an agent's chat, Jev reads each finished line of his and says whether the voice can
answer it from the call, or whether it needs the agent: its files, its work, its history. The
browser asks Jev (judge.route); this module does what follows a yes.

    start   his exact words go to the agent's chat, and the agent's answer is waited for
    wait    one long wait, which comes back with the answer or at the next progress moment

The progress moments are his numbers: the first line after about 8 seconds, then at most one line
every 25 to 30 seconds. Never one per tool call: the kinds of step the agent takes are kept, in
plain words ("reading files", "searching"), and each moment hands over the ones since the last.

Only a chat engine agent sends tool lines. A terminal agent still answers; its progress lines just
say it is still working.
"""

import collections
import threading
import time
import uuid

from . import broker, cords, logs

log = logs.get(__name__)

# His numbers, 17 October 2026: about 8 seconds, then every 25 to 30.
FIRST = 8.0
EVERY = 27.0

# How long an agent that is still working may take. A routed question is his own, and he is told
# what it is doing as it works, so a real piece of work is waited for. An agent that has stopped
# working is waited for no longer than ASK.
ASK = 90.0
WORKING_LIMIT = 300.0

# One wait holds a server thread at most this long. The browser asks again.
WAIT_CAP = 40.0

# A route that has ended is forgotten after this. Its answer is in the agent's chat anyway.
KEEP = 600.0

# Right after a route starts, the voice's own propose and ask_agent for the same words are refused.
# Past this, a new propose is a new request.
FRESH = 20.0

TOOL_LINES = 3
ANSWER_CHARS = 3000

# What a tool is, in words he can hear. A file path or a command read aloud is noise, so the voice
# gets the kind of step and nothing else. A tool not named here is "working".
STEPS = (
    (("Read", "NotebookRead"), "reading files"),
    (("Grep", "Glob", "LS", "ToolSearch"), "searching"),
    (("Bash",), "running commands"),
    (("Edit", "Write", "MultiEdit", "NotebookEdit"), "writing"),
    (("WebSearch", "WebFetch"), "looking on the web"),
    (("Agent", "Task"), "handing part of it to a helper"),
)


def step_words(name):
    name = str(name or "")
    if name.startswith("mcp__platform__browser"):
        return "using the browser"
    if name.startswith("mcp__platform__"):
        return "checking Ergo"
    for names, words in STEPS:
        if name in names:
            return words
    return "working"

_lock = threading.Condition()
_routes = {}
_proposed = {}      # call id -> when the voice last proposed on it
_asking = collections.Counter()   # call id -> the voice's own ask_agent calls in flight


def _sweep(now):
    for rid in [r for r, rec in _routes.items() if rec["ended"] and now - rec["ended"] > KEEP]:
        _routes.pop(rid, None)


def open_for(call_id, within=None):
    """The route of this call still waiting on the agent, or one that started within `within`
    seconds. None when there is none."""
    now = time.monotonic()
    with _lock:
        for rec in _routes.values():
            if rec["call"] != call_id:
                continue
            if within is not None and now - rec["started"] <= within:
                return rec["id"]
            if within is None and not rec["ended"]:
                return rec["id"]
    return None


def proposed(call_id):
    """The voice proposed on this call. In Auto mode that is sent at once, so a route for the same
    words right after it would send them twice."""
    with _lock:
        _proposed[call_id] = time.monotonic()


def asking(call_id, delta):
    """The voice's own ask_agent started (+1) or ended (-1) on this call. A route while one runs
    would send the same words twice."""
    with _lock:
        _asking[call_id] += delta
        if _asking[call_id] <= 0:
            del _asking[call_id]


def _prompt(text):
    return (f"[the owner, on a voice call with you, said] {text}\n\nHe is still on the call and "
            "hears your answer. End with two or three plain sentences he can hear. If his words "
            "read oddly, call_transcript has the call.")


def start(call, text, busy=False):
    """Send his words to the call's agent and start waiting. {ok, id} or {ok: False, said}."""
    words = " ".join(str(text or "").split())
    if not words:
        return {"ok": False, "said": "Nothing to send."}
    if busy:
        return {"ok": False, "busy": True}
    agent = call["agent"]
    now = time.monotonic()
    with _lock:
        _sweep(now)
        if now - _proposed.get(call["id"], -FRESH) < FRESH:
            return {"ok": False, "proposed": True}
        if _asking.get(call["id"]):
            return {"ok": False, "asking": True}
        for rec in _routes.values():
            if rec["call"] == call["id"] and not rec["ended"]:
                return {"ok": False, "open": rec["id"], "said": "Still waiting on the last one."}
        rid = uuid.uuid4().hex[:12]
        rec = {"id": rid, "call": call["id"], "agent": agent, "started": now, "ended": 0.0,
               "reply": None, "lines": [], "seen": 0}
        _routes[rid] = rec

    def heard(frame):
        if not isinstance(frame, dict) or frame.get("t") != "tool":
            return
        words = step_words(frame.get("name"))
        with _lock:
            if not rec["lines"] or rec["lines"][-1] != words:
                rec["lines"].append(words)

    def run():
        broker.listen(agent, heard)
        reply = None
        try:
            reply = cords.ask(agent, _prompt(words), timeout=ASK, working_limit=WORKING_LIMIT)
        except Exception:
            log.exception("route %s: the ask to %s failed", rid, agent)
        finally:
            broker.unlisten(agent, heard)
            with _lock:
                rec["reply"] = (reply or "")[:ANSWER_CHARS]
                rec["ended"] = time.monotonic()
                _lock.notify_all()
        log.info("route %s: call %s -> %s, %s after %d s", rid, call["id"], agent,
                 "answered" if reply else "no answer", int(rec["ended"] - rec["started"]))

    threading.Thread(target=run, name=f"route-{rid}", daemon=True).start()
    return {"ok": True, "id": rid}


def wait(call, rid, step=0, cap=WAIT_CAP):
    """Wait for the answer, or for progress moment number `step` (0 is the first, at FIRST).

    {done: True, ok, reply} with the answer, or {done: False, step, seconds, doing}: `doing` is
    the kinds of step the agent took since the last moment, in plain words, newest last, at most
    TOOL_LINES of them."""
    try:
        step = max(0, int(step or 0))
    except (TypeError, ValueError):
        step = 0
    with _lock:
        rec = _routes.get(str(rid or ""))
        if not rec or rec["call"] != call["id"]:
            return {"done": True, "ok": False, "said": "No such question on this call."}
        due = rec["started"] + FIRST + step * EVERY
        give_up = time.monotonic() + cap
        while not rec["ended"]:
            now = time.monotonic()
            if now >= due or now >= give_up:
                break
            _lock.wait(min(due, give_up) - now)
        if rec["ended"]:
            return {"done": True, "ok": bool(rec["reply"]), "reply": rec["reply"]}
        if time.monotonic() < due:
            # The cap, not a moment. Nothing to say; the browser asks again.
            return {"done": False, "step": step, "quiet": True}
        doing = rec["lines"][rec["seen"]:][-TOOL_LINES:]
        rec["seen"] = len(rec["lines"])
        return {"done": False, "step": step + 1, "doing": doing,
                "seconds": int(time.monotonic() - rec["started"])}


def reset():
    with _lock:
        _routes.clear()
        _proposed.clear()
        _asking.clear()
