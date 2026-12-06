"""Nudge the owner while an agent works on a recent message. App names stay on the phone."""

import json
import threading

from . import calm, clock, config, logs, quiet, storage

_lock = threading.Lock()

_OLD_APPS = ["com.instagram.android", "com.google.android.youtube", "com.twitter.android",
             "com.reddit.frontpage"]
APPS = [*_OLD_APPS, "com.facebook.katana", "com.snapchat.android"]
DEFAULT = {"on": True, "apps": APPS, "minutes": 5, "look": "A"}
EVENTS = ("shown", "tapped", "dismissed")
WAIT = 30 * 60        # how long his own message to an agent keeps the nudge on anywhere

_sent = {}            # agent id -> when he last sent it a message himself


def sent(agent_id):
    """He just sent this agent a message himself, from the chat or the assist bar."""
    with _lock:
        _sent[agent_id] = clock.now()


def reset():
    with _lock:
        _sent.clear()


def _file():
    config.VAR.mkdir(parents=True, exist_ok=True)
    return config.VAR / "focus.json"


def rules():
    try:
        got = json.loads(_file().read_text())
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    rules = {**DEFAULT, **{k: got[k] for k in DEFAULT if k != "minutes" and k in got}}
    if not got.get("apps_saved") and rules["apps"] == _OLD_APPS:
        rules["apps"] = APPS
    if rules["look"] not in ("A", "B"):
        rules["look"] = "A"
    return rules


def save(body):
    body = body if isinstance(body, dict) else {}
    with _lock:
        now = rules()
        if "on" in body:
            if not isinstance(body["on"], bool):
                raise ValueError("on is true or false")
            now["on"] = body["on"]
        if "apps" in body:
            apps = body["apps"]
            if not isinstance(apps, list) or not all(isinstance(a, str) and 0 < len(a) < 200 for a in apps):
                raise ValueError("apps is a list of package names")
            now["apps"] = apps[:30]
        if "look" in body:
            look = body["look"]
            if look not in ("A", "B"):
                raise ValueError("Choose focus look A or B")
            now["look"] = look
        storage.write_text(_file(), json.dumps({**now, "apps_saved": True}))
    return now


def _replied():
    """The agent whose newest reply he has not read, newest first. None when all are read."""
    from datetime import datetime
    from . import reads, registry, server, transcript
    best = None
    for rec in registry.all():
        read = reads.read_at(rec["id"])
        if read is None:
            continue    # never opened counts as read, as on the app's cards
        try:
            facts = transcript.summary(rec)
            said = server.newest_said(rec["id"], facts.get("last_message"), facts.get("last_message_at"))
            at = datetime.fromisoformat(said["last_message_at"].replace("Z", "+00:00")).timestamp()
        except Exception:
            continue
        if at > read + 1 and (best is None or at > best[1]):
            best = (rec, at, said.get("last_message"))
    return (best[0], best[2]) if best else (None, "")


def _waiting():
    """The agent he messaged in the last 30 minutes, newest first, unless it has answered and he
    has read the answer. None when there is none."""
    from datetime import datetime
    from . import reads, registry, server, transcript
    now = clock.now()
    with _lock:
        recent = sorted(((at, aid) for aid, at in _sent.items() if now - at < WAIT), reverse=True)
        for aid in [aid for aid, at in _sent.items() if now - at >= WAIT]:
            del _sent[aid]
    for at, aid in recent:
        rec = registry.get(aid)
        if not rec:
            continue
        read = reads.read_at(aid)
        try:
            facts = transcript.summary(rec)
            said = server.newest_said(aid, facts.get("last_message"), facts.get("last_message_at"))
            answered = datetime.fromisoformat(said["last_message_at"].replace("Z", "+00:00")).timestamp()
        except Exception:
            answered = None
        if answered and answered > at and read is not None and read >= answered:
            continue    # it answered and he has read it
        return rec
    return None


def _reply_preview(text):
    first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return first[:119].rstrip(" .…") + "…" if first else ""


def phone_rules(r=None):
    """The phone watches while an agent works on a recent owner message."""
    r = rules() if r is None else r
    watch = r["on"] and _waiting() is not None
    return {**{k: r[k] for k in ("apps", "minutes", "look")}, "at_office": watch}


def ask(include_preview=False):
    r = rules()
    waiting = _waiting() if r["on"] else None
    out = {"nudge": False, **{k: r[k] for k in ("apps", "minutes", "look")},
           "at_office": waiting is not None}
    # Calm mode holds nudges, and quiet time is a nap: no card either way.
    if not out["at_office"] or calm.on() or quiet.on():
        return out
    agent, reply = _replied()
    name = waiting.get("name") or waiting["id"]
    mine = agent is not None and agent["id"] == waiting["id"]
    result = {**out, "nudge": True, "line": f"You messaged {name}.",
              "why": f"{name} replied." if mine else f"{name} is on it.",
              "agent_id": waiting["id"], "agent_name": name}
    if include_preview and result["why"].endswith("replied.") and (preview := _reply_preview(reply)):
        result["reply_preview"] = preview
    return result


def event(body):
    what = (body or {}).get("what") if isinstance(body, dict) else None
    if what not in EVENTS:
        raise ValueError("what is shown, tapped or dismissed")
    row = {"at": clock.now(), "what": what}
    with _lock:
        config.VAR.mkdir(parents=True, exist_ok=True)
        logs.append_row(config.VAR / "focus-events.jsonl", json.dumps(row), durable=True)
    return {"ok": True}
