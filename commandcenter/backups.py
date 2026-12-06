"""Personal recovery snapshots. No credentials, no in-place restore and no agent wake.

From red (7b6985f), Make the new apk with cherry picked stuff. Green has
no Backups screen: the daemon makes one backup a night at BACKUP_AT and rehearses its restore at
once, into an empty folder. Backups live outside the houses and the daemon's var, in BACKUP_DIR,
and the newest KEEP stay. GET /api/backups lists them for the console.
"""
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import threading
import time
import uuid
import zipfile

from . import config, cron, memories, posts, registry, tasks, vault

_lock = threading.Lock()
ID = re.compile(r'^[a-f0-9]{24}$')
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024
EXCLUDED = ['Work-side data', 'Credentials, auth files, tokens, cookies and signing keys',
            'Raw phone notifications, calls and audio', 'Chat transcripts and browser profiles',
            'Outbox files, caches, models and generated indexes', 'Active alarms and pending delivery queues']
_SECRET = re.compile(r'(?i)(?:-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[A-Za-z0-9_-]{30,}|\d{8,10}:[A-Za-z0-9_-]{35}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[A-Z0-9]{16}|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})|(?:password|api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret)\s*[=:]\s*["\']?[^\s"\']{8,}|https?://[^\s/]+:[^\s/]+@)')
_DENY = re.compile(r'(?i)(?:^\.env|auth|secret|credential|cookie|keystore|\.pem$|\.key$|\.p12$|\.jks$)')


KEEP = 14
BACKUP_AT = "03:30"


def _scope():
    """The personal house: the only place a backup reads agent folders from."""
    root = Path(config.HOUSE_ROOTS["personal"]).resolve()
    if not root.is_dir():
        raise ValueError('The personal house is not there')
    return root


def _home():
    path = Path(os.environ.get('PLATFORM_BACKUP_DIR') or Path(config.HOUSE_ROOT) / 'ergo-backups')
    path = path.absolute()
    var, houses = Path(config.VAR).resolve(), [Path(p).resolve() for p in config.HOUSE_ROOTS.values()]
    if path.is_symlink() or path.resolve().is_relative_to(var) or any(path.resolve().is_relative_to(h) for h in houses):
        raise ValueError('Backups must live outside the daemon state and the houses')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def _directory():
    return _home()


def _json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False) + '\n').encode()


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()
                if not re.search(r'(?i)(password|secret|credential|api.?key|access.?token|refresh.?token|authorization|cookie)', k)}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, str):
        return _SECRET.sub('[secret omitted]', value)
    return value


def _file(path, root, into, payload, stamps, omitted):
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        return
    if any(_DENY.search(part) for part in path.relative_to(root).parts):
        omitted.append('A file with a credential-related name')
        return
    before = path.stat()
    if before.st_size > MAX_FILE:
        omitted.append('An oversized document')
        return
    raw = path.read_bytes()
    after = path.stat()
    stamp = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    if stamp(before) != stamp(after):
        raise RuntimeError('A source changed while it was read. Try again.')
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        omitted.append('A non-text document')
        return
    if _SECRET.search(text):
        omitted.append('A document containing a likely credential')
        return
    payload[into] = raw
    stamps[str(path)] = (stamp(after), hashlib.sha256(raw).hexdigest())


