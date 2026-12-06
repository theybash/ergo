"""Sandbox refusals, recorded without message bodies or credentials."""

import json
import threading
import time

from . import config

_lock = threading.Lock()


def enabled():
    return bool(getattr(config, "SANDBOX", False))


def blocked(action, **details):
    """Record one refused action and return the same clear result to every caller."""
    row = {"at": time.time(), "action": str(action), "result": "sandbox: not sent"}
    for key in ("agent", "side", "reason"):
        if key in details:
            row[key] = str(details[key])[:200]
    with _lock:
        config.VAR.mkdir(parents=True, exist_ok=True)
        with (config.VAR / "sandbox.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"ok": False, "error": "sandbox: not sent", "sandbox": True}
