"""Q&A: a page of questions an agent asks the owner, answered in his own words (i want to answer each question myself, so smth like question answer tool, and "dude keeps
updating the card, make it also as an elem in feed").

One Q&A is one live card. It shows in the agent's chat and in the feed, and every change sends the
same card again, so the agent never posts a new one:

    open      the agent asks: a title and the questions (qa_open). A feed post carries it.
    answer    he writes under a question. Kept as he types, so nothing is lost; the agent sees
              nothing until Done.
    ask       he asks about one question instead ("what is it exactly?"). The agent gets that one
              question at once, and answers it with qa_reply. The reply shows under the question.
    done      every answer written since the last Done goes to the agent in one message. The card
              says it is working.
    update    the agent writes a result under each answer it worked on, in a tone: done, working
              or needs (a follow up he answers the same way). It may add questions (qa_update).

    var/qa.jsonl   one JSON line per event, folded on read
"""

import json
import threading
import uuid
from pathlib import Path
from weakref import WeakValueDictionary

from . import clock, config, logs

log = logs.get(__name__)

_lock = threading.Lock()
_receipt_locks = WeakValueDictionary()
_state = None
_listeners = []

TITLE = 120
QUESTION = 600
ANSWER = 4000
RESULT = 600
MAX_QUESTIONS = 30
TONES = ("done", "working", "needs")
CALL_HOURS = 3


def _file():
    return Path(config.VAR) / "qa.jsonl"


def on_change(fn):
    _listeners.append(fn)


def _emit(qa):
    for fn in list(_listeners):
        try:
            fn(qa)
        except Exception:
            log.exception("qa: a listener failed")


def _clip(value, n):
    return str(value or "").strip()[:n]


def _apply(all_qa, ev):
    kind, qid = ev.get("event"), ev.get("id")
    if kind == "open":
        all_qa[qid] = {"id": qid, "agent": ev["agent"], "title": ev["title"], "at": ev["at"],
                       "post": ev.get("post"), "state": "open", "round": 0, "updated": ev["at"],
                       "questions": [_blank(q, 1) for q in ev["questions"]]}
        return
    qa = all_qa.get(qid)
    if not qa:
        return
    qa["updated"] = ev.get("at") or qa["updated"]
    rows = {q["id"]: q for q in qa["questions"]}
    row = rows.get(ev.get("q"))
    if kind == "post":
        qa["post"] = ev["post"]
    elif kind == "answer" and row:
        row["answer"] = ev["text"]
        row["by"] = ""
    elif kind == "fill" and row:
        # His answer, said on a call and written in by the call: it counts as sent at once, so
        # the agent acts on it without waiting for Done.
        row["answer"] = row["sent"] = ev["text"]
        row["by"] = "call"
        row["result"], row["tone"] = "", "working"
        qa["state"] = "working"
    elif kind == "ask" and row:
        ask = {"who": "owner", "text": ev["text"]}
        if ev.get("ask_id"):
            ask["id"] = ev["ask_id"]
        row["thread"].append(ask)
        row["asking"] = True
    elif kind == "ask_refused" and row:
        for conversation in (row, *row.get("history", [])):
            conversation["thread"] = [msg for msg in conversation["thread"]
                                      if msg.get("id") != ev["ask_id"]]
        row["asking"] = bool(row["thread"] and row["thread"][-1]["who"] == "owner")
    elif kind == "reply" and row:
        row["thread"].append({"who": "agent", "text": ev["text"]})
        row["asking"] = False
    elif kind == "done":
        qa["state"] = "working"
        qa["round"] += 1
        answers = ev.get("answers") or {}
        for q in qa["questions"]:
            if q["id"] in answers or q["id"] in ev.get("sent", []):
                q["sent"] = answers.get(q["id"], q["answer"])
                q["result"], q["tone"] = "", "working"
    elif kind == "result" and row:
        if ev["tone"] == "needs":
            # A follow up becomes the question; the round before it is kept, in order, so the
            # card can unfold what was asked and what he said.
            row.setdefault("history", []).append({"q": row.get("asked") or row["text"],
                                                  "a": row.get("sent") or "",
                                                  "thread": row["thread"]})
            row["asked"], row["thread"], row["answer"] = ev["text"], [], ""
        row["result"], row["tone"] = ev["text"], ev["tone"]
    elif kind == "add":
        for q in ev["questions"]:
            qa["questions"].append(_blank(q, qa["round"] + 1))
    elif kind == "settle":
        qa["state"] = ev["state"]


def _blank(q, rnd):
    return {"id": q["id"], "text": q["text"], "answer": "", "sent": None, "thread": [],
            "asking": False, "result": "", "tone": "", "by": "", "round": rnd,
            "asked": q["text"], "history": []}


