"""Bounded phone evidence and measured delay labels. No private prose or addresses."""
import gzip
import io
import json
import math
import os
import re
import threading
from . import clock, config, registry, vault

MAX_WIRE = 65536
MAX_PLAIN = 262144
MAX_STORE = 50 * 1024 * 1024
KEEP_SECONDS = 7 * 86400
_lock = threading.RLock()
ID = re.compile(r'^[a-f0-9]{32}$')
EVENTS = frozenset('process_start activity_create activity_start activity_resume activity_stop activity_destroy reload_native renderer_kill_planned renderer_recreate cover_timeout cover_show cover_hide page_loaded renderer_gone renderer_stall renderer_ready main_delay memory process_exit stream_attempt stream_up stream_down stream_digest stream_dispatch network_back call_ring call_answer call_start call_end page_ready call_pickup call_media_ready call_first_audio call_play_failed call_signal_ready page_start page_clock page_frame page_visible page_hidden page_hide page_show page_reload page_reload_hold page_navigation page_long_task page_frame_gap page_error page_request page_call upload_ok upload_failed budget_hold dropped '
                   # The native call (NativeCall.kt): ring prepared, Answer, offer, answer set,
                   # connected, her first words, hang up with a reason code, failure with a stage code.
                   'ncall_ring_ready ncall_answer ncall_offer_sent ncall_answer_set ncall_connected '
                   'ncall_first_speech ncall_hangup ncall_failed ncall_drop'.split())
FIELDS = frozenset('resume_id daemon_ms page_anchor_ms call_key attempt bridge_rtt_ms native_ms webview web_message_listener exit_at duration_ms away_ms status bytes plain_bytes ack_bytes reason pss_kb rss_kb free_mb low_memory page_ms origin_ms page_instance dns_ms connect_ms tls_ms response_ms dom_ms route stage count api build uptime_ms'.split())


def _folder():
    path = config.VAR / 'diagnosis'
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _prune():
    paths = sorted(_folder().glob('*.json'), key=lambda p: p.stat().st_mtime)
    total = sum(p.stat().st_size for p in paths)
    for path in paths:
        stat = path.stat()
        if stat.st_mtime < clock.now() - KEEP_SECONDS or total > MAX_STORE:
            total -= stat.st_size
            path.unlink(missing_ok=True)


def _valid(body):
    if not isinstance(body, dict) or set(body) != {'install', 'batch', 'events'}:
        raise ValueError('invalid diagnosis envelope')
    if any(not isinstance(body[k], str) or not ID.fullmatch(body[k]) for k in ('install', 'batch')):
        raise ValueError('invalid diagnosis ID')
    rows = body['events']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValueError('one to 1000 events required')
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'seq', 'process', 'at', 'elapsed_ms', 'event', 'fields'}:
            raise ValueError('invalid diagnosis event')
        if not isinstance(row['process'], str) or not ID.fullmatch(row['process']) or row['event'] not in EVENTS:
            raise ValueError('unknown diagnosis event')
        for key in ('seq', 'at', 'elapsed_ms'):
            value = row[key]
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 <= value <= 10**15:
                raise ValueError('invalid event clock')
        if not isinstance(row['seq'], int) or (row['process'], row['seq']) in seen:
            raise ValueError('duplicate event sequence')
        seen.add((row['process'], row['seq']))
        fields = row['fields']
        if not isinstance(fields, dict) or not set(fields) <= FIELDS:
            raise ValueError('unknown diagnosis field')
        for value in fields.values():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 10**15:
                raise ValueError('diagnosis fields must be bounded numbers')
    return body


