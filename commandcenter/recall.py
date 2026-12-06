"""Find source text by meaning with a local EmbeddingGemma model."""

import contextlib
import hashlib
import heapq
import http.client
import itertools
import json
import math
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from array import array
from collections import Counter
from pathlib import Path

from . import config, logs, recall_sources, registry, untrusted

log = logs.get(__name__)
MEMORY_FLOOR_KB = 3 * 1024 * 1024
MEMORY_WAIT = "Recall is waiting for enough free memory."
SOURCE_KINDS = ("whatsapp", "task", "feed", "memory")
_KEYWORD_BOOST = 0.2
_KEYWORD = re.compile(r"[^\W_]+")
_STOP_WORDS = frozenset(
    "a an and are at be been but by can could did do does for from had has have how i if "
    "in is it me my of on or our should so than that the their them they this to up was we "
    "were what when where which who why will with would you your".split()
)
_batch = 4
_refresh_lock = threading.Lock()
_model_lock = threading.Lock()
_running = None
_failures = {}


class LocalHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def _available_kb():
    with open("/proc/meminfo") as handle:
        return next(int(row.split()[1]) for row in handle if row.startswith("MemAvailable:"))


def _model():
    override = os.environ.get("PLATFORM_RECALL_MODEL")
    if override:
        path = Path(override).expanduser().resolve()
        if path.is_file():
            return path
    else:
        hub = Path.home() / ".cache/huggingface/hub/models--ggml-org--embeddinggemma-2-GGUF"
        for path in sorted(hub.glob("snapshots/*/embeddinggemma-2-Q8_0.gguf")):
            if path.is_file():
                return path
    raise RuntimeError("Recall needs the local EmbeddingGemma GGUF file")


