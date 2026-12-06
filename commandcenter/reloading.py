"""Replace request code without re-running the daemon's state setup."""
import ast
import hashlib
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from . import config

_lock = threading.Lock()
EXCLUDED = {
    "server setup and helpers": "own live streams, listeners and shared state",
    "broker, engines, terminals, cords, cron and other service modules":
        "own running work; require a restart after their code changes",
}


def tool_namespace(source, filename):
    namespace = {"__name__": "platform_tools_generation", "__file__": str(filename)}
    exec(compile(source, str(filename), "exec"), namespace)
    rows = namespace["tools"]()
    for name, (handler, description, schema) in rows.items():
        if not isinstance(name, str) or not callable(handler):
            raise ValueError("invalid tool handler")
        json.dumps({"description": description, "schema": schema})
    return namespace


def route_class(source, filename, namespace):
    """Only the handler and literal regular expressions may be replaced."""
    tree = ast.parse(source, filename=str(filename))
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Handler":
            nodes.append(node)
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            call = node.value
            if (isinstance(call.func, ast.Attribute) and call.func.attr == "compile"
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "re"):
                # Accept constants and re flags only, never arbitrary calls at reload time.
                for child in ast.walk(call):
                    if isinstance(child, ast.Call) and child is not call:
                        raise ValueError("route expressions must be constants")
                nodes.append(node)
    if not any(isinstance(n, ast.ClassDef) for n in nodes):
        raise ValueError("Handler is missing")
    scope = dict(namespace)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(filename), "exec"), scope)
    candidate = scope["Handler"]
    candidate.parse_request = parse_request
    return candidate


def parse_request(self):
    # The request line has arrived, even on a previously idle connection.
    # A request already running keeps its old code until it finishes.
    self.__class__ = self.server.RequestHandlerClass
    ready = BaseHTTPRequestHandler.parse_request(self)
    self._diagnosis_started = time.monotonic()
    if ready and getattr(self.server, "draining", False):
        self.send_error(503, "Ergo is stopping")
        return False
    return ready


def reload_code(httpd):
    from . import server
    with _lock:
        try:
            source_path = Path(server.__file__)
            tools_path = source_path.with_name("tools.py")
            source = tools_path.read_text()
            tool_namespace(source, tools_path)
            candidate = route_class(source_path.read_text(), source_path, vars(server))
            generation = uuid.uuid4().hex
            directory = config.VAR / "reload"
            directory.mkdir(parents=True, exist_ok=True)
            artifact = directory / (generation + ".py")
            artifact.write_text(source)
            marker = {"generation": generation, "path": str(artifact),
                      "sha256": hashlib.sha256(source.encode()).hexdigest()}
            temporary = directory / "pending.json"
            temporary.write_text(json.dumps(marker))
            temporary.replace(directory / "current.json")
            httpd.RequestHandlerClass = candidate
        except Exception as exc:
            return {"ok": False, "error": str(exc), "excluded": EXCLUDED}
    return {"ok": True, "generation": generation,
            "reloaded": ["tools.py schemas and handlers", "server.Handler and route expressions"],
            "excluded": EXCLUDED}