def ingest(raw, encoding='gzip'):
    if not isinstance(raw, bytes) or len(raw) > MAX_WIRE or encoding != 'gzip':
        raise ValueError('gzip diagnosis body exceeds 64 KiB or has wrong encoding')
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            plain = stream.read(MAX_PLAIN + 1)
        if len(plain) > MAX_PLAIN:
            raise ValueError('decoded diagnosis exceeds 256 KiB')
        body = _valid(json.loads(plain))
    except (OSError, EOFError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('invalid compressed diagnosis') from exc
    with _lock:
        _prune()
        target = _folder() / (body['install'] + '-' + body['batch'] + '.json')
        duplicate = target.exists()
        if not duplicate:
            body.update(received=clock.now(), wire_bytes=len(raw), plain_bytes=len(plain))
            temp = target.with_suffix('.tmp')
            temp.write_text(json.dumps(body, separators=(',', ':')))
            temp.chmod(0o600)
            os.replace(temp, target)
            os.utime(target, (clock.now(), clock.now()))
            _prune()
    return {'ok': True, 'batch': body['batch'], 'duplicate': duplicate,
            'events': len(body['events']), 'wire_bytes': len(raw), 'plain_bytes': len(plain)}


def listing(actor=None):
    if actor:
        rec = registry.get(actor)
        if not rec or vault.side_of(rec) != 'personal':
            raise PermissionError('phone diagnosis is personal')
    with _lock:
        _prune()
        paths = sorted(_folder().glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:100]
        batches = []
        events = []
        seen = set()
        for path in paths:
            try:
                body = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            batches.append({k: body[k] for k in ('install', 'batch', 'received', 'wire_bytes', 'plain_bytes')})
            for row in reversed(body['events']):
                key = (body['install'], row['process'], row['seq'])
                if key not in seen and len(events) < 1000:
                    seen.add(key)
                    events.append({**row, 'install': body['install'], 'received': body['received']})
        events.sort(key=lambda r: (r['received'], r['process'], r['seq']), reverse=True)
    return {'events': events, 'batches': batches, 'retention_days': 7,
            'episodes': availability(events), 'native_calls': native_calls(events),
            'note': 'Phone clocks and daemon receipt clocks differ. Sequence gaps may mean rotation or lost records. These are observations, not a diagnosis.'}


def availability(events):
    """Group only phone monotonic clocks. Receipt/wall clocks never measure a stall."""
    groups = {}
    for row in events:
        resume = row['fields'].get('resume_id')
        if resume is not None and resume > 0:
            groups.setdefault((row['install'], row['process'], resume), []).append(row)
    result = []
    for (install, process, resume), rows in groups.items():
        rows.sort(key=lambda r: r['seq'])
        start = next((r for r in rows if r['event'] == 'activity_resume'), None)
        if start is None:
            continue
        origin = start['elapsed_ms']
        rows = [r for r in rows if 0 <= r['elapsed_ms'] - origin <= 60000]
        anchors = {}
        for row in rows:
            f = row['fields']
            if row['event'] == 'page_clock' and all(k in f for k in ('native_ms', 'page_anchor_ms', 'bridge_rtt_ms', 'page_instance')):
                anchors[f['page_instance']] = f
        evidence = []
        delays = []
        ready = None
        replied = False
        for row in rows:
            f, event = row['fields'], row['event']
            offset = row['elapsed_ms'] - origin
            uncertainty = None
            basis = 'native receipt' if event.startswith('page_') else 'native monotonic'
            anchor = anchors.get(f.get('page_instance'))
            if event.startswith('page_') and anchor and 'page_ms' in f:
                offset = anchor['native_ms'] + f['page_ms'] - anchor['page_anchor_ms'] - origin
                uncertainty = anchor['bridge_rtt_ms'] / 2
                basis = 'bridge paired'
                if offset + uncertainty < 0:
                    continue
            if event == 'page_ready':
                ready = {'offset_ms': max(0, offset), 'uncertainty_ms': uncertainty, 'basis': basis}
            duration = f.get('duration_ms', 0)
            cause = None
            if event == 'main_delay' and duration >= 1000:
                cause = 'Native main queue delayed'
            elif event == 'renderer_stall':
                cause = 'WebView renderer unresponsive'
            elif event == 'renderer_gone':
                cause = 'WebView renderer exited'
            elif event == 'page_long_task' and duration >= 1000:
                cause = 'Page main thread busy'
            elif event == 'page_frame_gap' and duration >= 1000:
                cause = 'Page frames delayed, cause unknown'
            elif event == 'page_request':
                replied |= 200 <= f.get('status', 0) < 400
                if f.get('status') == 0:
                    cause = 'Request failed, cause unknown'
                elif f.get('daemon_ms', 0) >= 1000:
                    cause = 'Daemon handler slow'
                elif 'daemon_ms' in f and duration - f['daemon_ms'] >= 1000:
                    cause = 'Delay outside daemon handler, cause unknown'
            if cause and cause not in delays:
                delays.append(cause)
            evidence.append({'seq': row['seq'], 'event': event, 'offset_ms': round(max(0, offset), 2),
                             'uncertainty_ms': uncertainty, 'basis': basis, 'fields': f})
        result.append({'id': f'{install}-{process}-{int(resume)}', 'at': start['at'],
                       'received': start['received'], 'resume': resume, 'process': process,
                       'summary': delays[0] if delays else 'Cause unknown', 'observed_delays': delays,
                       'ready': ready, 'daemon_reply': replied, 'timeline': evidence})
    result.sort(key=lambda r: r['received'], reverse=True)
    return result[:30]


NATIVE_STEPS = ('ncall_ring_ready', 'ncall_answer', 'ncall_offer_sent', 'ncall_answer_set',
                'ncall_connected', 'ncall_first_speech', 'ncall_hangup', 'ncall_failed', 'ncall_drop')


def native_calls(events):
    """One row per native call, by its numeric call key, steps in phone order. Offsets are on the
    phone's own monotonic clock from Answer; a missing step stays missing."""
    groups = {}
    for row in events:
        key = row['fields'].get('call_key')
        if row['event'] in NATIVE_STEPS and key:
            groups.setdefault((row['install'], row['process'], key), []).append(row)
    result = []
    for (install, process, key), rows in groups.items():
        rows.sort(key=lambda r: r['seq'])
        answer = next((r for r in rows if r['event'] == 'ncall_answer'), None)
        origin = answer['elapsed_ms'] if answer else rows[0]['elapsed_ms']
        steps = [{'event': r['event'], 'offset_ms': round(r['elapsed_ms'] - origin, 2),
                  'fields': {k: v for k, v in r['fields'].items() if k not in ('call_key', 'resume_id')}}
                 for r in rows]
        failed = next((r for r in rows if r['event'] == 'ncall_failed'), None)
        result.append({'id': f'{install}-{process}-{int(key)}', 'at': rows[0]['at'],
                       'received': rows[0]['received'], 'answered': answer is not None,
                       'failed_stage': failed['fields'].get('stage') if failed else None,
                       'steps': steps})
    result.sort(key=lambda r: r['received'], reverse=True)
    return result[:20]
