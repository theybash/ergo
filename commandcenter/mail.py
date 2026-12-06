"""Email drafts: what an agent would send, for the owner to send with a tap.

An agent drafts with email_draft: to, subject, body, an optional cc, files from its own outbox to
attach, and the time it would send it. Nothing is sent. The card shows in Insights, in the
agent's chat and in the feed, and only the owner's tap sends:

    Send          "Are you sure?", then it waits UNDO_SECONDS so the owner can take it back, then
                  it goes
    the clock     one tap: at the time the agent suggested; a long press: a time the owner picks.
                  The same "Are you sure?" first. The daemon holds it and sends it at its time

The mail goes out through Gmail from PLATFORM_MAIL_FROM, with the OAuth token in the file
PLATFORM_GMAIL_TOKEN names (default var/mail/gmail-token.json: client_id, client_secret,
refresh_token, and optionally token_uri). The token needs the gmail.compose scope. It is read and
refreshed in memory; the file is never written here.

A queued mail survives a restart: serve() calls rearm(). One whose time passed while the laptop
was off still goes, unless it is more than LATE_SECONDS late; then it is a draft again, marked as
missed, because a mail sent hours after its moment may be worse than none.

Nothing here logs a body. The log has the draft id, the agent and the outcome.
"""

import base64
import html
import json
import mimetypes
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid
from email.message import EmailMessage
from pathlib import Path

from . import config, logs, registry

log = logs.get(__name__)

FROM = os.environ.get("PLATFORM_MAIL_FROM", "").strip()
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

UNDO_SECONDS = 60
LATE_SECONDS = 6 * 3600
MAX_BODY = 20000
MAX_ATTACH = 20 * 1024 * 1024
ADDRESS = re.compile(r"^[^@\s,<>]+@[^@\s,<>]+\.[^@\s,<>]+$")

_lock = threading.Lock()
_timers = {}
_listeners = []
_access = {"token": None, "until": 0}


def _file():
    return Path(config.VAR) / "mail" / "drafts.json"


def _rows():
    try:
        got = json.loads(_file().read_text())
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def _save(rows):
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, indent=1))
    tmp.replace(path)


def on_change(fn):
    _listeners.append(fn)


def _emit():
    for fn in list(_listeners):
        try:
            fn()
        except Exception:
            log.exception("mail: a listener failed")


def _addresses(value):
    items = value if isinstance(value, list) else str(value or "").replace(";", ",").split(",")
    out = [str(a).strip() for a in items if str(a).strip()]
    bad = [a for a in out if not ADDRESS.match(a)]
    if bad:
        raise ValueError(f"not an email address: {bad[0]}")
    return out


def _personal_agent(agent_id):
    rec = registry.get(str(agent_id or ""))
    if not rec:
        raise ValueError("no such agent")
    return rec


def draft(agent_id, to, subject, body, cc=None, attach=None, send_at=None):
    """An agent's email for the owner to send. Stored; nothing is sent."""
    rec = _personal_agent(agent_id)
    to = _addresses(to)
    if not to:
        raise ValueError("say who it is to")
    cc = _addresses(cc)
    body = str(body or "").strip()
    if not body:
        raise ValueError("the email is empty")
    if len(body) > MAX_BODY:
        raise ValueError(f"an email is at most {MAX_BODY} characters")
    files = _attachments(rec, attach)
    suggest = None
    if send_at not in (None, ""):
        suggest = _when(send_at)
    item = {"id": f"m{uuid.uuid4().hex}", "agent": rec["id"], "to": to, "cc": cc,
            "subject": str(subject or "").strip()[:300], "body": body, "attach": files,
            "suggest_at": suggest, "state": "draft", "send_at": None, "at": int(time.time())}
    with _lock:
        _save(_rows() + [item])
    log.info("mail: %s drafted %s", rec["id"], item["id"])
    _emit()
    return item


def _attachments(rec, attach):
    """File names from the agent's own outbox, checked: they exist, and 20 MB at most together."""
    from . import files
    names = attach if isinstance(attach, list) else ([attach] if attach else [])
    accepted, total = [], 0
    for name in names:
        name = str(name or "").strip()
        if not name or "/" in name or "\\" in name:
            raise ValueError(f"no file called {name or '(none)'} in your outbox to attach")
        try:
            with files.open_download(rec, name) as source:
                total += os.fstat(source.fileno()).st_size
        except OSError:
            raise ValueError(f"{name} is missing or a link outside your outbox") from None
        accepted.append(name)
    if total > MAX_ATTACH:
        raise ValueError("the attachments are over 20 MB together")
    return accepted


