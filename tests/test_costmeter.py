"""One ledger combines runs and sessions without counting copies twice."""
import datetime
import json
import http.client
import threading
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from commandcenter import clock, config, costmeter, registry, server
from tests.harness import Case


class CostMeter(Case):
    def test_daily_costs_deduplicate_sessions_runs_and_cumulative_rollouts(self):
        now = clock.now()
        iso = lambda value: datetime.datetime.fromtimestamp(value, datetime.timezone.utc).isoformat()
        agents = [{"id": "a", "name": "Alpha", "cwd": str(self.dir / "a"), "session_id": "main"},
                  {"id": "b", "name": "Beta", "cwd": str(self.dir / "b"), "engine": "codex"}]
        def write(path, rows):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        def reply(mid, input_count, timestamp=None):
            return {"type": "assistant", "timestamp": iso(timestamp or now - 30),
                    "message": {"id": mid, "model": "claude-opus-5-5",
                                "usage": {"input_tokens": input_count, "output_tokens": 10}}}
        folder = config.project_dir(agents[0]["cwd"])
        runfile = config.VAR / "job-runs" / "fresh.jsonl"
        write(runfile, [reply("fresh-reply", 900000)])
        write(folder / "main.jsonl", [reply("same", 1), reply("same", 100),
              reply("fresh-reply", 900000), reply("continuity", 400000, now - 20),
              reply("yesterday", 50, now - 86400), {"type": "cost-state", "totalCostUSD": 9999}])
        write(folder / "copy.jsonl", [reply("same", 100)])
        write(config.JOB_LOG, [
            {"ts": now - 100, "job": "fresh", "agent": "a", "kind": "fresh", "file": str(runfile),
             "tokens": {"in": 900000, "out": 10}, "cost_usd": 3.6},
            {"ts": now - 100, "job": "fresh", "agent": "a", "kind": "fresh", "file": str(runfile),
             "tokens": {"in": 900000, "out": 10}, "cost_usd": 3.6},
            {"ts": now - 25, "seconds": 10, "job": "continuity", "agent": "a", "kind": "continuity"},
            {"ts": now - 300, "seconds": 1, "job": "missing", "agent": "a", "kind": "continuity"}])
        codex = config.CODEX_HOME / "sessions" / "2026" / "08" / "19" / "rollout-test.jsonl"
        def token(value):
            return {"type": "event_msg", "timestamp": iso(now - 5), "payload": {"type": "token_count",
                "info": {"total_token_usage": {"input_tokens": value, "cached_input_tokens": 20, "output_tokens": 10}}}}
        write(codex, [{"type": "session_meta", "payload": {"cwd": agents[1]["cwd"]}},
                      {"type": "turn_context", "payload": {"model": "unpriced-model"}},
                      token(100), token(100), token(200)])
        jobs = [{"id": "fresh", "agent": "a", "task": "Repeated research", "every": 3600, "enabled": False},
                {"id": "continuity", "agent": "a", "task": "Daily", "at": "09:00", "task_id": "owned-task"}]
        with patch.object(costmeter.registry, "all", return_value=agents), patch.object(costmeter.cron, "all", return_value=jobs):
            got = costmeter.snapshot()
            self.assertEqual(got["today"]["input_tokens"], 1300300)
            self.assertEqual(got["week"]["input_tokens"], 1300350)
            self.assertEqual(got["week"]["unpriced_records"], 2)
            self.assertIsNone(got["subscription_cash"])
            fresh = next(j for j in got["repeating_jobs"] if j["id"] == "fresh")
            self.assertEqual(fresh["runs"], 1)
            self.assertFalse(fresh["enabled"])
            self.assertIsNone(fresh["task_id"])
            self.assertEqual(fresh["cost_per_run"], 3.6)
            self.assertEqual(len(fresh["expensive_runs"]), 1)
            cont = next(j for j in got["repeating_jobs"] if j["id"] == "continuity")
            self.assertEqual(cont["input_tokens"], 400000)
            self.assertTrue(cont["expensive_runs"])
            self.assertTrue(cont["enabled"])
            self.assertEqual(cont["task_id"], "owned-task")
            missing = next(j for j in got["top_jobs"] if j["id"] == "missing")
            self.assertEqual(missing["unknown_runs"], 1)
            self.assertIsNone(missing["enabled"])
            self.assertIsNone(missing["cost_per_run"])
            # Configured Codex rates price uncached and cached input separately.
            config.PRICES_FILE.write_text(json.dumps({"unpriced-model": {"input": 2, "cache_read": .2, "output": 10}}))
            priced = costmeter.snapshot()
            self.assertEqual(priced["week"]["unpriced_records"], 0)
            beta = next(a for a in priced["agents"] if a["id"] == "b")
            self.assertAlmostEqual(beta["estimated_usd"], .000464)
            heal = {"id": "repair", "agent": "b", "ts": now - 2, "model": "unpriced-model",
                    "tokens": {"in": 80, "cache_read": 20, "out": 10}}
            write(config.VAR / "selfheal-usage.jsonl", [heal, heal])
            healed = costmeter.snapshot()
            self.assertEqual(healed["week"]["input_tokens"], 1300450)
            self.assertEqual(next(j for j in healed["top_jobs"] if j["id"] == "selfheal:repair")["runs"], 1)

            work = {"id": "w", "name": "Work agent", "cwd": str(self.dir / "ergo-work" / "w"), "session_id": "work"}
            agents.append(work)
            workfile = config.project_dir(work["cwd"]) / "work.jsonl"
            write(workfile, [reply("work-only", 777)])
            jobs.append({"id": "work-job", "agent": "w", "task": "Private work title", "every": 60})
            with config.JOB_LOG.open("a") as log:
                log.write(json.dumps({"job": "work-job", "agent": "w", "ts": now - 50,
                                      "tokens": {"in": 99}, "cost_usd": 2}) + "\n")
            house = costmeter.snapshot()
            self.assertEqual(house["week"]["input_tokens"], healed["week"]["input_tokens"] + 876)
            self.assertIn("w", {a["id"] for a in house["agents"]})
            self.assertIn("work-job", {job["id"] for job in house["repeating_jobs"]})
            self.assertEqual(costmeter.snapshot("all")["week"], house["week"])
            with self.assertRaises(ValueError):
                costmeter.snapshot("demo")

        personal_id = registry.create("Personal", str(self.dir / "ergo" / "personal"))["id"]
        work_id = registry.create("Work", str(self.dir / "ergo-work" / "work"))["id"]
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        def hit(headers=None):
            conn = http.client.HTTPConnection(*httpd.server_address, timeout=5)
            conn.request("GET", "/api/costs?side=all", headers=headers or {})
            response = conn.getresponse()
            result = response.status, json.loads(response.read())
            conn.close()
            return result
        with patch.object(costmeter, "snapshot", side_effect=lambda side: {"side": side}) as reader:
            self.assertEqual(hit()[0], 403)
            self.assertEqual(hit({"X-Platform-Agent": "missing"})[0], 403)
            reader.assert_not_called()
            self.assertEqual(hit({"X-Platform-Agent": personal_id}), (200, {"side": "personal"}))
            self.assertEqual(hit({"X-Platform-Agent": work_id}), (200, {"side": "personal"}))
            self.assertEqual(hit({"X-Forwarded-For": "fd7a:115c:a1e0::1"}), (200, {"side": "personal"}))
        self.assertEqual(costmeter.job_title({"task": "Check the report. Then send it."}), "Check the report.")