def _capture():
    root = _scope()
    payload, stamps, omitted = {}, {}, []
    agents = [r for r in registry.all(include_hidden=True)
              if vault.side_of(r) == 'personal' and Path(r['cwd']).resolve().is_relative_to(root)
              and not Path(r['cwd']).is_symlink()]
    ids = {r['id'] for r in agents}
    safe_agents = []
    for rec in agents:
        safe = {k: rec.get(k) for k in ('id', 'name', 'engine', 'model', 'role', 'parent', 'hidden', 'archived', 'created', 'last_activity')}
        safe.update(cwd='@RESTORE@/ergo/' + rec['id'], session_id=None, codex_thread=None,
                    opencode_session=None, schedule=None, permission_mode='default')
        if safe.get('parent') not in ids:
            safe['parent'] = None
        safe_agents.append(_clean(safe))
        cwd = Path(rec['cwd'])
        for name in ('CLAUDE.md', 'AGENTS.md', 'MEMORY.md'):
            _file(cwd / name, cwd, f"ergo/{rec['id']}/{name}", payload, stamps, omitted)
        for name in ('memory', 'memories', '.claude/skills'):
            folder = cwd / name
            if folder.is_symlink() or not folder.is_dir():
                continue
            for path in folder.rglob('*'):
                if path.suffix.lower() in ('.md', '.txt', '.json', '.yaml', '.yml', '.toml', '.py', '.sh'):
                    _file(path, cwd, f"ergo/{rec['id']}/" + path.relative_to(cwd).as_posix(), payload, stamps, omitted)
        folder = memories.folder(rec)
        if folder.is_dir() and not folder.is_symlink() and folder.resolve().is_relative_to(Path(config.PROJECTS).resolve()):
            for path in folder.glob('*.md'):
                _file(path, folder, f"ergo/{rec['id']}/memory/imported-project/{path.name}", payload, stamps, omitted)
    payload['var/agents.json'] = _json({'version': 1, 'agents': safe_agents})
    jobs = []
    for job in cron.all():
        if job.get('agent') in ids:
            safe = _clean(job)
            safe.update(enabled=False, next=None, running=False)
            jobs.append(safe)
    payload['var/jobs.json'] = _json({'version': 1, 'jobs': jobs})
    with tasks._lock:
        rows = copy.deepcopy(tasks._held()['tasks'])
    rows = [r for r in rows.values() if r.get('side') == 'personal' and
            (r.get('owner') or r.get('by') or r.get('agent')) in ids | {'owner', None, ''}]
    payload['var/tasks.jsonl'] = b''.join(_json({'event': 'restored', 'id': r['id'], 'value': _clean(r)}) for r in rows)
    with posts._lock:
        rows = copy.deepcopy(posts._held()['posts'])
    payload['var/posts.jsonl'] = b''.join(_json(dict(_clean(r), event='post')) for r in rows.values() if r.get('agent') in ids)
    # State needed for learning is scoped by owner. Unknown future stores are not copied blindly.
    skill_state = Path(config.VAR) / 'skills/state.json'
    if skill_state.exists() and not skill_state.is_symlink():
        data = json.loads(skill_state.read_text())
        safe = {name: {k: _clean(v) for k, v in data.get(name, {}).items() if v.get('agent') in ids}
                for name in ('groups', 'skills')}
        safe['seen'] = [s for s in data.get('seen', []) if s.split(':', 1)[0] in ids]
        for group in safe['groups'].values():
            if group.get('status') in ('drafting', 'pending'):
                group['status'] = 'held'
        payload['var/skills/state.json'] = _json(safe)
    # These defaults make the rehearsal inert even if someone points a daemon at it.
    payload['var/proactive.json'] = _json({'on': False})
    payload['var/calm.json'] = _json({'on': True})
    # Source fingerprints detect rewrites between canonical captures, including a changed-then-restored value.
    for path in (config.AGENTS_FILE, config.JOBS_FILE, Path(config.VAR) / 'tasks.jsonl',
                 Path(config.VAR) / 'posts.jsonl', skill_state):
        path = Path(path)
        if path.exists():
            if path.is_symlink() or not path.resolve().is_relative_to(Path(config.VAR).resolve()):
                raise ValueError('State source leaves the daemon state')
            st = path.stat()
            stamps[str(path)] = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    if sum(map(len, payload.values())) > MAX_TOTAL:
        raise ValueError('Backup exceeds the 128 MB recovery limit')
    return payload, stamps, omitted


