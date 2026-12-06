"""Whether an agent is actually working, asked of Claude Code rather than guessed.

The platform's own answer was "did anything appear on its terminal in the last second", which is a
guess and wrong in both directions. An agent thinking quietly for thirty seconds reads as idle. An
agent whose interface is animating a spinner reads as busy when it is waiting for you.

`claude agents --json` reports every live session with its own `status`, which is the authoritative
answer because it comes from the process doing the work. Sessions are matched by session id, which is
what an agent *is* here, so the two views of the same fleet cannot disagree about who is who.

It costs about a quarter of a second, so it is taken once on a timer and handed to everybody, the
same arrangement health uses. Asking per request would mean a tenth of a second of subprocess for
every card on every refresh.

When the CLI cannot be reached, or an agent is not in its list, the old guess is used and says so.
Falling back is right rather than lazy: a console that says nothing about what an agent is doing is
worse than one that says something imperfect.
"""

import json
import os
import signal
import subprocess
import threading
import time

from . import config, logs
from .terminal import clean_env

log = logs.get(__name__)

TIMEOUT = 4.0
MIN_AGE = 1.5
FAIL_PAUSE = 30.0
STALE_LIMIT = 5.0

_lock = threading.Lock()
_cached = None
_cached_at = 0.0
_warned = False
_retry_at = 0.0
_refreshing = threading.Lock()


def _probe():
    """Ask the CLI. Replaced in tests, which is why it is its own function."""
    argv = [config.CLAUDE_BIN, "agents", "--json"]
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=clean_env(), start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise
    if proc.returncode != 0:
        raise RuntimeError((stderr or "").strip()[:200] or f"exit {proc.returncode}")
    return json.loads(stdout or "[]")


def sessions(max_age=MIN_AGE):
    """Every live session Claude Code knows about, by session id. Empty if it cannot be asked."""
    global _cached, _cached_at, _warned, _retry_at
    with _lock:
        now = time.monotonic()
        if _cached is not None and (now < _retry_at or now - _cached_at < max_age):
            return _cached
        try:
            rows = _probe()
            _cached = {row.get("sessionId"): row for row in rows if row.get("sessionId")}
            _warned = False
            _retry_at = 0.0
        except Exception as exc:
            # Said once, not on every refresh. A missing CLI is a permanent condition and would
            # otherwise fill the log at one line per two seconds.
            if not _warned:
                _warned = True
                if isinstance(exc, FileNotFoundError) and config.CLAUDE_BIN == "claude":
                    log.info("Claude CLI is unavailable. Using status from Ergo-managed sessions")
                else:
                    log.warning("cannot read live status from `%s`: %s. Using Ergo-managed status",
                                f"{config.CLAUDE_BIN} agents --json", exc)
            _cached = {}
            _retry_at = time.monotonic() + FAIL_PAUSE
        _cached_at = time.monotonic()
        return _cached


def status_of(rec):
    """What Claude Code says about this agent, or None if it does not know it."""
    row = sessions().get(rec.get("session_id"))
    return row.get("status") if row else None


def working(rec, term):
    """True when the agent is doing something now.

    The terminal is still the fallback, and it is the answer for an agent this platform started but
    the CLI has not listed yet, which happens for the first second or two of a wake.
    """
    said = status_of(rec)
    if said is not None:
        return said == "busy"
    return bool(term and term.working())


def console_working(rec, engine):
    """Use the cached result in the console and refresh without blocking a response."""
    now = time.monotonic()
    if now >= _retry_at and now - _cached_at >= MIN_AGE and _refreshing.acquire(blocking=False):
        try:
            threading.Thread(target=_refresh, name="agent-status", daemon=True).start()
        except Exception:
            _refreshing.release()
            raise
    cached = _cached
    if cached and now - _cached_at <= STALE_LIMIT:
        row = cached.get(rec.get("session_id"))
        if row is not None and row.get("status") is not None:
            return row["status"] == "busy"
    return bool(engine and engine.working())


def _refresh():
    try:
        sessions()
    finally:
        _refreshing.release()


def reset():
    """Forget the cached answer. For tests."""
    global _cached, _cached_at, _warned, _retry_at
    with _lock:
        _cached, _cached_at, _warned, _retry_at = None, 0.0, False, 0.0
