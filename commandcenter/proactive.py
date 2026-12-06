"""Proactive mode, one switch per agent ("Let's try proactive agent for
one day. Give me the switch").

A proactive agent does the preparation for a follow up at once, instead of offering it and
waiting: the research, the draft, the options, a form filled up to Submit. Its offer card then
shows the finished prep, and his Yes means only "take this outside". Everything that leaves the
laptop still waits for his tap, and the walls do not move.

The mode is words, not code. A UserPromptSubmit hook (~/.claude/hooks/proactive.py) reads this
file on every prompt of an agent that is on, and adds RULES to the prompt. Turning the switch off
removes the words from the next prompt, so off is a full undo. Calm mode wins: while Calm is on,
no agent gets the proactive words.

    var/proactive.json   {"agents": {"<id>": <since>}, "rules": RULES}

    GET  /api/proactive                    -> {agents: [ids], calm, rules}
    POST /api/agents/<id>/proactive {on}   -> {agent, on, since}   from the console only
"""

import json
import threading

from . import calm, clock, config, storage

_lock = threading.Lock()

RULES = (
    "Proactive mode is on for you (the owner turned it on; he can turn it off at any time). For a real "
    "follow up you find in your work, his chats, mail or meetings, do the preparation now, before "
    "you offer it: the research, the draft, the options, the checklist, a form filled in up to its "
    "Submit button. Then offer it with offer_task and put the finished preparation in prep (and a "
    "file from your outbox in prep_file). His Yes approves only the one outside step the card names. "
    "Inside the laptop is yours to do; outside is his. Pressing Submit or Send, sending, paying, "
    "deleting, posting, contacting anyone and pushing or deploying code still need his tap at that "
    "moment. Code goes to a branch and to stage only; never merge, deploy or push without his yes. "
    "Never invent work: prepare only what clearly helps him. At most 5 new cards from you a day. "
    "Never post progress or empty findings. Read your routed WhatsApp chats as messages arrive and "
    "draft replies with whatsapp_draft; never send. The house rules and the wall between work and "
    "personal are unchanged.")


def _file():
    config.VAR.mkdir(parents=True, exist_ok=True)
    return config.VAR / "proactive.json"


def _agents():
    try:
        got = json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}
    agents = got.get("agents") if isinstance(got, dict) else None
    return dict(agents) if isinstance(agents, dict) else {}


def is_on(agent_id):
    """His switch for this agent, whatever Calm says."""
    return agent_id in _agents()


def effective(agent_id):
    """Whether the agent gets the proactive words now: its switch is on and Calm is off."""
    return is_on(agent_id) and not calm.on()


def state():
    return {"agents": sorted(_agents()), "calm": calm.on(), "rules": RULES}


def save(agent_id, on):
    if not isinstance(on, bool):
        raise ValueError("on is true or false")
    from . import registry
    if not registry.get(agent_id):
        raise KeyError(f"there is no agent called {agent_id}")
    with _lock:
        agents = _agents()
        if on:
            agents.setdefault(agent_id, clock.now())
        else:
            agents.pop(agent_id, None)
        # The rules go in the file too, so the hook reads one file and imports nothing.
        storage.write_text(_file(), json.dumps({"agents": agents, "rules": RULES}), mode=0o600)
    return {"agent": agent_id, "on": on, "since": agents.get(agent_id)}
