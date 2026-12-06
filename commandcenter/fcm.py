"""Firebase push for calls: the ring reaches the phone even while it sleeps.

The phone's live stream to this laptop is the usual way a ring arrives, and Android cuts that
stream while the phone sleeps, so a ring took about fifteen seconds. Firebase Cloud Messaging is
the one channel Android keeps open for a sleeping phone. A high priority data message wakes the
app at once, and the app rings natively (DeskCall, DeskTelecom), the way WhatsApp does.

The stream still carries the ring as well. The phone rings once per call id, whichever comes
first.

Two files, both in var/firebase/, both private to this laptop:

    service-account.json   the Firebase project's key, put there by hand. Without it nothing is sent.
    token.json             the phone's FCM address, sent by the app to POST /api/phone/fcm-token.

Auth is FCM HTTP v1: a JWT signed here with the service account's key, swapped at Google for an
access token that lasts an hour. The `cryptography` package signs; nothing else is needed.

Only data messages. A notification message would show Android's own banner, not the call.
"""

import base64
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import clock, config

log = logging.getLogger("cc.fcm")

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
# A ring older than this is no use: the phone's own ring lasts 45 seconds.
TTL = "45s"
TEXT_CHARS = 1000
TOKEN_RE = re.compile(r"^[A-Za-z0-9_:\-.]{20,4096}$")

_lock = threading.Lock()
_access = {"token": None, "until": 0.0}


def _dir():
    return config.VAR / "firebase"


def _key_file():
    return _dir() / "service-account.json"


def _token_file():
    return _dir() / "token.json"


def save_token(token):
    """The phone's FCM address. Kept with mode 600, replaced whole."""
    token = str(token or "").strip()
    if not TOKEN_RE.match(token):
        raise ValueError("that is not an FCM token")
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    with _lock:
        with tempfile.NamedTemporaryFile(mode="w", dir=d, prefix="token-", delete=False) as tmp:
            try:
                json.dump({"token": token, "at": clock.now()}, tmp)
                tmp.flush()
                os.replace(tmp.name, _token_file())
            finally:
                try:
                    os.unlink(tmp.name)
                except FileNotFoundError:
                    pass
    log.info("fcm: the phone sent its token")
    return {"ok": True}


def token():
    try:
        return json.loads(_token_file().read_text()).get("token") or None
    except (OSError, ValueError):
        return None


def _forget_token(dead):
    with _lock:
        if token() == dead:
            try:
                _token_file().unlink()
            except OSError:
                pass
    log.info("fcm: Google says the phone's token is gone; waiting for a new one")


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _http(url, data, headers, timeout=10):
    """One POST. Its own function so a test can stand in for Google."""
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _access_token(key):
    """A Google access token for FCM, cached until a minute before it ends."""
    now = time.time()
    if _access["token"] and now < _access["until"] - 60:
        return _access["token"]
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": key["client_email"], "scope": SCOPE, "aud": key["token_uri"],
                              "iat": int(now), "exp": int(now) + 3600}).encode())
    signer = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    sig = _b64(signer.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()))
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": f"{head}.{claims}.{sig}"}).encode()
    code, raw = _http(key["token_uri"], body, {"Content-Type": "application/x-www-form-urlencoded"})
    if code != 200:
        raise RuntimeError(f"Google refused the service account: {code} {raw[:200]!r}")
    got = json.loads(raw)
    _access.update(token=got["access_token"], until=now + float(got.get("expires_in") or 3600))
    return _access["token"]


def message(ring, to):
    """The data message for one ring. Every value a string, as FCM requires."""
    from . import registry
    agent_id = ring.get("agent") or ""
    rec = registry.get(agent_id)
    data = {
        "kind": "ring",
        "id": str(ring.get("id") or ""),
        "call": str(ring.get("call") or ""),
        "agent": (rec.get("name") if rec else None) or agent_id,
        "agent_id": agent_id,
        "text": str(ring.get("text") or "")[:TEXT_CHARS],
        "count": str(int(ring.get("count") or 1)),
        "at": str(ring.get("at") or clock.now()),
    }
    return {"message": {"token": to, "data": data,
                        "android": {"priority": "high", "ttl": TTL}}}


def send(ring):
    """Push one ring to the phone now. Returns True when Google took it. Never raises."""
    to = token()
    if not to or not isinstance(ring, dict):
        return False
    return _deliver(message(ring, to), to, "ring " + str(ring.get("id")))


def locate(request_id):
    """Ask the phone for one fresh location fix. The message carries no location, only the ask;
    the point comes back by the phone's own upload. Returns True when Google took it."""
    to = token()
    if not to:
        return False
    body = {"message": {"token": to, "data": {"kind": "locate", "request": request_id},
                        "android": {"priority": "high", "ttl": "45s"}}}
    return _deliver(body, to, "locate")


def _deliver(body, to, what):
    try:
        key = json.loads(_key_file().read_text())
    except (OSError, ValueError):
        log.info("fcm: no service account key, so the ring goes by the stream only")
        return False
    try:
        bearer = _access_token(key)
        url = f"https://fcm.googleapis.com/v1/projects/{key['project_id']}/messages:send"
        code, raw = _http(url, json.dumps(body).encode(),
                          {"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"})
    except Exception:
        log.exception("fcm: the %s push failed", what)
        return False
    if code == 200:
        log.info("fcm: pushed the %s", what)
        return True
    text = raw.decode(errors="replace")
    if code == 404 or "UNREGISTERED" in text:
        _forget_token(to)
    elif code == 401:
        _access.update(token=None, until=0.0)
    log.warning("fcm: the %s push was refused: %s %s", what, code, text[:300])
    return False


def ring(ring):
    """Push a ring in the background, so a slow Google never holds the inbox up."""
    if not token():
        return None
    t = threading.Thread(target=send, args=(dict(ring),), name="fcm-ring", daemon=True)
    t.start()
    return t
