"""Report the largest agent process group when the laptop runs low on memory."""

import os
from collections import defaultdict

import psutil

from . import broker, fresh, logs, posts, registry

log = logs.get(__name__)
LOW = int(1.5 * 1024**3)
RECOVERED = 2 * 1024**3
_warned = False


def largest_group():
    roots = {info["pid"]: agent for agent, info in broker.snapshot().items() if info.get("pid")}
    roots.update(fresh.process_roots())
    if not roots:
        return None
    processes = {p.pid: p.info for p in psutil.process_iter(["pid", "ppid", "memory_info"])}
    owners = dict(roots)
    groups = defaultdict(int)
    mine = os.getpgrp()
    for pid, info in processes.items():
        mem = info.get("memory_info")
        if not mem:
            continue
        parents = set()
        current = pid
        while current not in owners and current in processes and current not in parents:
            parents.add(current)
            current = processes[current].get("ppid")
        owner = owners.get(current)
        for child in parents:
            owners[child] = owner
        try:
            group = os.getpgid(pid)
        except OSError:
            continue
        owner = owner or roots.get(group)
        if owner and group != mine:
            groups[owner, group] += mem.rss
    if groups:
        (agent, group), rss = max(groups.items(), key=lambda item: item[1])
        return agent, group, rss
    return None


def check():
    global _warned
    available = psutil.virtual_memory().available
    if available >= RECOVERED:
        _warned = False
    if available >= LOW or _warned:
        return
    _warned = True

    lead = largest_group()
    available_gib = available / 1024**3
    if lead is None:
        log.warning("memory guard: %.2f GB available, no running agent group", available_gib)
        owners = [rec for rec in registry.all() if rec.get("role") == "master"]
        if owners:
            posts.post(owners[0]["id"], f"Ergo has {available_gib:.2f} GB available. "
                       "No running agent group was found.", kind="memory")
        return
    agent, group, rss = lead
    rss_gib = rss / 1024**3
    log.warning("memory guard: %.2f GB available, %s group %s uses about %.2f GB RSS",
                available_gib, agent, group, rss_gib)
    rec = registry.get(agent)
    if rec:
        posts.post(rec.get("parent") or agent, f"Ergo has {available_gib:.2f} GB available. "
                   f"{rec['name']} has the largest agent group. Group {group} uses about "
                   f"{rss_gib:.2f} GB of RAM.", kind="memory")
