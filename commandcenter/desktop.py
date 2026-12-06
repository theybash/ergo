"""The Desktop tab: the owner watches a side's whole virtual screen, and takes it over ("instead of browser, give the tab named desktop and put a reliable open source
desktop takeover protocol").

The same pattern Hermes, OpenHands, Bytebot and E2B use: a VNC server on the virtual screen, and
noVNC in the page. Agents never use it; they keep driving Chrome over the DevTools pipe.

    no port     x11vnc runs in inetd mode, one process per viewer, its RFB stream on its stdin and
                stdout. The daemon bridges that to the console's websocket. Nothing listens on the
                laptop, so no agent can open the screen and read a field: the same rule as the
                browser's private pipe
    his only    the websocket is taken from the console over the tailnet, never from loopback
    two screens one for each house, each with its own Chrome and sign-ins

x11vnc is the Ubuntu package, unpacked in ~/.local/x11vnc (no root on this laptop).
"""

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

from . import browsers, config, logs

log = logs.get(__name__)

HOME_BUILD = Path.home() / ".local" / "x11vnc" / "usr"
PING_INTERVAL = 4
PEER_TIMEOUT = 12


# -- why the agent handed him the screen ----------------------------------------------------
# browser_handoff puts its reason here, so the Desktop tab can say "Nova is waiting for you to
# sign in" (mock B, 16 November 2026). Before this, the reason went only into the call, and the
# tab could not show it. Kept in a file, so a daemon restart does not lose it while the agent
# waits. Cleared when he gives the screen back, and treated as gone after a few hours, so an old
# reason never shows on a new visit.

HANDOFF_HOURS = 3
_handoff_lock = threading.Lock()


def _handoff_file():
    return config.VAR / "handoffs.json"


def _handoffs():
    try:
        return json.loads(_handoff_file().read_text())
    except (OSError, ValueError):
        return {}


def _save_handoffs(got):
    f = _handoff_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(got))
    tmp.replace(f)


def ask(agent_id, reason, now=None):
    """The agent asks him to take the screen. The newest reason wins."""
    reason = " ".join(str(reason or "").split())[:300]
    if not reason:
        raise ValueError("say what he needs to do")
    with _handoff_lock:
        got = _handoffs()
        got[agent_id] = {"reason": reason, "at": now if now is not None else time.time()}
        _save_handoffs(got)
    return got[agent_id]


def asked(agent_id, now=None):
    """The open handoff for this agent, or None: {"reason", "at"}."""
    got = _handoffs().get(agent_id)
    now = now if now is not None else time.time()
    if not got or now - got.get("at", 0) > HANDOFF_HOURS * 3600:
        return None
    return got


def given_back(agent_id):
    """He gave the screen back, or the agent no longer needs him."""
    with _handoff_lock:
        got = _handoffs()
        if got.pop(agent_id, None) is None:
            return False
        _save_handoffs(got)
    return True


def _binary():
    local = HOME_BUILD / "bin" / "x11vnc"
    if local.exists():
        return str(local), {"LD_LIBRARY_PATH": str(HOME_BUILD / "lib" / "x86_64-linux-gnu")}
    found = shutil.which("x11vnc")
    if found:
        return found, {}
    raise RuntimeError("x11vnc is not installed, so the desktop cannot be shown.")


def bridge(sock, side, input_only=False):
    """Serve one viewer: the side's screen over RFB, both ways, until either end closes."""
    display = browsers._ensure_display(browsers.display_of(side))
    threading.Thread(target=browsers.keep_open, args=(side,), name="desktop-chrome", daemon=True).start()
    binary, extra = _binary()
    env = dict(os.environ, DISPLAY=display, **extra)
    # inetd mode talks over a socket on its stdin, both ways: it writes the screen to fd 0 too.
    # Use a socket pair so the bridge can read and write on the same descriptor.
    argv = [binary, "-inetd", "-display", display, "-nopw", "-norc", "-q", "-once",
            "-noxdamage", "-cursor", "arrow", "-ncache", "0"]
    if input_only:
        argv.append("-nofb")
    sock.conn.settimeout(PEER_TIMEOUT)
    mine, theirs = socket.socketpair()
    with mine, theirs:
        mine.settimeout(PING_INTERVAL)

        def out():
            # Even an input-only connection on a still screen needs to detect a dead phone.
            next_ping = time.monotonic() + PING_INTERVAL
            try:
                while not sock.closed:
                    wait = next_ping - time.monotonic()
                    if wait <= 0:
                        if not sock.ping():
                            break
                        next_ping = time.monotonic() + PING_INTERVAL
                    try:
                        chunk = mine.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk or not sock.send_bytes(chunk):
                        break
                    browsers.touch(side)
            except OSError:
                pass
            finally:
                sock.close()

        writer = threading.Thread(target=out, name=f"desktop-{side}", daemon=True)
        with subprocess.Popen(argv, stdin=theirs, stdout=theirs,
                              stderr=subprocess.DEVNULL, env=env) as proc:
            theirs.close()
            log.info("desktop: %s screen %s opened", side, display)
            try:
                writer.start()
                while (got := sock.recv()) is not None:
                    _, payload = got
                    mine.sendall(payload.encode() if isinstance(payload, str) else payload)
            except OSError:
                pass
            finally:
                sock.close()
                try:
                    mine.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                proc.kill()
                if writer.ident is not None:
                    writer.join()
                log.info("desktop: %s screen %s closed", side, display)
