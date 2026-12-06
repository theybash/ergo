"""A voice note: the phone records, OpenAI writes it down, an agent reads it.

The wheel's Voice note choice records while he holds it and sends the file here on release. The
daemon, which holds the key, sends the audio to OpenAI's transcription endpoint and hands the
text to the agent as a message, the same way a typed chat message would arrive.

The key is the daemon's OpenAI key (OPENAI_API_KEY). OpenAI keeps nothing for the audio endpoint
beyond its own retention; the file itself is never written to disk here.

    POST /api/voice/note       {agent, mime, audio: base64, send?}  ->  {ok, text, said?}
    POST /api/voice/note       {agent, parts: [base64], caption?, note_id} -> {ok, said, note_id}
    POST /api/voice/note/send  {agent, text}                        ->  {ok, said}

`send: false` writes the note down and sends nothing, so the phone can show the words with Send,
Edit and Cancel. The words he approves, edited or not, then go through /note/send. An older app
that sends no `send` field still gets the one step it was built for.
"""

import base64
import binascii
import hashlib
import json
import os
import re
import logging
import threading
import urllib.error
import urllib.request
import uuid

from . import broker, config, registry, storage

log = logging.getLogger("cc.voicenote")

TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
# Each part is an independently playable file. The phone cuts long notes at AAC frame boundaries.
MAX_BYTES = 25 * 1024 * 1024
MIN_BYTES = 1000
MAX_NOTE_BYTES = 40 * 1024 * 1024
_NOTE_LOCKS = [threading.Lock() for _ in range(32)]

# Owners can supply the vocabulary used by their household.
HINT = os.environ.get("PLATFORM_VOICE_HINT", "Speech in English or Hindi. Product name: Ergo.")
ENGLISH = os.environ.get("PLATFORM_DICTATION_HINT", "Write speech in English. Product name: Ergo.")

# Letters of the two languages he speaks. A transcript with none of them is the model inventing
# words from silence, not a note.
SPOKEN = re.compile(r"[A-Za-z\u0900-\u097F]")

EXTENSIONS = {"audio/mp4": "m4a", "audio/m4a": "m4a", "audio/aac": "m4a", "audio/webm": "webm",
              "audio/ogg": "ogg", "audio/mpeg": "mp3", "audio/wav": "wav", "audio/x-wav": "wav",
              "audio/3gpp": "3gp"}


def _logged(got):
    """One line in the OpenAI usage log: the seconds the answer reports, or its tokens."""
    from . import openai_log
    seconds = openai_log.seconds_of(got)
    tin, tout = openai_log.tokens_of(got)
    openai_log.record("voice note", config.VOICE_TRANSCRIBE_MODEL, seconds=seconds,
                      tokens_in=None if seconds is not None else tin, tokens_out=tout)


def post_audio(data, filename, mime, key, english=False):
    """One multipart request to the transcription endpoint. Its own function so a test can stand
    in for OpenAI."""
    boundary = uuid.uuid4().hex
    parts = []

    def field(name, value):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                     f"{value}\r\n".encode())

    field("model", config.VOICE_TRANSCRIBE_MODEL)
    field("response_format", "json")
    # A hint, not a lock: he speaks English, Hindi, or the two mixed. Without it, silence came back
    # as invented Chinese and Bengali words.
    field("prompt", ENGLISH if english else HINT)
    if english:
        field("language", "en")
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                 f"filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode())
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(TRANSCRIBE_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    })
    with urllib.request.urlopen(req, timeout=config.VOICE_TRANSCRIBE_TIMEOUT) as resp:
        return json.loads(resp.read())


def transcribe(body):
    """The words in one recording, sent nowhere. For what he says while a call is still
    connecting, so it reaches the front desk once the call is up. Returns {"text"}; empty when nothing
    was heard, which is not an error here: most of the time he says nothing in that gap."""
    body = body if isinstance(body, dict) else {}
    if not config.OPENAI_KEY:
        raise PermissionError("No OpenAI key is set, so this is off.")
    raw = body.get("audio") or ""
    if isinstance(raw, str) and raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise ValueError("The recording did not arrive whole.")
    if len(data) < MIN_BYTES or len(data) > MAX_BYTES:
        return {"text": ""}
    mime = (body.get("mime") or "audio/webm").split(";")[0].strip().lower()
    try:
        got = post_audio(data, f"heard.{EXTENSIONS.get(mime, 'webm')}", mime, config.OPENAI_KEY,
                         english=bool(body.get("english")))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        log.warning("voice gap: transcription failed, %s", type(exc).__name__)
        raise RuntimeError("OpenAI could not write it down.")
    _logged(got)
    text = " ".join(str((got or {}).get("text") or "").split())
    if not SPOKEN.search(text):
        text = ""
    log.info("voice gap: %d bytes, %d words heard while connecting", len(data), len(text.split()))
    return {"text": text}


