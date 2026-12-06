"""Local token ledger. API-equivalent estimates are not subscription payments."""
import datetime
import functools
import json
import re
from pathlib import Path

from . import clock, config, cron, fresh, registry, transcript, usage, vault


def number(value):
    return max(0, value) if isinstance(value, (int, float)) else 0


def stamp(value):
    if isinstance(value, (float, int)):
        return value
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0


def lines(path):
    try:
        with Path(path).open() as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield row
                except (ValueError, UnicodeError):
                    continue
    except (OSError, UnicodeError):
        return


def tokens(raw):
    return {"input": number(raw.get("input_tokens", raw.get("in", 0))),
            "output": number(raw.get("output_tokens", raw.get("out", 0))),
            "cache_read": number(raw.get("cache_read_input_tokens", raw.get("cache_read", 0))),
            "cache_write": number(raw.get("cache_creation_input_tokens", raw.get("cache_write", 0)))}


def estimate(model, counts, raw=None):
    table = config.prices()
    rate = table.get(model or "") or table.get((model or "").split("-2")[0])
    if rate:
        # A missing rate is unknown, not zero. Cached tokens can dominate these runs.
        total = 0
        for key, count in counts.items():
            price = rate.get(key)
            if price is None and key == "cache_write":
                price = rate.get("input")
            if count and price is None:
                return None
            total += count * (price or 0) / 1e6
        return total
    return usage.price(model, raw or {"input_tokens": counts["input"],
        "output_tokens": counts["output"], "cache_read_input_tokens": counts["cache_read"],
        "cache_creation_input_tokens": counts["cache_write"]})


@functools.lru_cache(maxsize=128)
def _parse(path, size, modified):
    """Cache parsed counters, never message bodies. Repeated Claude rows replace one reply."""
    replies, codex_rows, previous, model = {}, [], {}, None
    for row in lines(path):
        kind, payload = row.get("type"), row.get("payload") or {}
        if kind == "turn_context":
            model = payload.get("model") or model
        if kind == "assistant":
            msg = row.get("message") or {}
            raw = msg.get("usage")
            if isinstance(raw, dict) and msg.get("id"):
                replies[msg["id"]] = {"key": "claude:" + msg["id"],
                    "ts": stamp(row.get("timestamp")), "model": msg.get("model"),
                    "tokens": tokens(raw), "raw": raw}
        if kind == "event_msg" and payload.get("type") == "token_count":
            total = (payload.get("info") or {}).get("total_token_usage") or {}
            if not total:
                continue
            delta = {key: max(0, number(total.get(key)) - number(previous.get(key)))
                     for key in ("input_tokens", "output_tokens", "cached_input_tokens")}
            # Duplicate cumulative events contribute nothing. A reset starts a new segment.
            if number(total.get("input_tokens")) < number(previous.get("input_tokens")):
                delta = {key: number(total.get(key)) for key in delta}
            previous = total
            if not any(delta.values()):
                continue
            codex_rows.append({"key": path + ":" + str(len(codex_rows)),
                "ts": stamp(row.get("timestamp")), "model": model,
                "tokens": {"input": max(0, delta["input_tokens"] - delta["cached_input_tokens"]),
                           "output": delta["output_tokens"],
                           "cache_read": delta["cached_input_tokens"], "cache_write": 0}})
    return list(replies.values()) + codex_rows


def parsed(path):
    try:
        info = path.stat()
        return _parse(str(path.resolve()), info.st_size, info.st_mtime_ns)
    except OSError:
        return []


def total(rows):
    out = {"input_tokens": 0, "output_tokens": 0, "estimated_usd": 0,
           "unpriced_records": 0, "records": len(rows)}
    for row in rows:
        counts = row["tokens"]
        out["input_tokens"] += counts["input"] + counts["cache_read"] + counts["cache_write"]
        out["output_tokens"] += counts["output"]
        if row["usd"] is None:
            out["unpriced_records"] += 1
        else:
            out["estimated_usd"] += row["usd"]
    out["estimated_usd"] = round(out["estimated_usd"], 6)
    return out


