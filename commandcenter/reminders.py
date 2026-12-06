"""Ordinary phone reminders. The task owns the limit, even after dismissal."""
import re
from . import clock, inbox, owners, registry, tasks


def mode(task):
    chosen = task.get('reminder_mode')
    if chosen in ('ring', 'note', 'off'):
        return chosen
    if task.get('alarms_off'):
        return 'note'
    return guess(task.get('brief'))


# A brief that says "no alarm" or uses notify_owner is quiet, even though it names alarms (8
# November 2026: a quiet brief, "No alarm, no call ... notify_owner", showed as Alarm).
QUIET = re.compile(r'notify_owner|quiet task|\bno alarms?\b|\bnever (?:an? )?alarm|\bnot an? alarm', re.I)
RINGS = re.compile(r'\b(?:set_)?alarms?\b', re.I)


def blocked(task):
    """Alarms refused for this task: only when the owner chose Notify or Silent, or turned them off.
    A brief's wording never blocks an agent's alarm."""
    return task.get('reminder_mode') in ('note', 'off') or bool(task.get('alarms_off'))


def shown(task, alarms=None):
    """What the task's mark shows him ("the one that has an upcoming
    alarm is an alarm"). His pick wins; otherwise an upcoming booked alarm makes it Alarm, and
    anything else is Notify."""
    chosen = task.get('reminder_mode')
    if chosen in ('ring', 'note', 'off'):
        return chosen
    if task.get('alarms_off'):
        return 'note'
    if alarms is None:
        from . import phone
        with phone._lock:
            alarms = [dict(a) for a in phone._alarms().values() if not a.get('booked')]
    now = clock.now()
    for a in alarms:
        if (a.get('task') == task.get('id') and a.get('due', 0) > now and not a.get('cancelled')
                and not a.get('stopped')):
            return 'ring'
    return 'note'


def guess(brief):
    brief = brief or ''
    if QUIET.search(brief):
        return 'note'
    return 'ring' if RINGS.search(brief) else 'note'


def set_mode(task_id, chosen):
    if chosen not in ('ring', 'note', 'off'):
        raise ValueError('Reminder mode must be ring, note or off.')
    from . import broker, phone
    with tasks._lock:
        st = tasks._held()
        task = tasks._task(st, task_id)
        if task.get('agent') != tasks.OWNER_ID or task.get('state') not in ('mine', 'owed'):
            raise ValueError('That task is not open.')
        if task.get('reminder_mode') == chosen:
            return tasks._view(task)
        tasks._write(st, {'event': 'reminder_mode', 'id': task_id, 'mode': chosen, 'actor': tasks.OWNER_ID})
        if chosen != 'ring':
            phone.cancel_for_task(task_id)
        if chosen != 'note':
            close_task(task_id)
        label = {'ring': 'Alarm', 'note': 'Notify', 'off': 'Silent'}[chosen]
        broker.send(owners.owner(task), f"the owner set {task['title']} to {label}. "
                    "His choice takes priority over your nag brief.", wake=False)
        return tasks._view(task)


def summaries():
    """One batch for the console, using booked reminders rather than guessed due times."""
    from . import phone
    now = clock.now()
    rows = tasks.listing()['tasks']
    with phone._lock:
        alarms = [dict(a) for a in phone._alarms().values() if not a.get('booked')]
    with inbox._lock:
        notes = [dict(i) for i in inbox._held()['items'].values() if i.get('kind') == 'note']
    result = {}
    for task in rows:
        if task['agent'] != tasks.OWNER_ID or task['state'] not in ('mine', 'owed'):
            continue
        task_id = task['id']
        ringing = [a for a in alarms if a.get('task') == task_id and not a.get('cancelled')]
        sent = [n for n in notes if n.get('task') == task_id]
        chosen = shown(task, alarms)
        upcoming = ([a['due'] for a in ringing if a.get('due', 0) > now and not a.get('stopped')]
                    if chosen == 'ring' else
                    [n.get('when') or n['added'] for n in sent if n['status'] == 'waiting' and not n.get('posted')]
                    if chosen == 'note' else [])
        result[task_id] = {'mode': chosen, 'next': min(upcoming) if upcoming else None,
                           'rang': sum(1 for a in alarms if a.get('task') == task_id and a.get('due', now + 1) <= now
                                       and (not a.get('cancelled') or a['cancelled'] > a.get('due', now))),
                           'sent': sum(1 for n in sent if n.get('posted') or n.get('decision') == 'dismissed'),
                           'limit': policy(task)[0]}
    return result


def daily(task):
    return not task.get('reminder_mode') and uses_notifications(task) and bool(re.search(r'\b(per day|a day|each day|daily)\b', task.get('brief') or '', re.I))


def policy(task):
    if task.get('reminder_mode') == 'note':
        return 2, task.get('notification_count', 0)
    brief = (task.get('brief') or '').lower()
    words = {'once': '1 time', 'twice': '2 times', 'one': '1', 'two': '2', 'three': '3',
             'four': '4', 'five': '5', 'six': '6', 'seven': '7', 'eight': '8', 'nine': '9', 'ten': '10'}
    for word, number in words.items():
        brief = re.sub(r'\b' + word + r'\b', number, brief)
    # Only an explicit notification count changes the default. Minutes are not counts.
    match = re.search(r'\b(\d+)\s+notifications?\b|\bnotify(?:_owner)?\s+(\d+)\s+times?\b', brief)
    if match:
        limit = int(match.group(1) or match.group(2))
    elif uses_notifications(task) and (re.search(r'\b(no limit|unlimited)\b', brief) or re.search(r'\bnotify\b.*\buntil (?:done|he says stop|i say stop)\b', brief)):
        limit = None
    else:
        limit = 2
    used = task.get('notification_count', 0)
    if daily(task):
        used = task.get('notification_day_count', 0) if task.get('notification_day') == clock.local().strftime('%Y-%m-%d') else 0
    return limit, used


