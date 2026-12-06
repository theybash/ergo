"""The nightly backup: personal only, no secrets, its restore rehearsed into an empty folder, and
the console alone may see it. Adapted from red (7b6985f) to green's paths."""

import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
from unittest.mock import patch
import zipfile

from commandcenter import backups, config, cron, registry, server, tasks
from tests.harness import Case


class Backups(Case):
    def test_nightly_backup_is_personal_secret_free_rehearsed_and_console_only(self):
        roots = {'personal': str(self.dir / 'ergo'), 'work': str(self.dir / 'ergo-work')}
        home = self.dir / 'ergo' / 'home'
        (home / 'memory').mkdir(parents=True)
        with patch.object(config, 'HOUSE_ROOT', self.dir), patch.object(config, 'HOUSE_ROOTS', roots):
            rec = registry.create('Home', str(home))
            work = registry.create('Work', str(self.dir / 'ergo-work' / 'desk'))
            (home / 'CLAUDE.md').write_text('Read the personal notes.')
            (home / 'memory' / 'safe.md').write_text('Water the garden on Monday.')
            (home / 'memory' / 'private.md').write_text('api_key = sk-' + 'x' * 30)
            (home / '.env').write_text('PRIVATE=excluded')
            task = tasks.add_mine('Personal recovery task', by=rec['id'], due=1787196000)
            tasks.add_mine('Work recovery task', by=work['id'], due=1787196000)
            cron.add(rec['id'], 'Local check', every=3600)

            made = backups.nightly()
            self.assertIsNotNone(made)
            path = backups.archive(made['id'])
            self.assertTrue(path.is_relative_to(self.dir / 'ergo-backups'))
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                every = b'\n'.join(z.read(n) for n in names)
            self.assertIn('ergo/home/memory/safe.md', names)
            self.assertNotIn('ergo/home/.env', names)
            self.assertNotIn(b'sk-xxxxxxxx', every)
            self.assertNotIn(b'Work recovery task', every)

            row = backups.listing()['backups'][0]
            folder = Path(row['rehearsal']['path'])
            self.assertIn(task['id'], (folder / 'var/tasks.jsonl').read_text())
            self.assertFalse(json.loads((folder / 'var/jobs.json').read_text())['jobs'][0]['enabled'])

            httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
            httpd.daemon_threads = True
            threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
            self.addCleanup(httpd.server_close)
            self.addCleanup(httpd.shutdown)

            def hit(headers):
                conn = http.client.HTTPConnection('127.0.0.1', httpd.server_address[1], timeout=10)
                conn.request('GET', '/api/backups', None, headers)
                code = conn.getresponse().status
                conn.close()
                return code
            self.assertEqual(hit({}), 403, 'an agent on this laptop is refused')
            self.assertEqual(hit({'X-Platform-Agent': rec['id'], 'X-Forwarded-For': 'fd7a:115c:a1e0::1'}), 403)
            self.assertEqual(hit({'X-Forwarded-For': 'fd7a:115c:a1e0::1'}), 200)


class Prune(Case):
    def test_a_failed_rehearsal_still_prunes_and_keeps_the_last_proven_backup(self):
        """9 Nov 2026: a rehearsal failing every night stopped the prune, and the disk filled."""
        import os
        with patch.object(config, 'HOUSE_ROOT', self.dir):
            home = backups._home()
            home.mkdir(parents=True, exist_ok=True)
            for i in range(15):
                z = home / f'z{i:02d}.zip'
                z.write_bytes(b'zip')
                os.utime(z, (1000 + i, 1000 + i))
            (home / 'z00.rehearsal.json').write_text('{}')

            def create():
                (home / 'new.zip').write_bytes(b'zip')
                return {'id': 'new'}
            with patch.object(backups, 'create', create), \
                    patch.object(backups, 'rehearse', side_effect=RuntimeError('bad row')):
                self.assertIsNone(backups.nightly())
            left = sorted(p.name for p in home.glob('*.zip'))
        self.assertIn('z00.zip', left, 'the last rehearsed backup stays')
        self.assertNotIn('z01.zip', left)
        self.assertEqual(len(left), backups.KEEP + 1)


class SecretFormats(Case):
    def test_telegram_slack_aws_and_jwt_tokens_are_redacted(self):
        """9 Nov 2026 audit: these four token formats passed the backup's secret filter."""
        for token in ['123456789:' + 'A' * 35, 'xoxb-' + '1234567890-abcdef', 'AKIA' + 'ABCDEFGHIJKLMNOP',
                      'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.' + 's' * 20]:
            self.assertEqual(backups._clean('note ' + token), 'note [secret omitted]', token)