def _when(value):
    """A time as a number of seconds, or local "YYYY-MM-DD HH:MM"."""
    if isinstance(value, (int, float)):
        return int(value)
    import datetime as _dt
    try:
        return int(_dt.datetime.strptime(" ".join(str(value).split()), "%Y-%m-%d %H:%M").timestamp())
    except ValueError:
        raise ValueError("give the time as YYYY-MM-DD HH:MM, the owner's local time")


def listing():
    names = {a["id"]: a.get("name") or a["id"] for a in registry.all(include_hidden=True)}
    return {"drafts": [dict(d, agent_name=names.get(d.get("agent"), d.get("agent")))
                       for d in _rows()]}


# What an edit can change, and what the agent sees of his changes (through
# Scout: "your edits saved where I can read them").
FIELDS = ("to", "cc", "subject", "body", "attach")
KEEP_EDITS = 20


def _apply(row, edits, by):
    """Change a draft and record who changed what. The agent's first version is kept as original,
    so an agent can see what the owner rewrote. Returns the fields that changed."""
    before = {k: row.get(k) for k in FIELDS}
    _edit(row, edits)
    changed = [k for k in FIELDS if row.get(k) != before[k]]
    if changed:
        row.setdefault("original", before)
        now = int(time.time())
        row.update(edited_by=by, edited_at=now, rev=int(row.get("rev") or 0) + 1)
        row["edits"] = (row.get("edits") or [])[-(KEEP_EDITS - 1):] + [
            {"by": by, "at": now, "fields": changed}]
    return changed


def _edit(row, edits):
    edits = edits or {}
    if "to" in edits:
        row["to"] = _addresses(edits["to"]) or row["to"]
    if "cc" in edits:
        row["cc"] = _addresses(edits["cc"])
    if "subject" in edits:
        row["subject"] = str(edits["subject"] or "").strip()[:300]
    if "body" in edits and str(edits["body"] or "").strip():
        row["body"] = str(edits["body"]).strip()[:MAX_BODY]
    if "attach" in edits:
        row["attach"] = list(edits["attach"] or [])


def schedule(draft_id, when=None, edits=None):
    """The owner's tap. when None is Send: now plus the undo time. Otherwise a moment they confirmed."""
    now = time.time()
    at = int(now + UNDO_SECONDS) if when in (None, "") else _when(when)
    if at < now + UNDO_SECONDS:
        at = int(now + UNDO_SECONDS)
    with _lock:
        rows = _rows()
        row = next((r for r in rows if r.get("id") == draft_id), None)
        if not row:
            raise KeyError("no such draft")
        _apply(row, edits, "owner")
        row.update(state="queued", send_at=at, error=None)
        _save(rows)
    _arm(draft_id, at)
    log.info("mail: %s queued for %s", draft_id, time.strftime("%H:%M", time.localtime(at)))
    _emit()
    return dict(row)


def cancel(draft_id):
    """Undo, or take a scheduled mail back. It is a draft again."""
    with _lock:
        rows = _rows()
        row = next((r for r in rows if r.get("id") == draft_id), None)
        if not row:
            raise KeyError("no such draft")
        if row.get("state") == "sending":
            raise ValueError("it is already going out")
        row.update(state="draft", send_at=None)
        _save(rows)
    t = _timers.pop(draft_id, None)
    if t:
        t.cancel()
    _emit()
    return dict(row)


def _own(row, agent_id):
    """An agent may change only its own draft, and only while it is a draft."""
    if agent_id is not None:
        _personal_agent(agent_id)
        if row.get("agent") != agent_id:
            raise PermissionError("that draft is another agent's")


def _fresh(row, edits):
    """An agent's edit must not overwrite words the owner changed since it last saw the draft.

    Each field is decided alone, against the rev the agent read in email_drafts: a field he changed
    after that rev refuses the edit, whatever the agent changed in between. Without a rev, any
    field he ever changed refuses it. Each kept edit is one rev step, the last one is the row's."""
    based = edits.pop("rev", None)
    rev = int(row.get("rev") or 0)
    kept = row.get("edits") or []
    based = int(based) if based not in (None, "") else 0
    if based > rev or based < rev - len(kept):
        raise ValueError("that rev is not one this draft can check; read it again with "
                         "email_drafts and pass its rev")
    his = set()
    for i, e in enumerate(kept):
        if e.get("by") == "owner" and rev - (len(kept) - 1 - i) > based:
            his.update(e.get("fields") or [])
    hit = sorted(his & set(edits))
    if hit:
        raise ValueError(f"the owner changed {', '.join(hit)} on this draft after you read it; "
                         "read it with email_drafts, keep his words, and pass its rev to email_edit")