def _request(path, method, endpoint, body=None, timeout=2):
    with contextlib.closing(LocalHTTP(path, timeout)) as conn:
        conn.request(method, endpoint, body, {"Content-Type": "application/json"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise RuntimeError(f"Recall's local model returned HTTP {resp.status}")
        return json.load(resp)


def _start_model(model):
    # A private local socket keeps the embedding endpoint off both the LAN and TCP loopback.
    with contextlib.ExitStack() as cleanup:
        tmp = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="ergo-recall-"))
        sock = str(Path(tmp) / "embedding.sock")
        bundled = config.VAR / "recall-runtime" / "llama-b11539" / "llama-server"
        default = bundled if bundled.is_file() else Path.home() / ".local/bin/llama"
        binary = os.environ.get("PLATFORM_RECALL_LLAMA", str(default))
        launcher = [binary, "serve"] if Path(binary).name == "llama" else [binary]
        process = subprocess.Popen(
            [*launcher, "--offline", "-m", str(model), "--embedding", "--host", sock,
             "--parallel", "1", "--ctx-size", "2048", "--batch-size", "2048",
             "--ubatch-size", "2048", "--threads", "2", "--sleep-idle-seconds", "90", "--log-disable"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cleanup.callback(process.wait, 10)
        cleanup.callback(process.terminate)
        for _ in range(120):
            if process.poll() is not None:
                raise RuntimeError("Recall could not start llama.cpp with the local EmbeddingGemma model")
            try:
                _request(sock, "GET", "/health")
                return model, process, sock, cleanup.pop_all()
            except (OSError, RuntimeError):
                time.sleep(0.25)
        raise RuntimeError("Recall's local model did not start in time")


def _embed(model, texts):
    global _running
    with _model_lock:
        # The checked model peaked at 748 MiB. An idle server can reload it for the next batch.
        reserve = max(1024 * 1024, model.stat().st_size // 1024 + 768 * 1024)
        if _available_kb() < MEMORY_FLOOR_KB + reserve:
            if _running:
                _, _, _, cleanup = _running
                _running = None
                cleanup.close()
            raise MemoryError(MEMORY_WAIT)
        if _running and (_running[0] != model or _running[1].poll() is not None):
            _running[-1].close()
            _running = None
        if _running is None:
            _running = _start_model(model)
        try:
            response = _request(_running[2], "POST", "/v1/embeddings",
                                json.dumps({"input": texts}), timeout=120)
        except (OSError, RuntimeError):
            _running[-1].close()
            _running = None
            raise
        rows = sorted(response["data"], key=lambda row: row["index"])
        if len(rows) != len(texts):
            raise RuntimeError("Recall's local model returned an incomplete batch")
        return [array("f", row["embedding"]) for row in rows]


def _index(side):
    if side not in recall_sources.SIDES:
        raise PermissionError("Recall requires a known house")
    directory = config.VAR / "recall"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(directory / f"{side}.sqlite3")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS embeddings (id TEXT PRIMARY KEY, vector BLOB)")
    return conn


def _snapshot(side, model, kinds=None):
    stat = model.stat()
    prefix = f"{model.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:v1".encode()
    records = registry.all(include_hidden=True)
    docs = {}
    for text, source in recall_sources.documents(side, records):
        if not text.strip():
            continue
        chunks = (text[i:i + recall_sources.CHUNK] for i in range(0, len(text), recall_sources.CHUNK))
        for chunk in chunks:
            key = hashlib.sha256(prefix + chunk.encode()).hexdigest()
            if key not in docs:
                docs[key] = chunk, []
            if (kinds is None or source["kind"] in kinds) and len(docs[key][1]) < 5:
                docs[key][1].append(source)
    return docs


def _stored(conn):
    return {key for (key,) in conn.execute("SELECT id FROM embeddings")}


def _refresh(side, model, docs):
    try:
        with contextlib.closing(_index(side)) as conn:
            stored = _stored(conn)
            with conn:
                conn.executemany("DELETE FROM embeddings WHERE id = ?",
                                 ((key,) for key in stored - docs.keys()))
            todo = (key for key in docs if key not in stored)
            while keys := list(itertools.islice(todo, _batch)):
                texts = [f"title: none | text: {docs[key][0]}" for key in keys]
                vectors = _embed(model, texts)
                with conn:
                    conn.executemany("INSERT INTO embeddings VALUES (?, ?)",
                                     ((key, vec.tobytes()) for key, vec in zip(keys, vectors)))
        _failures.pop(side, None)
    except MemoryError:
        _failures[side] = MEMORY_WAIT
    except Exception:
        _failures[side] = "Recall could not finish indexing. See the daemon log."
        log.exception("recall: %s index failed", side)
    finally:
        _refresh_lock.release()


def _refresh_if_needed(side, model, docs, stored):
    if docs.keys() == stored:
        return "ready"
    if _refresh_lock.acquire(blocking=False):
        worker = threading.Thread(target=_refresh, args=(side, model, docs),
                                  name="recall-index", daemon=True)
        try:
            worker.start()
        except Exception:
            _refresh_lock.release()
            raise
    return _failures.get(side) or "indexing"


def _keyword_scores(query, docs, present):
    wanted = set(_KEYWORD.findall(query.casefold())) - _STOP_WORDS
    if not wanted:
        return {}
    matches = {}
    frequencies = Counter()
    for key in present:
        found = wanted.intersection(_KEYWORD.findall(docs[key][0].casefold()))
        if found:
            matches[key] = sorted(found)
            frequencies.update(found)
    count = len(present)
    weights = {
        term: math.log1p((count - freq + 0.5) / (freq + 0.5))
        for term, freq in frequencies.items()
    }
    total = math.fsum(weights.values())
    return {key: sum(weights[term] for term in terms) / total
            for key, terms in matches.items()}

def search(agent_id, query, limit=5, sources=None):
    rec = registry.get(agent_id) if agent_id else None
    side = recall_sources.house_side(rec.get("cwd")) if rec else None
    if not side:
        raise PermissionError("Recall requires an agent in a known house")
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000:
        raise ValueError("Recall needs a query of 1 to 1000 characters")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Recall limit must be an integer from 1 to 20")
    if sources is not None and (not isinstance(sources, list)
                                or any(kind not in SOURCE_KINDS for kind in sources)):
        raise ValueError("Recall sources must be a list of these kinds. " + ", ".join(SOURCE_KINDS) + ".")
    kinds = None if sources is None else set(sources)

    if _available_kb() < MEMORY_FLOOR_KB:
        return {"status": MEMORY_WAIT, "indexed": 0, "available": 0, "hits": [],
                "warning": untrusted.note("stored Recall sources")}

    model = _model()
    docs = _snapshot(side, model, kinds)
    with contextlib.closing(_index(side)) as conn:
        stored = _stored(conn)
    # Refresh the whole side's index. Limit the search to documents with a matching citation.
    status = _refresh_if_needed(side, model, docs, stored)
    if kinds is not None:
        docs = {key: doc for key, doc in docs.items() if doc[1]}
    present = docs.keys() & stored
    hits = []
    if present:
        try:
            target, = _embed(model, [f"task: search result | query: {query.strip()}"])
        except MemoryError:
            return {"status": MEMORY_WAIT, "indexed": len(present), "available": len(docs),
                    "hits": hits, "warning": untrusted.note("stored Recall sources")}

        keywords = _keyword_scores(query, docs, present) if side == "personal" else {}

        def rank(key, raw):
            vector = array("f")
            vector.frombytes(raw)
            similarity = sum(a * b for a, b in zip(target, vector))
            return similarity + _KEYWORD_BOOST * keywords.get(key, 0), key, similarity

        with contextlib.closing(_index(side)) as conn:
            vectors = conn.execute("SELECT id, vector FROM embeddings")
            ranked = heapq.nlargest(limit, (rank(key, raw) for key, raw in vectors if key in present))
        for _, key, similarity in ranked:
            text, citations = docs[key]
            hits.append({"text": text, "score": round(similarity, 3), "sources": citations})
    return {"status": status, "indexed": len(present), "available": len(docs), "hits": hits,
            "warning": untrusted.note("stored Recall sources")}