def _held():
    global _state
    if _state is None:
        _state = {"qa": {}}
        try:
            with open(_file(), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        _apply(_state["qa"], json.loads(line))
                    except (ValueError, KeyError):
                        continue
        except OSError:
            pass
    return _state


def _write(ev):
    ev = dict(ev)
    ev.setdefault("at", clock.now())
    _file().parent.mkdir(parents=True, exist_ok=True)
    logs.append_row(_file(), json.dumps(ev))
    _apply(_held()["qa"], ev)


def _view(qa):
    out = json.loads(json.dumps(qa))
    for i, q in enumerate(out["questions"], 1):
        q["n"] = i
    out["rounds"] = max([q.get("round") or 1 for q in out["questions"]] or [1])
    out["answered"] = sum(1 for q in out["questions"] if q["answer"].strip() or q["sent"])
    out["waiting"] = [q["n"] for q in out["questions"]
                      if q["answer"].strip() and q["answer"] != q["sent"]]
    return out


def agent_view(card):
    """An agent sees the answers the owner already gave it."""
    questions = [dict(q, answer=q.get("sent") or "") for q in card["questions"]]
    return dict(card, questions=questions, answered=sum(bool(q["sent"]) for q in questions),
                waiting=[])


def get(qa_id):
    with _lock:
        qa = _held()["qa"].get(str(qa_id))
        return _view(qa) if qa else None


def _change(qa_id, ev):
    """Write one event and send the whole card again."""
    with _lock:
        qa = _held()["qa"].get(str(qa_id))
        if not qa:
            raise KeyError(f"there is no Q&A {qa_id}")
        _write(dict(ev, id=qa["id"]))
        got = _view(qa)
    _emit(got)
    return got


def _questions(items):
    out = []
    for text in items or []:
        text = _clip(text if isinstance(text, str) else (text or {}).get("text"), QUESTION)
        if text:
            out.append({"id": uuid.uuid4().hex[:6], "text": text})
    return out


def _own(qa_id, agent):
    qa = get(qa_id)
    if not qa:
        raise KeyError(f"there is no Q&A {qa_id}")
    if qa["agent"] != agent:
        raise PermissionError("that Q&A belongs to another agent")
    return qa


def _row(qa, question):
    """A question by its number on the card, or its id."""
    for q in qa["questions"]:
        if str(question) in (str(q["n"]), q["id"]):
            return q
    raise ValueError(f"there is no question {question} on that Q&A")


# -- the agent's side -------------------------------------------------------------

def open_(agent, title, questions):
    from . import posts, registry
    if not registry.get(agent):
        raise ValueError("say which agent asks")
    title = _clip(title, TITLE) or "Questions"
    rows = _questions(questions)
    if not rows:
        raise ValueError("a Q&A needs at least one question")
    if len(rows) > MAX_QUESTIONS:
        raise ValueError(f"at most {MAX_QUESTIONS} questions; split them into two Q&As")
    qid = uuid.uuid4().hex[:10]
    with _lock:
        _write({"event": "open", "id": qid, "agent": agent, "title": title, "questions": rows})
    # The same card in the feed. The post carries the Q&A's id; posts.py draws it live.
    post = posts.post(agent, title, kind="Q&A", qa=qid)
    return _change(qid, {"event": "post", "post": post["id"]})


def reply(agent, qa_id, question, text):
    qa = _own(qa_id, agent)
    row = _row(qa, question)
    text = _clip(text, ANSWER)
    if not text:
        raise ValueError("a reply needs text")
    return _change(qa["id"], {"event": "reply", "q": row["id"], "text": text})


def _receipt_lock(qa_id):
    with _lock:
        return _receipt_locks.setdefault(str(qa_id), threading.Lock())


def update(agent, qa_id, results=None, add=None, closed=False):
    # A result can arrive the moment the engine gets the answer. Record the receipt first.
    with _receipt_lock(qa_id):
        return _update(agent, qa_id, results, add, closed)


def _update(agent, qa_id, results, add, closed):
    qa = _own(qa_id, agent)
    events = []
    for item in results or []:
        item = item or {}
        row = _row(qa, item.get("question"))
        tone = str(item.get("tone") or "done")
        if tone not in TONES:
            raise ValueError(f"tone is one of {', '.join(TONES)}")
        text = _clip(item.get("result"), RESULT)
        if not text:
            raise ValueError(f"question {row['n']}: a result needs words")
        events.append({"event": "result", "q": row["id"], "text": text, "tone": tone})
    more = _questions(add)
    if len(qa["questions"]) + len(more) > MAX_QUESTIONS:
        raise ValueError(f"at most {MAX_QUESTIONS} questions on one Q&A")
    if more:
        events.append({"event": "add", "questions": more})
    if not events and not closed:
        raise ValueError("give results, questions to add, or closed")
    got = qa
    for ev in events:
        got = _change(qa["id"], ev)
    if more or any(ev.get("tone") == "needs" for ev in events):
        # Something needs him again: the post goes back to the top of his feed.
        from . import posts
        if got.get("post"):
            posts.bump(got["post"])
    busy = any(q["tone"] == "working" for q in got["questions"])
    state = "closed" if closed else ("working" if busy else "open")
    if state != got["state"]:
        got = _change(qa["id"], {"event": "settle", "state": state})
    return got


def fill(agent, qa_id, question, text, by_call=True):
    """His answer from a call, in his words, written in by the call or by the agent after it.
    Only with a call between them in the last few hours: outside a call, only he answers."""
    from . import agentcall, broker
    qa = _own(qa_id, agent)
    if not agentcall.recent(agent, CALL_HOURS * 3600):
        raise PermissionError("only his own words from a call with you can answer for him; "
                              "there was no call in the last few hours")
    row = _row(qa, question)
    text = _clip(text, ANSWER)
    if not text:
        raise ValueError("an answer needs his words")
    got = _change(qa["id"], {"event": "fill", "q": row["id"], "text": text})
    if by_call:
        broker.send(qa["agent"],
                    f"[Q&A {qa['id']}: {qa['title']}] On the call, the owner answered question "
                    f"{row['n']}, \"{row['text']}\": {text}\nAct on it now, then write the result "
                    f"under it with qa_update(qa_id=\"{qa['id']}\", results=[{{question: {row['n']}, "
                    "result, tone}]).", wake=True)
    return got


def open_for(agent):
    """The questions still waiting on him, in this agent's open Q&As: for its calls."""
    with _lock:
        mine = [_view(q) for q in _held()["qa"].values()
                if q["agent"] == agent and q["state"] != "closed"]
    out = []
    for qa in mine:
        rows = [q for q in qa["questions"] if not q["sent"] or q["tone"] == "needs"]
        if rows:
            out.append({"id": qa["id"], "title": qa["title"],
                        "questions": [{"n": q["n"], "text": q["result"] if q["tone"] == "needs"
                                       and q["result"] else q["text"]} for q in rows]})
    return out


# -- his side -----------------------------------------------------------------------

def answer(qa_id, question, text):
    qa = get(qa_id)
    if not qa:
        raise KeyError(f"there is no Q&A {qa_id}")
    row = _row(qa, question)
    return _change(qa["id"], {"event": "answer", "q": row["id"], "text": _clip(text, ANSWER)})


def ask(qa_id, question, text):
    from . import broker
    qa = get(qa_id)
    if not qa:
        raise KeyError(f"there is no Q&A {qa_id}")
    row = _row(qa, question)
    text = _clip(text, ANSWER)
    if not text:
        raise ValueError("an ask needs words")
    ask_id = uuid.uuid4().hex
    question_id = row["id"]
    _change(qa["id"], {"event": "ask", "q": question_id, "text": text, "ask_id": ask_id})
    asked = row.get("asked") or row["text"]
    prompt = (f'[Q&A {qa["id"]}, question {row["n"]}] the owner asks about "{asked}": {text}\n'
              f'Answer him with qa_reply(qa_id="{qa["id"]}", question={row["n"]}, '
              "text=...), short and plain. He answers the question itself later.")
    try:
        accepted = broker.send(qa["agent"], prompt, wake=True)
        if not accepted:
            raise RuntimeError("the agent could not take this question. Press Ask to try again.")
    except Exception:
        _change(qa["id"], {"event": "ask_refused", "q": question_id, "ask_id": ask_id})
        raise
    return get(qa["id"])


def done(qa_id):
    """Give the agent every new answer in one message and record what it received."""
    receipt = _receipt_lock(qa_id)
    if not receipt.acquire(blocking=False):
        raise RuntimeError("this Q&A is updating. Press Done to try again.")
    try:
        return _send_answers(qa_id)
    finally:
        receipt.release()


def _send_answers(qa_id):
    from . import broker
    with _lock:
        card = _held()["qa"].get(str(qa_id))
        if not card:
            raise KeyError(f"there is no Q&A {qa_id}")
        qa = _view(card)
        fresh = [q for q in qa["questions"] if q["answer"].strip() and q["answer"] != q["sent"]]
        if not fresh:
            raise ValueError("nothing new is answered yet")
    lines = [f"{q['n']}. {q.get('asked') or q['text']}\n   His answer: {q['answer'].strip()}"
             for q in fresh]
    open_n = [str(q["n"]) for q in qa["questions"] if not q["answer"].strip() and not q["sent"]]
    accepted = broker.send(qa["agent"],
                f"[Q&A {qa['id']}: {qa['title']}] the owner answered {len(fresh)} "
                f"question{'s' if len(fresh) != 1 else ''}. These are his own words:\n\n"
                + "\n".join(lines)
                + (f"\n\nStill unanswered: {', '.join(open_n)}." if open_n else "")
                + f"\n\nAct on them. Then write the result under each with qa_update(qa_id=\"{qa['id']}\", "
                "results=[{question, result, tone}]): tone done when it is done, working while it "
                "runs, needs for a follow up question he must answer. Keep each result to one line. "
                "Update the same card as the work moves; never post a new one.", wake=True)
    if not accepted:
        raise RuntimeError("the agent could not take these answers. Press Done to try again.")
    return _change(qa["id"], {"event": "done", "answers": {q["id"]: q["answer"] for q in fresh}})


def reset():
    global _state
    with _lock:
        _state = None
    _listeners.clear()