def update(draft_id, edits, by="owner", agent_id=None):
    """Save an edit without sending. the owner's edits from the card, or the agent's own changes to
    its draft (to, cc, subject, body, attach, send_at). A queued mail must be taken back first."""
    edits = dict(edits or {})
    with _lock:
        rows = _rows()
        row = next((r for r in rows if r.get("id") == draft_id), None)
        if not row:
            raise KeyError("no such draft")
        _own(row, agent_id)
        if row.get("state") != "draft":
            raise ValueError("it is queued to send; take it back first")
        if agent_id is not None:
            _fresh(row, edits)
        if "attach" in edits:
            edits["attach"] = _attachments(registry.get(row["agent"]), edits["attach"])
        if "send_at" in edits:
            row["suggest_at"] = _when(edits["send_at"]) if edits["send_at"] not in (None, "") else None
        changed = _apply(row, edits, by)
        _save(rows)
    if changed or "send_at" in edits:
        log.info("mail: %s edited by %s (%s)", draft_id, by, ", ".join(changed) or "time")
        _emit()
    return dict(row)


def mine(agent_id):
    """An agent's own drafts as they stand now, with the owner's edits marked."""
    rec = _personal_agent(agent_id)
    return {"drafts": [d for d in _rows() if d.get("agent") == rec["id"]]}


def discard(draft_id, agent_id=None):
    with _lock:
        rows = _rows()
        row = next((r for r in rows if r.get("id") == draft_id), None)
        if not row:
            raise KeyError("no such draft")
        _own(row, agent_id)
        if row.get("state") == "sending":
            raise ValueError("it is already going out")
        # A mail he queued or scheduled is his. An agent may drop only its own draft, as _own's
        # rule says, not quietly cancel a send he chose.
        if agent_id is not None and row.get("state") not in (None, "draft"):
            raise PermissionError("the owner has queued this mail; only he can take it back")
        _save([r for r in rows if r.get("id") != draft_id])
    t = _timers.pop(draft_id, None)
    if t:
        t.cancel()
    _emit()
    return {"ok": True}


def _arm(draft_id, at):
    old = _timers.pop(draft_id, None)
    if old:
        old.cancel()
    t = threading.Timer(max(0.0, at - time.time()), _fire, args=(draft_id,))
    t.daemon = True
    _timers[draft_id] = t
    t.start()


def rearm():
    """At start: every queued mail gets its timer back. One far past its time is a draft again."""
    now = time.time()
    late = []
    with _lock:
        rows = _rows()
        for r in rows:
            if r.get("state") in ("queued", "sending"):
                if now - (r.get("send_at") or now) > LATE_SECONDS:
                    r.update(state="draft", send_at=None,
                             error="It missed its time while the laptop was off. Send it again.")
                    late.append(r["id"])
                else:
                    r["state"] = "queued"
        _save(rows)
    for r in rows:
        if r.get("state") == "queued":
            _arm(r["id"], r.get("send_at") or now)
    if late:
        log.info("mail: %d queued mails missed their time", len(late))
        _emit()


def _fire(draft_id):
    with _lock:
        rows = _rows()
        row = next((r for r in rows if r.get("id") == draft_id), None)
        if not row or row.get("state") != "queued" or (row.get("send_at") or 0) > time.time() + 1:
            return
        row["state"] = "sending"
        _save(rows)
    _timers.pop(draft_id, None)
    try:
        sent = _send(row)
    except Exception as exc:
        log.warning("mail: %s did not go: %s", draft_id, exc)
        with _lock:
            rows = _rows()
            for r in rows:
                if r.get("id") == draft_id:
                    r.update(state="draft", send_at=None, error=f"Not sent: {exc}")
            _save(rows)
        _emit()
        return
    with _lock:
        _save([r for r in _rows() if r.get("id") != draft_id])
    log.info("mail: %s sent for %s", draft_id, row["agent"])
    _emit()
    _tell(row, sent)


def _tell(row, sent):
    """The agent hears it went, so a job agent knows the application is in."""
    from . import broker
    try:
        his = sorted({f for e in row.get("edits") or [] if e.get("by") == "owner"
                      for f in e.get("fields") or []})
        note = f" He changed the {', '.join(his)} before sending." if his else ""
        broker.send(row["agent"], f"[Email sent] the owner sent your draft to {', '.join(row['to'])}: "
                                  f"\"{row['subject']}\". Gmail id {sent.get('id', '?')}.{note}",
                    wake=False)
    except Exception:
        log.exception("mail: could not tell %s", row["agent"])