def _parts(body):
    parts = body.get("parts")
    if parts is None:
        parts = [body.get("audio") or ""]
    if not isinstance(parts, list) or not 1 <= len(parts) <= 12:
        raise ValueError("The recording needs between one and twelve audio files.")
    files = []
    size = 0
    for raw in parts:
        if isinstance(raw, str) and raw.startswith("data:"):
            raw = raw.split(",", 1)[-1]
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise ValueError("The recording did not arrive whole.")
        size += len(data)
        if not data or len(data) > MAX_BYTES or size > MAX_NOTE_BYTES:
            raise ValueError("The recording exceeds the audio file limit or has an empty part.")
        files.append(data)
    if size < MIN_BYTES:
        raise ValueError("That note was too short to hear.")
    return files


def _note_transcript(files, mime):
    """Join the parts in order. A future speaker-label implementation belongs here."""
    words = []
    for data in files:
        try:
            got = post_audio(data, f"note.{EXTENSIONS.get(mime, 'm4a')}", mime, config.OPENAI_KEY)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OpenAI refused the note ({exc.code}).") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise RuntimeError("OpenAI could not be reached. Try again.") from exc
        _logged(got)
        text = " ".join(str((got or {}).get("text") or "").split())
        if SPOKEN.search(text):
            words.append(text)
    if not words:
        raise ValueError("Nothing heard in that note.")
    return " ".join(words)


def note(body):
    """Transcribe a wheel or widget recording and deliver the complete note once."""
    body = body if isinstance(body, dict) else {}
    rec = registry.get((body.get("agent") or config.HOME_AGENT).strip())
    if not rec:
        raise ValueError("There is no agent by that name.")
    caption = body.get("caption", "")
    if not isinstance(caption, str) or len(caption) > 2000:
        raise ValueError("Keep the caption under 2001 characters.")
    caption = caption.strip()
    mime = (body.get("mime") or "audio/mp4").split(";")[0].strip().lower()
    note_id = body.get("note_id")
    if note_id is not None and (not isinstance(note_id, str) or
                                not re.fullmatch(r"[0-9a-f]{32}", note_id)):
        raise ValueError("Invalid recording ID.")
    if not config.OPENAI_KEY:
        raise PermissionError("No OpenAI key is set, so voice notes are off.")
    files = _parts(body)

    def deliver():
        text = _note_transcript(files, mime)
        result = {"ok": True, "text": text, "agent": rec["id"]}
        if body.get("send") is not False:
            message = f"Caption: {caption}\n\n{text}" if caption else text
            result["said"] = _deliver(rec, message)["said"]
        return result

    if note_id is None or body.get("send") is False:
        return deliver()
    # A phone can lose the reply after the agent received the note. Store only a receipt.
    folder = config.VOICE_DIR / "note-receipts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / note_id
    digest = hashlib.sha256(json.dumps([rec["id"], caption, mime]).encode())
    for data in files:
        digest.update(hashlib.sha256(data).digest())
    fingerprint = digest.hexdigest()
    with _NOTE_LOCKS[int(note_id[:2], 16) % len(_NOTE_LOCKS)]:
        if path.exists():
            saved = json.loads(path.read_text())
            if saved["digest"] != fingerprint:
                raise ValueError("That recording ID belongs to a different note.")
            return saved["receipt"]
        result = deliver()
        receipt = {key: result[key] for key in ("ok", "said", "agent")}
        receipt["note_id"] = note_id
        storage.write_text(path, json.dumps({"digest": fingerprint, "receipt": receipt}))
        return receipt


# The most text one approved note may carry. A two minute note is a few hundred words.
MAX_TEXT = 4000


def _deliver(rec, text):
    from . import spoken
    outcome = broker.send(rec["id"], spoken.message(text), wake=True)
    if outcome not in ("sent", "held"):
        raise RuntimeError(f"{rec['id']} could not be reached.")
    said = f"Sent to {rec['id']}." if outcome == "sent" else f"Held for {rec['id']}."
    return {"outcome": outcome, "said": said}


def send_text(body):
    """POST /api/voice/note/send: the words he checked, edited or not, sent to the agent."""
    body = body if isinstance(body, dict) else {}
    rec = registry.get((body.get("agent") or config.HOME_AGENT).strip())
    if not rec:
        raise ValueError("There is no agent by that name.")
    text = " ".join(str(body.get("text") or "").split())
    if not text:
        raise ValueError("There is nothing to send.")
    if len(text) > MAX_TEXT:
        raise ValueError("That note is too long to send.")
    got = _deliver(rec, text)
    # The length only: the words are his and the log is not the place for them.
    log.info("voice note: %d words checked and sent to %s, %s", len(text.split()), rec["id"],
             got["outcome"])
    return {"ok": True, "said": got["said"], "agent": rec["id"]}