def create():
    with _lock:
        for _ in range(3):
            first, stamps, omitted = _capture()
            second, later, _ = _capture()
            if first == second and stamps == later:
                break
        else:
            raise RuntimeError('Sources kept changing. No backup was published; try again.')
        ident = uuid.uuid4().hex[:24]
        manifest = {'format': 1, 'id': ident, 'created': time.time(), 'side': 'personal',
                    'consistency': 'Two matching content captures and source fingerprints. Not an atomic whole-machine snapshot.',
                    'excluded': EXCLUDED, 'omitted_documents': len(omitted),
                    'files': {name: {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()} for name, raw in first.items()}}
        directory = _directory()
        target = directory / (ident + '.zip')
        temporary = directory / (ident + '.tmp')
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive_file:
                archive_file.writestr('manifest.json', _json(manifest))
                for name, raw in first.items():
                    archive_file.writestr(name, raw)
            temporary.chmod(0o600)
            _verify(temporary)
            temporary.replace(target)
        except BaseException:
            # A half-written archive, up to 128 MB, on the very night the disk is short. Neither
            # the prune nor the listing looks at .tmp, so it stayed for good.
            temporary.unlink(missing_ok=True)
            raise
        return _summary(manifest, target)


def archive(ident):
    if not ID.fullmatch(str(ident)):
        raise ValueError('Invalid backup id')
    path = _directory() / (ident + '.zip')
    if path.is_symlink() or not path.is_file():
        raise ValueError('Backup not found')
    return path


def _verify(path):
    try:
        return _verify_zip(path)
    except (zipfile.BadZipFile, KeyError, TypeError) as exc:
        raise ValueError('Invalid backup archive') from exc


def _verify_zip(path):
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        names = [r.filename for r in infos]
        if len(names) != len(set(names)) or 'manifest.json' not in names:
            raise ValueError('Duplicate archive path or missing manifest')
        if sum(r.file_size for r in infos) > MAX_TOTAL + 1024 * 1024:
            raise ValueError('Archive is too large')
        for row in infos:
            p = PurePosixPath(row.filename)
            kind = stat.S_IFMT(row.external_attr >> 16)
            if p.is_absolute() or '..' in p.parts or '\\' in row.filename or ':' in row.filename or kind not in (0, stat.S_IFREG):
                raise ValueError('Unsafe archive path or symbolic link')
        manifest = json.loads(z.read('manifest.json'))
        if manifest.get('format') != 1 or manifest.get('side') != 'personal' or set(names) != {'manifest.json', *manifest.get('files', {})}:
            raise ValueError('Invalid personal backup manifest')
        data = {}
        for name, spec in manifest['files'].items():
            if not name.startswith(('var/', 'ergo/')):
                raise ValueError('Unexpected restore path')
            raw = z.read(name)
            if len(raw) != spec['bytes'] or hashlib.sha256(raw).hexdigest() != spec['sha256']:
                raise ValueError('Backup hash mismatch')
            data[name] = raw
    return manifest, data


def _summary(manifest, path):
    return {'id': manifest['id'], 'created': manifest['created'], 'files': len(manifest['files']),
            'bytes': path.stat().st_size, 'omitted_documents': manifest['omitted_documents'],
            'consistency': manifest['consistency'], 'download': '/api/backups/' + manifest['id'] + '/download'}


def listing():
    rows = []
    for path in sorted(_directory().glob('*.zip'), reverse=True):
        if path.is_symlink():
            continue
        try:
            manifest, _ = _verify(path)
            row = _summary(manifest, path)
            receipt = path.with_suffix('.rehearsal.json')
            if receipt.exists() and not receipt.is_symlink():
                row['rehearsal'] = json.loads(receipt.read_text())
            rows.append(row)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            rows.append({'id': path.stem, 'error': 'Backup is damaged; restore is refused.'})
    return {'backups': sorted(rows, key=lambda r: r.get('created', 0), reverse=True), 'excluded': EXCLUDED,
            'note': 'Personal recovery only. Restore goes to an empty rehearsal folder, never the running house.'}