def uses_notifications(task):
    return mode(task) == 'note'


def send(agent, text, task_id=None):
    rec = registry.get(agent) if isinstance(agent, str) else None
    if not rec or rec.get('parent'):
        raise ValueError('Only a registered owner agent can notify the owner.')
    text = ' '.join(str(text or '').split())[:inbox.TEXT_CHARS]
    if not text:
        raise ValueError('A notification needs text.')
    # Use the same lock as tick/drop: a closed task cannot acquire a new notification.
    with tasks._lock:
        task = tasks.get(task_id) if task_id else None
        if task_id:
            if not task or task.get('agent') != tasks.OWNER_ID or task.get('state') not in ('mine', 'owed'):
                raise ValueError('That task is not open.')
            if owners.owner(task) != agent:
                raise ValueError('Only the task owner can send its notification.')
            if task.get('waits_for'):
                raise ValueError('This task is waiting for an Owed item.')
            if mode(task) == 'off':
                raise ValueError('the owner set this task to Silent. No notifications.')
            limit, used = policy(task)
            if limit is not None and used >= limit:
                return {'ok': False, 'capped': True, 'said': 'Notification limit reached. Leave the task on the list; do not ring an alarm instead.'}
            # Reserve before sending. A failed write may spend a slot, but can never over-send.
            tasks._write(tasks._held(), {'event': 'notification_reserved', 'id': task_id,
                                       'day': clock.local().strftime('%Y-%m-%d')})
        item = inbox.add(agent, text, kind='note', task=task_id, judge=False)
    return {'ok': True, 'id': item['id'], 'task': task_id, 'said': 'Normal notification queued.'}


def acknowledge(item_id, action):
    if action not in ('posted', 'dismissed'):
        raise ValueError('Notification action must be posted or dismissed.')
    with inbox._lock:
        st = inbox._held()
        item = st['items'].get(item_id)
        if not item or item.get('kind') != 'note':
            # A late phone acknowledgement after archive is harmless.
            return {'ok': True}
        if action == 'posted':
            if not item.get('posted'):
                inbox._write(st, {'event': 'note_posted', 'id': item_id})
        elif item['status'] != 'closed':
            inbox.act(item_id, 'dismissed', by='owner')
    return {'ok': True}


def close_task(task_id):
    with inbox._lock:
        st = inbox._held()
        for item in list(st['items'].values()):
            if item.get('kind') == 'note' and item.get('task') == task_id and item['status'] != 'closed':
                inbox.act(item['id'], 'handled', by='task')


def listing():
    with inbox._lock:
        notes = [inbox._view(i) for i in inbox._held()['items'].values() if i.get('kind') == 'note']
    rows = []
    for item in notes:
        if item['status'] == 'closed' and clock.now() - item['changed'] > 3 * 86400:
            continue
        rec = registry.get(item['agent']) or {}
        task = tasks.get(item.get('task')) if item.get('task') else None
        state = 'dismissed' if item.get('decision') == 'dismissed' else 'cleared' if item['status'] == 'closed' else 'posted' if item.get('posted') else 'queued'
        rows.append({'id': item['id'], 'kind': 'note', 'label': item['text'], 'by': item['agent'],
                     'agent_name': rec.get('name') or item['agent'], 'task': item.get('task'),
                     'title': (task or {}).get('title', ''), 'due': item['added'], 'state': state})
    return rows


def task_alarm(task_id, action, due=None, alarm_id=None):
    """Console bookings use the same queue and cancellation as agent alarms."""
    import datetime
    import math
    from . import phone
    with tasks._lock:
        task = tasks.get(task_id)
        if not task or task.get('agent') != tasks.OWNER_ID or task.get('state') not in ('mine', 'owed'):
            raise ValueError('That task is not open.')
        entry = None
        if action in ('alarm_move', 'alarm_remove'):
            with phone._lock:
                entry = dict(phone._alarms().get(alarm_id) or {})
            if not entry or entry.get('task') != task_id:
                raise ValueError('That alarm does not belong to this task.')
            if entry.get('booked') and (action != 'alarm_remove' or not entry.get('replacement')):
                raise ValueError('That alarm changed. Refresh and try again.')
        if action == 'alarm_remove':
            return phone.cancel(alarm_id)
        if blocked(task):
            raise ValueError('Choose Alarm before booking a time.')
        try:
            due = float(due)
            if not math.isfinite(due):
                raise ValueError()
            due = datetime.datetime.fromtimestamp(due).replace(second=0, microsecond=0).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            raise ValueError('Choose a valid date and time.') from None
        if due <= clock.now():
            raise ValueError('Choose a time in the future.')
        if entry:
            if entry.get('cancelled') or entry.get('stopped') or entry.get('due', 0) <= clock.now():
                raise ValueError('That alarm is no longer upcoming.')
            phone.cancel(alarm_id)
        else:
            entry = {'task': task_id, 'title': task['title'], 'label': task['title'][:60],
                     'by': owners.owner(task)}
        key = phone._rebook(entry, due)
        phone._changed()
        return {'ok': True, 'id': key, 'task': task_id}
