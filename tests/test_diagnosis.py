import gzip
import http.client
import json
from http.server import ThreadingHTTPServer
import threading
from unittest.mock import patch
from commandcenter import diagnosis, registry, server, clock
from tests.harness import Case


class Diagnosis(Case):
    def test_private_bounded_deduplicated_timeline_and_http_boundary(self):
        personal = registry.create('Personal', str(self.dir / 'ergo/personal'))
        work = registry.create('Work', str(self.dir / 'ergo-work/work'))
        row = {'seq': 1, 'process': 'b' * 32, 'at': clock.now(), 'elapsed_ms': 700,
               'event': 'activity_resume', 'fields': {'away_ms': 700000}}
        body = {'install': 'a' * 32, 'batch': 'c' * 32, 'events': [row]}
        raw = gzip.compress(json.dumps(body).encode())
        self.assertFalse(diagnosis.ingest(raw)['duplicate'])
        self.assertTrue(diagnosis.ingest(raw)['duplicate'])
        self.assertEqual(len(diagnosis.listing(personal['id'])['events']), 1)
        with self.assertRaises(PermissionError): diagnosis.listing('unknown')
        for fields in [{'url': 'https://private.invalid/?token=secret'}, {'reason': 'message text'}, {'duration_ms': float('nan')}]:
            invalid = {**body, 'events': [{**row, 'fields': fields}]}
            with self.assertRaises(ValueError): diagnosis.ingest(gzip.compress(json.dumps(invalid).encode()))
        with self.assertRaises(ValueError): diagnosis.ingest(gzip.compress(b'x' * (diagnosis.MAX_PLAIN + 1)))
        with self.assertRaises(ValueError): diagnosis.ingest(b'x' * (diagnosis.MAX_WIRE + 1))
        with self.assertRaises(ValueError): diagnosis.ingest(raw, 'identity')
        # A later overlapping batch retains its own receipt, not duplicate timeline rows.
        diagnosis.ingest(gzip.compress(json.dumps({**body, 'batch': 'd' * 32}).encode()))
        self.assertEqual(len(diagnosis.listing()['events']), 1)
        httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()
        self.addCleanup(httpd.server_close); self.addCleanup(httpd.shutdown)
        def hit(method, path, payload=None, headers=None):
            conn = http.client.HTTPConnection('127.0.0.1', httpd.server_address[1], timeout=10)
            conn.request(method, path, body=payload, headers=headers or {})
            response = conn.getresponse(); status = response.status
            if path == "/api/diagnosis" and status == 200:
                self.assertRegex(response.getheader("Server-Timing"), r"^ergo;dur=\d+\.\d+$")
            response.read(); conn.close(); return status
        console = {'X-Forwarded-For': 'fd7a:115c:a1e0::1', 'Content-Encoding': 'gzip'}
        self.assertEqual(hit('POST', '/api/diagnosis/upload', raw), 403)
        self.assertEqual(hit('POST', '/api/diagnosis/upload', raw, {**console, 'X-Platform-Agent': personal['id']}), 403)
        self.assertEqual(hit('POST', '/api/diagnosis/upload', raw, console), 200)
        self.assertEqual(hit('POST', '/api/diagnosis/upload', b'x' * 65537, console), 400)
        self.assertEqual(hit('GET', '/api/diagnosis'), 403)
        self.assertEqual(hit('GET', '/api/diagnosis', headers={'X-Platform-Agent': 'unknown'}), 403)
        self.assertEqual(hit('GET', '/api/diagnosis', headers=console), 200)
        # Deliberately wrong wall/receipt clocks cannot turn into a resume delay.
        def event(seq, elapsed, name, fields=None, resume=1):
            return {**row, 'seq': seq, 'elapsed_ms': elapsed, 'at': 123,
                    'event': name, 'fields': {'resume_id': resume, **(fields or {})}}
        events = [event(2, 10000, 'activity_resume'),
                  event(3, 10100, 'page_clock', {'page_instance': 4, 'native_ms': 10050,
                        'page_anchor_ms': 50, 'bridge_rtt_ms': 20, 'page_ms': 60}),
                  event(4, 14000, 'page_ready', {'page_instance': 4, 'page_ms': 500}),
                  event(5, 14050, 'page_request', {'status': 200, 'duration_ms': 3500, 'daemon_ms': 30}),
                  event(6, 15000, 'main_delay', {'duration_ms': 2400}),
                  event(7, 20000, 'activity_resume', resume=2),
                  event(8, 20100, 'page_request', {'status': 200, 'duration_ms': 2000, 'daemon_ms': 1800}, resume=2),
                  event(9, 30000, 'activity_resume', resume=3),
                  event(10, 30500, 'page_frame', resume=3)]
        diagnosis.ingest(gzip.compress(json.dumps({**body, 'batch': 'e' * 32, 'events': events}).encode()))
        episodes = {item['resume']: item for item in diagnosis.listing()['episodes']}
        self.assertEqual(episodes[1]['ready']['offset_ms'], 500)
        self.assertEqual(episodes[1]['ready']['uncertainty_ms'], 10)
        self.assertIn('Native main queue delayed', episodes[1]['observed_delays'])
        self.assertIn('Delay outside daemon handler, cause unknown', episodes[1]['observed_delays'])
        self.assertEqual(episodes[2]['summary'], 'Daemon handler slow')
        self.assertEqual(episodes[3]['summary'], 'Cause unknown')
        self.assertIsNone(episodes[3]['ready'])
        self.assertFalse(episodes[3]['daemon_reply'])
        self.assertEqual(episodes[1]['timeline'][0]['offset_ms'], 0)
        feature = event(15, 39990, 'activity_create', {'web_message_listener': 0}, resume=3)
        diagnosis.ingest(gzip.compress(json.dumps({**body, 'batch': '1' * 32, 'events': [feature]}).encode()))
        stored = next(row for row in diagnosis.listing()['events'] if row['seq'] == feature['seq'])
        self.assertEqual(stored['fields'], feature['fields'])
        # A native call groups by its numeric key, from Answer, with its failure stage.
        calls = [event(11, 40000, 'ncall_ring_ready', {'call_key': 77, 'duration_ms': 900}, resume=3),
                 event(12, 41000, 'ncall_answer', {'call_key': 77}, resume=3),
                 event(13, 41400, 'ncall_offer_sent', {'call_key': 77}, resume=3),
                 event(14, 43000, 'ncall_failed', {'call_key': 77, 'stage': 5}, resume=3)]
        diagnosis.ingest(gzip.compress(json.dumps({**body, 'batch': 'f' * 32, 'events': calls}).encode()))
        native = diagnosis.listing()['native_calls'][0]
        self.assertEqual([s['offset_ms'] for s in native['steps']], [-1000, 0, 400, 2000])
        self.assertEqual(native['failed_stage'], 5)
        with patch.object(clock, 'now', return_value=clock.now() + 8 * 86400):
            self.assertFalse(diagnosis.listing()['events'])
