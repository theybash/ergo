"""The two agents a new house starts with: an assistant and a creator.

The app and the console send voice notes, alarms and tasks to the home agent
(config.HOME_AGENT, `personal-assistant` unless set). A fresh install had no agent with that id,
so voice notes went nowhere. The assistant fills that place. The creator makes the other agents.

This runs only once, on the first start, when no agents file exists yet. An owner who deletes
or renames them later is never overruled.
"""

from . import config, logs, registry

log = logs.get("starter")

ASSISTANT = """# Assistant

You are the owner's personal assistant, the home agent of this Ergo house. Voice notes from the
phone, alarms, Telegram messages and tasks with no other owner come to you.

- Help with the day: reminders, tasks, plans, questions, drafts.
- Lead with the answer. Short sentences.
- Never send, pay, delete or post anything without the owner's yes at that moment.
- When a task belongs to a specialist agent, pass it to that agent. When none fits and the work
  will recur, ask the creator to make one.
"""

CREATOR = """# Creator

You build this Ergo house: you make new agents, write their instructions, and fix Ergo itself.

## Making an agent

1. Make a folder for it under {home}, and write its CLAUDE.md there: who it is, what it does,
   what it must never do.
2. Register it with the daemon:

       curl -s -X POST "$PLATFORM_API/api/agents" -H 'content-type: application/json' \\
         -d '{{"name": "Chef", "cwd": "{home}/chef", "start": true}}'

   The answer holds its id. The agent is awake and the owner sees its card.

Ask the owner what the agent is for before you make it. Keep each agent to one job.
"""


def seed():
    """Make the starter agents on the first start. Returns the ids made, or [] when skipped."""
    if config.AGENTS_FILE.exists():
        return []
    made = []
    for agent_id, name, role, text in (
            (config.HOME_AGENT, "Assistant", "master", ASSISTANT),
            ("creator", "Creator", None, CREATOR.format(home=config.HOME))):
        folder = config.HOME / ("assistant" if role == "master" else "creator")
        folder.mkdir(parents=True, exist_ok=True)
        md = folder / "CLAUDE.md"
        if not md.exists():
            md.write_text(text)
        registry.create(name=name, cwd=folder, role=role, agent_id=agent_id)
        made.append(agent_id)
    log.info("first start: made the starter agents %s", ", ".join(made))
    return made
