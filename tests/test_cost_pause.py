"""The cost control pauses future runs, with the current job checked under its lock."""
import http.client
import json
import threading
from http.server import ThreadingHTTPServer

from commandcenter import clock, cron, server
from tests.harness import Case


class CostPause(Case):
    def test_console_pause_checks_current_job_and_keeps_active_run(self):
        agent = self.agent('cost-owner')
        job = cron.add(agent['id'], 'Check costs', every=3600)
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def request(headers, body=None, job_id=None):
            conn = http.client.HTTPConnection(*httpd.server_address, timeout=4)
            try:
                conn.request('PATCH', '/api/jobs/' + (job_id or job['id']),
                             json.dumps(body if body is not None else {'pause_future': True}), headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        console = {'X-Forwarded-For': 'fd7a:115c:a1e0::1'}
        self.assertEqual(request({})[0], 403)
        self.assertEqual(request(dict(console, **{'X-Platform-Agent': agent['id']}))[0], 403)
        self.assertTrue(cron.get(job['id'])['enabled'])
        # A task link added since the screen loaded must win over that old screen.
        with cron._lock:
            cron._load()[job['id']]['task_id'] = 'new-link'
        self.assertEqual(request(console)[0], 409)
        self.assertTrue(cron.get(job['id'])['enabled'])
        with cron._lock:
            current = cron._load()[job['id']]
            current.pop('task_id')
            current['running'] = 12345
        self.assertEqual(request(console, {'pause_future': True, 'task': 'replace'})[0], 409)
        self.assertEqual(request(console, {'pause_future': 1})[0], 409)
        code, saved = request(console)
        self.assertEqual(code, 200, saved)
        self.assertFalse(saved['enabled'])
        self.assertEqual(saved['running'], 12345)
        self.assertEqual(saved['task'], 'Check costs')
        self.assertEqual(request(console)[0], 200, 'pausing twice is harmless')
        token = saved['undo_pause_token']
        self.assertEqual(request({}, {'undo_pause': token})[0], 403)
        self.assertEqual(request(console, {'undo_pause': 'wrong'})[0], 409)
        code, resumed = request(console, {'undo_pause': token})
        self.assertEqual(code, 200, resumed)
        self.assertTrue(resumed['enabled'])
        self.assertEqual(resumed['running'], 12345)
        self.assertEqual(request(console, {'undo_pause': token})[0], 409)
        token = request(console)[1]['undo_pause_token']
        cron.update(job['id'], task='Changed after pause')
        self.assertEqual(request(console, {'undo_pause': token})[0], 409)
        self.assertFalse(cron.get(job['id'])['enabled'])
        cron.update(job['id'], enabled=True)
        token = request(console)[1]['undo_pause_token']
        clock.advance(31)
        self.assertEqual(request(console, {'undo_pause': token})[0], 409)
        self.assertFalse(cron.get(job['id'])['enabled'])
        work = self.agent('ergo-work/private')
        private_job = cron.add(work['id'], 'Private work task', every=3600)
        code, _ = request(console, job_id=private_job['id'])
        self.assertEqual(code, 200)
        self.assertFalse(cron.get(private_job['id'])['enabled'])
        with cron._lock:
            cron._load()[private_job['id']]['agent'] = 'missing-owner'
        self.assertEqual(request(console, job_id=private_job['id'])[0], 403)
        once = cron.add(agent['id'], 'One time', in_minutes=60)
        self.assertEqual(request(console, job_id=once['id'])[0], 409)
        self.assertEqual(request(console, job_id='deadbeef')[0], 404)