def job_title(job):
    text = str(job.get("title") or job.get("name") or job.get("task") or "Archived job")
    text = " ".join(text.split())
    if not job.get("title") and not job.get("name"):
        text = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
    return text if len(text) <= 40 else text[:39].rstrip() + "…"


def snapshot(side="personal"):
    if side not in ("personal", "work", "all"):
        raise ValueError("side must be personal, work or all")
    now = clock.now()
    today = clock.local().replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - datetime.timedelta(days=today.weekday())
    start = week.timestamp()
    agents = [a for a in registry.all(include_hidden=True)
              if side == "all" or vault.side_of(a) == side]
    selected = {a["id"] for a in agents}
    jobs = {job["id"]: job for job in cron.all() if job.get("agent") in selected}
    paths, runs, events, seen, excluded = {}, {}, [], set(), set()
    for agent in agents:
        for path in config.project_dir(agent["cwd"]).glob("**/*.jsonl"):
            paths[path.resolve()] = agent["id"]
        if agent.get("session_id") or agent.get("codex_thread"):
            path = transcript.session_file(agent)
            if path:
                paths[path.resolve()] = agent["id"]
    # Archived Codex sessions carry the working folder in their first metadata row.
    by_cwd = {a["cwd"]: a["id"] for a in agents}
    for path in (config.CODEX_HOME / "sessions").glob("*/*/*/rollout-*.jsonl"):
        head = next(lines(path), {})
        owner = by_cwd.get((head.get("payload") or {}).get("cwd"))
        if owner:
            paths[path.resolve()] = owner
    for row in lines(config.JOB_LOG):
        at = stamp(row.get("ts"))
        if not start <= at <= now or not row.get("job") or row.get("agent") not in selected:
            continue
        key = (row["job"], at)
        row = dict(row, ts=at)
        if row.get("file"):
            # Copied logs can contain production paths. Read only this daemon's run copy.
            row["file"] = str(config.VAR / "job-runs" / Path(row["file"]).name)
        runs[key] = row
    # Isolated repair turns have their own ledger because their folder is not an agent's chat.
    for row in lines(config.VAR / "selfheal-usage.jsonl"):
        at = stamp(row.get("ts"))
        if row.get("id") and row.get("agent") in selected and start <= at <= now:
            jid = "selfheal:" + row["id"]
            runs[(jid, at)] = dict(row, job=jid, ts=at, kind="selfheal")
    # A daemon interrupted before _finish may leave a run file without a jobs.jsonl row.
    known_files = {str(Path(r["file"]).resolve()) for r in runs.values() if r.get("file")}
    for path in (config.VAR / "job-runs").glob("*.jsonl"):
        if str(path.resolve()) in known_files:
            continue
        try:
            jid, date, time = path.stem.rsplit("-", 2)
            at = datetime.datetime.strptime(date + time, "%Y%m%d%H%M%S").timestamp()
        except ValueError:
            continue
        if jid in jobs and start <= at <= now:
            runs[(jid, at)] = {"job": jid, "agent": jobs[jid]["agent"], "ts": at,
                               "kind": "fresh", "file": str(path)}
    # Read result totals when the completion log was lost. Partial runs use reply counters.
    for run in runs.values():
        if run.get("file") and run.get("tokens") is None and run.get("cost_usd") is None:
            for row in lines(run["file"]):
                if row.get("type") == "result":
                    fresh._take_result(row, run)
    # Fresh summaries and their transcripts describe the same work. Prefer the summary.
    for run in runs.values():
        path = Path(run["file"]).resolve() if run.get("file") else None
        if path and (run.get("tokens") is not None or run.get("cost_usd") is not None):
            excluded.add(path)
            seen.update(r["key"] for r in parsed(path))
        elif path:
            paths[path] = run["agent"]
        run["events"] = []
        if run.get("tokens") is not None or run.get("cost_usd") is not None:
            counts = tokens(run.get("tokens") or {})
            usd = run.get("cost_usd")
            if usd is None:
                usd = estimate(run.get("model"), counts)
            event = {"agent": run["agent"], "job": run["job"], "ts": run["ts"],
                     "tokens": counts, "usd": usd}
            events.append(event)
            run["events"].append(event)
    candidates = {}
    for path, owner in paths.items():
        if path in excluded:
            continue
        for original in parsed(path):
            row = dict(original)
            if not row["ts"]:
                owner_runs = [r for r in runs.values() if r.get("file") and Path(r["file"]).resolve() == path]
                if len(owner_runs) == 1:
                    row["ts"] = owner_runs[0]["ts"]
            if row["key"] in seen or not start <= row["ts"] <= now:
                continue
            old = candidates.get(row["key"])
            if old is None or sum(row["tokens"].values()) > sum(old[2]["tokens"].values()):
                candidates[row["key"]] = (path, owner, row)
    for path, owner, row in candidates.values():
        event = dict(row, agent=owner, job=None,
                     usd=estimate(row.get("model"), row["tokens"], row.get("raw")))
        # Only one matching run can claim a turn. Overlapping jobs stay unattributed.
        matches = [r for r in runs.values() if r["agent"] == owner
                   and r.get("tokens") is None and r.get("cost_usd") is None
                   and ((r.get("file") and Path(r["file"]).resolve() == path)
                        or (r.get("kind") == "continuity"
                            and r["ts"] <= row["ts"] <= r["ts"] + number(r.get("seconds"))))]
        if len(matches) == 1:
            event["job"] = matches[0]["job"]
            matches[0]["events"].append(event)
        events.append(event)
    def days(rows):
        return [dict(total([e for e in rows if day.timestamp() <= e["ts"] < (day + datetime.timedelta(days=1)).timestamp()]), day=day.strftime("%Y-%m-%d"))
                for day in (week + datetime.timedelta(days=i) for i in range(today.weekday() + 1))]

    agent_names = {a["id"]: a.get("name") or a["id"] for a in agents}
    job_rows = []
    for jid in sorted({r["job"] for r in runs.values()} | set(jobs)):
        group = [r for r in runs.values() if r["job"] == jid]
        current = jobs.get(jid, {})
        amounts = [dict(total(r["events"]), ts=r["ts"], unknown=not r["events"]) for r in group]
        for amount in amounts:
            amount["expensive"] = amount["input_tokens"] > 300000 or amount["estimated_usd"] > 1
        summed = total([e for r in group for e in r["events"]])
        owner = current.get("agent") or (group[0]["agent"] if group else None)
        job_rows.append(dict(summed, id=jid, agent=owner, agent_name=agent_names.get(owner) or owner or "Unknown agent",
            enabled=bool(current.get("enabled", True)) if current else None, task_id=current.get("task_id"),
            title=job_title(current), repeating=bool(current.get("every") or current.get("at") or current.get("watch")),
            runs=len(group), unknown_runs=sum(a["unknown"] for a in amounts),
            cost_per_run=round(summed["estimated_usd"] / len(group), 6) if group and not any(a["unknown"] or a["unpriced_records"] for a in amounts) else None,
            expensive_runs=[a for a in amounts if a["expensive"]], run_details=amounts,
            days=days([e for r in group for e in r["events"]])))
    costly = sorted((j for j in job_rows if j["runs"]), key=lambda j: (-j["estimated_usd"], -j["input_tokens"]))[:10]
    return {"side": side, "today": total([e for e in events if e["ts"] >= today.timestamp()]),
            "week": total(events), "week_start": week.strftime("%Y-%m-%d"),
            "days": days(events),
            "agents": [dict(total([e for e in events if e["agent"] == a["id"]]), id=a["id"], name=a["name"], side=vault.side_of(a), days=days([e for e in events if e["agent"] == a["id"]])) for a in agents],
            "top_jobs": costly, "repeating_jobs": [j for j in job_rows if j["repeating"]],
            "subscription_cash": None, "generated_at": now,
            "note": "API-equivalent USD, not subscription cash. Input includes cached tokens. Unknown prices and unmeasured runs are not zero. Week starts Monday in the daemon's local time. Fresh runs use their summary once; conversation jobs use non-overlapping run times."}