# A line this long that runs straight into the next is a hard wrap, not a line he meant.
WRAPPED = 60
SHORT_LINE = 40
LIST_LINE = re.compile(r"^\s*([-*\u2022]|\d+[.)])\s")


def _kept(line):
    """A line that keeps its own place: a list item, a quote, code, or a URL on its own."""
    return (not line.strip() or LIST_LINE.match(line) or line.lstrip().startswith(">")
            or line.startswith(("    ", "\t")) or " " not in line.strip())


def _paragraphs(body):
    """The body as paragraphs, each a list of its lines, with hard wraps joined.

    the owner's rule: he sends from his phone, and a body wrapped at about 78 characters shows as a
    narrow column in Gmail. So a long line of prose that runs into the next is joined to it,
    judged on the line as written, so one join never makes the next. A short line ("Best," then
    "the owner"), a list item, a quoted reply, code and a URL keep their own lines."""
    out = []
    text = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    for block in re.split(r"\n[ \t]*\n", text):
        lines, prev = [], None
        for line in block.split("\n"):
            line = line.rstrip()
            # A sentence that ends the line, before a short one ("Best regards,"), is a line
            # break he meant.
            if (prev is not None and len(prev) >= WRAPPED and not _kept(prev)
                    and not _kept(line)
                    and not (re.search(r"[.!?:]$", prev) and len(line) < SHORT_LINE)):
                lines[-1] = lines[-1] + " " + line.lstrip()
            else:
                lines.append(line)
            prev = line
        if any(l.strip() for l in lines):
            out.append(lines)
    return out


def _html_line(line):
    """One line, escaped. Code keeps its indent, which HTML would otherwise fold away."""
    if line.startswith(("    ", "\t")):
        body = line.lstrip(" \t")
        pad = line[:len(line) - len(body)].replace("\t", "    ")
        return "<code>" + "&nbsp;" * len(pad) + html.escape(body) + "</code>"
    return html.escape(line)


def _html_para(lines):
    return "<p>" + "<br>".join(_html_line(line) for line in lines) + "</p>"


def _bodies(body):
    """(plain text, HTML): the same paragraphs, each paragraph's lines unwrapped."""
    paras = _paragraphs(body)
    text = "\n\n".join("\n".join(p) for p in paras)
    return text, "<html><body>" + "".join(_html_para(p) for p in paras) + "</body></html>"


def _message(row):
    from . import files
    msg = EmailMessage()
    if FROM:
        msg["From"] = FROM
    msg["To"] = ", ".join(row["to"])
    if row.get("cc"):
        msg["Cc"] = ", ".join(row["cc"])
    msg["Subject"] = row.get("subject") or ""
    # Plain text and HTML together, both with every paragraph on one line: a text-only body
    # wrapped by an agent arrived as a narrow column on his phone.
    text, markup = _bodies(row["body"])
    msg.set_content(text)
    msg.add_alternative(markup, subtype="html")
    names = row.get("attach") or []
    if names:
        rec = _personal_agent(row["agent"])
        remaining = MAX_ATTACH
        for name in names:
            # Read the same file this check opens, and bound its current size.
            try:
                with files.open_download(rec, name) as source:
                    content = source.read(remaining + 1)
            except OSError:
                raise ValueError(f"{name} is missing or a link outside your outbox") from None
            remaining -= len(content)
            if remaining < 0:
                raise ValueError("the attachments are over 20 MB together")
            kind = (mimetypes.guess_type(name)[0] or "application/octet-stream").split("/", 1)
            msg.add_attachment(content, maintype=kind[0], subtype=kind[1], filename=name)
    return msg


def token_file():
    """The Gmail OAuth token file: PLATFORM_GMAIL_TOKEN, or var/mail/gmail-token.json."""
    return config.mail_token_file()


def _token():
    if _access["token"] and time.time() < _access["until"] - 60:
        return _access["token"]
    held = json.loads(token_file().read_text())
    form = urllib.parse.urlencode({"client_id": held["client_id"],
                                   "client_secret": held["client_secret"],
                                   "refresh_token": held["refresh_token"],
                                   "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen(urllib.request.Request(held.get("token_uri") or
                                "https://oauth2.googleapis.com/token", data=form),
                                timeout=20) as r:
        got = json.loads(r.read())
    _access.update(token=got["access_token"], until=time.time() + int(got.get("expires_in", 3000)))
    return _access["token"]


def _send(row):
    raw = base64.urlsafe_b64encode(_message(row).as_bytes()).decode()
    req = urllib.request.Request(SEND_URL, data=json.dumps({"raw": raw}).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {_token()}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def reset():
    for t in _timers.values():
        t.cancel()
    _timers.clear()
    _listeners.clear()
    _access.update(token=None, until=0)
