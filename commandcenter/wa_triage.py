"""WhatsApp triage: every 30 minutes, Jev reads the new messages in the followed chats and wakes
the agent that owns a chat when a message is very likely something the owner must do.

the owner's spec, 9 October 2026:
    every 30 minutes, across every followed chat
    new messages only: a bookmark per chat, and old messages are never read again
    a message passes only when Jev puts it strictly above 0.9 as task related
    it goes to the agent that owns the chat, as a message that wakes it, with that message alone:
    no neighbouring messages for context (an idea he scratched)
    the agents' own reads three times a day stay as they are

A chat followed for the first time starts its bookmark now, so its history is not triaged.
When Jev fails, the bookmark stays put and the same messages are tried at the next run.
Nothing here logs a message's words.
"""

import json
import threading
import time

from . import config, logs, registry, whatsapp

log = logs.get(__name__)

EVERY = 30 * 60
ABOVE = 0.9
TEXT_CHARS = 700

CRITERIA = {
    "true": "The message asks the owner to do, decide, answer, attend, buy, send or remember "
            "something, or records a plan, commitment or deadline that is his.",
    "false": "Chat that needs nothing from the owner: news, jokes, reactions, greetings, thanks, "
             "or something already done.",
}

_lock = threading.Lock()
_started = False


def _bookmarks():
    try:
        return json.loads((whatsapp._dir() / "triage.json").read_text())
    except (OSError, ValueError):
        return {}


def _save(marks):
    path = whatsapp._dir() / "triage.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(marks))
    tmp.replace(path)


def _new_messages(cid, since):
    try:
        raw = (whatsapp._dir() / "messages" / f"{whatsapp.safe_id(cid)}.jsonl").read_text()
    except FileNotFoundError:
        return []
    out = []
    for row in raw.splitlines():
        try:
            m = json.loads(row)
        except ValueError:
            continue
        if (m.get("at") or 0) > since and (m.get("text") or "").strip():
            out.append(m)
    return out


def _question(text):
    return {"type": "noul",
            "instructions": {
                "situation": "A message in one of the owner's WhatsApp chats. Judge it on its own "
                             "words; there is no other context.",
                "message": text,
                "question": "Is this message something the owner needs to act on?"},
            "criteria": CRITERIA}


def run_once(now=None):
    """One pass. Returns how many messages went to agents."""
    from . import broker, memory
    if not config.TYPESAFE_KEY:
        log.info("whatsapp triage: no TypeSafe key, skipped")
        return 0
    now = now or time.time()
    with _lock:
        marks = _bookmarks()
        allow = whatsapp.allowlist()
        todo, moved = [], {}
        for cid, r in allow.items():
            if not r.get("agent") or not registry.get(r["agent"]):
                continue
            if cid not in marks:
                moved[cid] = now          # followed just now: start from here
                continue
            new = _new_messages(cid, marks[cid])
            if new:
                todo.append((cid, r, new))
        sent = 0
        if todo:
            items, questions, n = {}, {}, 0
            for cid, r, new in todo:
                for m in new:
                    key = f"w{n}"
                    n += 1
                    text = str(m.get("text") or "")[:TEXT_CHARS]
                    items[key] = (cid, r, m)
                    questions[key] = _question(f"{m.get('from') or '?'}: {text}")
            try:
                got = memory.post_jev({"state": {"messages": [q["instructions"]["message"]
                                                               for q in questions.values()]},
                                       "model": memory.JEV_MODEL, "questions": questions},
                                      config.TYPESAFE_KEY, timeout=60)
                answers = got.get("answers") if isinstance(got, dict) else {}
            except Exception as exc:
                log.info("whatsapp triage: Jev failed, %s; the same messages are tried next time",
                         str(exc).split(":")[0][:80])
                if moved:
                    _save(dict(marks, **moved))
                return 0
            for key, (cid, r, m) in items.items():
                p = ((answers or {}).get(key) or {}).get("noul")
                if isinstance(p, (int, float)) and p > ABOVE:
                    when = time.strftime("%a %d %b %H:%M", time.localtime(m.get("at") or now))
                    broker.send(r["agent"],
                                f"[WhatsApp, likely for the owner to act on, Jev {p:.2f}]\n"
                                f"{when} [{r.get('name') or cid}] {m.get('from') or '?'}: "
                                f"{m.get('text') or ''}\n"
                                "If it is a real follow up, offer it with offer_task.",
                                wake=True)
                    sent += 1
            for cid, r, new in todo:
                moved[cid] = max(m.get("at") or 0 for m in new)
        if moved:
            _save(dict(marks, **moved))
    log.info("whatsapp triage: %d new messages read, %d passed to agents",
             sum(len(n) for _, _, n in todo), sent)
    return sent


def _loop():
    while True:
        time.sleep(EVERY)
        try:
            run_once()
        except Exception:
            log.exception("whatsapp triage: a run failed")


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="whatsapp-triage", daemon=True).start()
