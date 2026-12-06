"""Each MCP process follows approved tool generations through a local file."""
import hashlib
import json
import os
from pathlib import Path
import sys
import threading


def run(initial):
    active = [initial]
    output = threading.RLock()
    stop = threading.Event()
    marker = Path(os.environ.get("PLATFORM_RELOAD_FILE", "/nonexistent/platform-reload"))

    def prepare(namespace):
        original = namespace["reply"]
        def reply(*args, **kwargs):
            with output:
                return original(*args, **kwargs)
        namespace["reply"] = reply
        return namespace

    def candidate(raw):
        record = json.loads(raw)
        source = Path(record["path"]).read_text()
        if hashlib.sha256(source.encode()).hexdigest() != record["sha256"]:
            raise ValueError("tool generation hash differs")
        namespace = {"__name__": "platform_tools_generation", "__file__": initial["__file__"]}
        exec(compile(source, record["path"], "exec"), namespace)
        namespace["tools"]()
        return prepare(namespace)

    prepare(initial)
    try:
        seen = marker.read_text()
    except FileNotFoundError:
        seen = ""
    if seen:
        active[0] = candidate(seen)

    def watch():
        nonlocal seen
        while not stop.wait(0.5):
            raw = seen
            try:
                raw = marker.read_text()
                if raw == seen:
                    continue
                namespace = candidate(raw)
                with output:
                    active[0] = namespace
                    sys.stdout.write(json.dumps({"jsonrpc": "2.0",
                        "method": "notifications/tools/list_changed"}) + "\n")
                    sys.stdout.flush()
                seen = raw
            except FileNotFoundError:
                pass
            except Exception as exc:
                print("tool reload refused: " + str(exc), file=sys.stderr, flush=True)
                seen = raw

    watcher = threading.Thread(target=watch, name="tool-reload", daemon=True)
    watcher.start()
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            namespace = active[0]
            try:
                message = json.loads(line)
            except Exception:
                namespace["reply"](None, error={"code": -32700, "message": "not json"})
                continue
            if not isinstance(message, dict):
                namespace["reply"](None, error={"code": -32600, "message": "request must be an object"})
                continue
            try:
                namespace["handle"](message)
            except Exception as exc:
                if message.get("id") is not None:
                    namespace["reply"](message["id"], error={"code": -32603, "message": str(exc)})
    finally:
        stop.set()
        watcher.join(timeout=2)