def restore(ident, destination):
    root = _home() / 'restore-rehearsals'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = Path(destination).absolute()
    if root.is_symlink() or target.is_symlink() or target.parent.resolve() != root.resolve() or target.name.startswith('.'):
        raise ValueError('Restore only into a new empty folder directly under restore-rehearsals')
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise ValueError('Restore destination must be empty')
    manifest, data = _verify(archive(ident))
    staging = root / ('.restore-' + uuid.uuid4().hex)
    staging.mkdir(mode=0o700)
    try:
        for name, raw in data.items():
            path = staging / name
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if name == 'var/agents.json':
                rows = json.loads(raw)
                for rec in rows['agents']:
                    rec.update(cwd=str(target / 'ergo' / rec['id']), session_id=None,
                               codex_thread=None, opencode_session=None, schedule=None)
                raw = _json(rows)
            if name == 'var/jobs.json':
                rows = json.loads(raw)
                for job in rows['jobs']:
                    job.update(enabled=False, next=None, running=False)
                raw = _json(rows)
            path.write_bytes(raw)
            path.chmod(0o600)
            if path.read_bytes() != raw:
                raise ValueError('Restored file did not match its checked data')
        (staging / 'RESTORE.md').write_text('Personal recovery rehearsal. Not connected to any live daemon.\nCredentials, transcripts, alarms and delivery queues were excluded. Jobs are disabled and sessions are fresh.\nReview documents for sensitive text before sharing. Never copy this over a running house.\n')
        staging.replace(target)
    except Exception:
        shutil.rmtree(staging)
        raise
    return {'ok': True, 'files': len(data), 'path': str(target), 'at': time.time(), 'source': manifest['id'],
            'note': 'Hashes checked. Agent folders remapped. Jobs disabled. No process was started.'}


def rehearse(ident):
    with _lock:
        destination = _home() / 'restore-rehearsals' / ('backup-' + ident + '-' + uuid.uuid4().hex[:6])
        result = restore(ident, destination)
        path = archive(ident).with_suffix('.rehearsal.json')
        path.write_bytes(_json(result))
        path.chmod(0o600)
        return result


def _prune():
    """Keep the newest KEEP backups and their rehearsals; older ones go."""
    home = _home()
    zips = sorted((p for p in home.glob('*.zip') if not p.is_symlink()), key=lambda p: p.stat().st_mtime, reverse=True)
    # The newest backup whose restore was rehearsed is kept even when it is older than the rest:
    # nights of failed rehearsals must not push out the last one known to restore.
    proven = next((z for z in zips if z.with_suffix('.rehearsal.json').exists()), None)
    for old in zips[KEEP:]:
        if old == proven:
            continue
        receipt = old.with_suffix('.rehearsal.json')
        if receipt.exists():
            try:
                done = json.loads(receipt.read_text()).get('path')
            except (OSError, ValueError):
                done = None
            if done and Path(done).parent.resolve() == (home / 'restore-rehearsals').resolve():
                shutil.rmtree(done, ignore_errors=True)
            receipt.unlink(missing_ok=True)
        old.unlink(missing_ok=True)


def nightly():
    """One backup and its restore rehearsal. A failure is logged, and the next night tries again."""
    from . import logs
    log = logs.get(__name__)
    try:
        made = create()
        try:
            rehearse(made['id'])
        finally:
            # Pruned whatever the rehearsal did. When it failed every night, a new archive still
            # landed each night and none was ever removed, so the disk filled.
            _prune()
        log.info('backup %s made and its restore rehearsed', made['id'])
        return made
    except Exception:
        log.exception('the nightly backup failed')
        return None


def _next_wait(now=None):
    import datetime
    now = datetime.datetime.fromtimestamp(now or time.time())
    hour, minute = map(int, BACKUP_AT.split(':'))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= now:
        due += datetime.timedelta(days=1)
    return (due - now).total_seconds()


def start():
    """Arm the nightly backup. Each run arms the next."""
    def run():
        nightly()
        start()
    timer = threading.Timer(_next_wait(), run)
    timer.daemon = True
    timer.start()
    return timer
