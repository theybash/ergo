"""Recall only searches current sources from the caller's house."""

import contextlib
import http.client
import json
import threading
import time
from array import array
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from commandcenter import config, posts, recall, recall_sources, registry, server, whatsapp
from tests.harness import Case


class RecallWall(Case):
    def test_personal_recall_boosts_keyword_matches_inside_the_source_filter(self):
        houses = {side: self.dir / side for side in ("personal", "work")}
        agent = registry.create(name="Reader", cwd=str(houses["personal"]))["id"]
        model = self.dir / "model.gguf"
        model.touch()
        docs = {
            "keyword": ("The heliostat was repaired.", [{"kind": "task", "id": "keyword"}]),
            "similar": ("The equipment was fixed.", [{"kind": "task", "id": "similar"}]),
            "outside": ("A heliostat note.", [{"kind": "memory", "id": "outside"}]),
        }
        with contextlib.closing(recall._index("personal")) as conn:
            with conn:
                conn.executemany("INSERT INTO embeddings VALUES (?, ?)", (
                    (key, array("f", [value]).tobytes())
                    for key, value in (("keyword", 0.59), ("similar", 0.60), ("outside", 0.90))
                ))
        def snapshot(_side, _model, kinds):
            return {
                key: (text, [cite for cite in sources if cite["kind"] in kinds])
                for key, (text, sources) in docs.items()
            }

        with (patch.object(config, "HOUSE_ROOTS", houses),
              patch.object(recall, "_available_kb", return_value=recall.MEMORY_FLOOR_KB),
              patch.object(recall, "_model", return_value=model),
              patch.object(recall, "_snapshot", side_effect=snapshot),
              patch.object(recall, "_embed", return_value=[array("f", [1.0])])):
            got = recall.search(agent, "What happened to the heliostat?", limit=1, sources=["task"])
            self.assertEqual(got["hits"][0]["sources"], [{"kind": "task", "id": "keyword"}])
            self.assertEqual(got["hits"][0]["score"], 0.59)
            got = recall.search(agent, "When did that happen?", limit=1, sources=["task"])
            self.assertEqual(got["hits"][0]["sources"], [{"kind": "task", "id": "similar"}])

    def test_a_partial_index_remains_readable_and_refresh_only_embeds_missing_rows(self):
        side = "personal"
        docs = {str(i): (f"synthetic note {i}", []) for i in range(5)}
        model = self.dir / "model.gguf"
        first = [array("f", [1.0]) for _ in range(4)]
        with patch.object(recall, "_embed", side_effect=[first, OSError("index was interrupted")]):
            self.assertTrue(recall._refresh_lock.acquire(timeout=2))
            recall._refresh(side, model, docs)
        with contextlib.closing(recall._index(side)) as conn:
            self.assertEqual(recall._stored(conn), set("0123"))

        try:
            with patch.object(recall, "_embed", return_value=[array("f", [1.0])]) as embed:
                recall._refresh_lock.acquire()
                recall._refresh(side, model, docs)
                embed.assert_called_once_with(model, ["title: none | text: synthetic note 4"])
            with contextlib.closing(recall._index(side)) as conn:
                self.assertEqual(recall._stored(conn), set(docs))
        finally:
            recall._failures.pop(side, None)

    def test_a_model_already_running_cannot_embed_below_the_memory_reserve(self):
        from unittest.mock import Mock

        model = self.dir / "model.gguf"
        model.touch()
        cleanup = Mock()
        running = (model, Mock(), "/isolated/model.sock", cleanup)
        with (patch.object(recall, "_running", running),
              patch.object(recall, "_available_kb", return_value=recall.MEMORY_FLOOR_KB + 1),
              patch.object(recall, "_request") as request):
            with self.assertRaisesRegex(MemoryError, "waiting for enough free memory"):
                recall._embed(model, ["synthetic batch"])
            self.assertIsNone(recall._running)
        request.assert_not_called()
        cleanup.close.assert_called_once_with()

    def test_a_source_removed_during_a_search_is_skipped(self):
        removed = self.dir / "removed.jsonl"
        with patch.object(recall_sources, "_local_file", return_value=True):
            self.assertEqual(list(recall_sources._rows(removed, self.dir)), [])

        present = self.dir / "present.md"
        present.write_text("Still here.")
        with patch.object(recall_sources, "_notes", return_value=[removed, present]):
            documents = list(recall_sources.documents("personal", []))
        self.assertEqual([text for text, _ in documents], ["present: Still here."])

    def test_recall_only_reads_posts_with_a_matching_source_side(self):
        houses = {side: self.dir / f"{side} house" for side in ("personal", "work")}
        for house in houses.values():
            house.mkdir()
        agent = registry.create(name="box", cwd=str(houses["work"]))["id"]
        with patch("commandcenter.vault.side_of", return_value="work"):
            posts.post(agent, "Written in the other house.")
        registry.update(agent, cwd=str(houses["personal"]))
        posts.post(agent, "Written in the personal house.")
        with posts._lock:
            posts._write({"event": "post", "id": "old", "agent": agent, "at": time.time(),
                          "text": "Written before posts recorded their side."})

        with patch.object(config, "HOUSE_ROOTS", houses):
            documents = list(recall_sources.documents("personal", registry.all()))
        self.assertEqual([text for text, _ in documents], ["Written in the personal house."])
        self.assertEqual(len(posts.listing()["posts"]), 3)

    def test_project_memory_stays_in_its_own_house_even_with_linked_folders(self):
        houses = {side: self.dir / f"{side} house" for side in ("personal", "work")}
        for house in houses.values():
            house.mkdir()
        work_project = config.project_dir(houses["work"])
        work_memory = work_project / "memory"
        work_memory.mkdir(parents=True)
        saved = work_memory / "work.md"
        saved.write_text("A work note")
        config.project_dir(houses["personal"]).symlink_to(work_project, target_is_directory=True)

        with patch.object(config, "HOUSE_ROOTS", houses):
            self.assertEqual(list(recall_sources._notes("personal")), [])
            self.assertEqual(list(recall_sources._notes("work")), [saved])

    def test_each_agent_can_only_recall_its_own_side(self):
        houses = {side: self.dir / f"{side} house" for side in ("personal", "work")}
        agents = {}
        chats = {}
        directory = config.VAR / "whatsapp"
        (directory / "messages").mkdir(parents=True)
        for side, house in houses.items():
            house.mkdir()
            agents[side] = registry.create(name=side, cwd=str(house))["id"]
            chat = f"{side}@g.us"
            chats[chat] = {"side": side, "name": side, "agent": agents[side]}
            row = {"id": side, "at": time.time(), "chat": chat, "from": "Sam",
                   "text": f"chat-{side}"}
            (directory / "messages" / f"{whatsapp.safe_id(chat)}.jsonl").write_text(
                json.dumps(row) + "\n")
            (house / "MEMORY.md").write_text(f"memory-{side}\n")
        chats["personal@g.us"]["read_from"] = time.time() - 30
        route_file = directory / "chats.json"
        route_file.write_text(json.dumps(chats))
        personal_log = directory / "messages" / f"{whatsapp.safe_id('personal@g.us')}.jsonl"
        with personal_log.open("a") as handle:
            handle.write(json.dumps({"id": "other", "at": time.time(), "chat": "work@g.us",
                                     "from": "Sam", "text": "a misfiled work message"}) + "\n")
            handle.write(json.dumps({"id": "before-route", "at": time.time() - 60,
                                     "chat": "personal@g.us", "from": "Sam",
                                     "text": "a message before the new route"}) + "\n")
        personal = agents["personal"]
        self.assertNotIn("misfiled work", json.dumps(whatsapp.read(personal)["messages"]))
        model = self.dir / "fake.gguf"
        model.touch()

        daemon = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        runner = threading.Thread(target=daemon.serve_forever, daemon=True)
        runner.start()
        self.addCleanup(daemon.server_close)
        self.addCleanup(daemon.shutdown)

        def ask(agent, **headers):
            with contextlib.closing(http.client.HTTPConnection(*daemon.server_address, timeout=5)) as client:
                client.request("POST", "/api/recall",
                               json.dumps({"query": "chat memory", "side": "work"}),
                               {"X-Platform-Agent": agent, **headers})
                response = client.getresponse()
                return response.status, json.load(response)

        def embed(model, texts):
            return [array("f", [1.0]) for _ in texts]

        with (patch.object(config, "HOUSE_ROOTS", houses),
              patch.object(recall, "_model", return_value=model),
              patch.object(recall, "_embed", side_effect=embed) as embeddings):
            self.assertEqual(ask("unknown")[0], 403)
            self.assertEqual(ask(agents["personal"], **{"X-Forwarded-For": "fd7a:115c:a1e0::2"})[0], 403)
            self.assertEqual(ask(agents["work"])[0], 403)
            for side, other in (("personal", "work"),):
                code, payload = ask(agents[side])
                self.assertEqual(code, 200)
                self.assertTrue(recall._refresh_lock.acquire(timeout=5))
                recall._refresh_lock.release()
                code, payload = ask(agents[side])
                self.assertEqual(code, 200)
                text = json.dumps(payload["hits"])
                self.assertIn(f"chat-{side}", text)
                self.assertIn(f"memory-{side}", text)
                self.assertNotIn(f"chat-{other}", text)
                self.assertNotIn(f"memory-{other}", text)
                self.assertNotIn("misfiled work", text)
                self.assertNotIn("a message before the new route", text)
                self.assertEqual(payload["status"], "ready")
            self.assertEqual(embeddings.call_count, 2)
            # Even while the old vector is still on disk, an unfollowed chat is gone.
            chats.pop("personal@g.us")
            route_file.write_text(json.dumps(chats))
            self.assertNotIn("chat-personal", json.dumps(ask(agents["personal"])[1]["hits"]))
            self.assertTrue(recall._refresh_lock.acquire(timeout=5))
            recall._refresh_lock.release()

    def test_source_filter_ranks_only_matches_on_the_callers_side(self):
        from commandcenter import tasks
        from tests.test_tools import ask, payload

        houses = {side: self.dir / f"{side} house" for side in ("personal", "work")}
        model = self.dir / "fake.gguf"
        model.touch()
        daemon = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=daemon.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()
        self.addCleanup(daemon.server_close)
        self.addCleanup(daemon.shutdown)
        api = f"http://127.0.0.1:{daemon.server_port}"

        def embed(_model, texts):
            return [array("f", [2.0 if "MEMORY:" in text else 1.0]) for text in texts]

        with (patch.object(config, "HOUSE_ROOTS", houses),
              patch.object(recall, "_available_kb", return_value=recall.MEMORY_FLOOR_KB + 1),
              patch.object(recall, "_model", return_value=model),
              patch.object(recall, "_embed", side_effect=embed)):
            agents = {}
            for side, house in houses.items():
                house.mkdir()
                (house / "MEMORY.md").write_text(f"{side} memory fixture\n")
                agents[side] = registry.create(name=side, cwd=str(house))["id"]
                tasks.add_mine(f"{side} task fixture", by=agents[side])

            for side, agent in (("personal", agents["personal"]),):
                with self.subTest(side=side):
                    args = {"query": "fixture", "limit": 1}
                    ask("recall", args, agent=agent, api=api)
                    self.assertTrue(recall._refresh_lock.acquire(timeout=5))
                    recall._refresh_lock.release()
                    all_kinds = payload(ask("recall", args, agent=agent, api=api))
                    self.assertEqual(all_kinds["hits"][0]["sources"][0]["kind"], "memory")
                    args["sources"] = ["task"]
                    filtered = payload(ask("recall", args, agent=agent, api=api))
                    self.assertEqual(filtered["available"], 1)
                    self.assertEqual([hit["text"] for hit in filtered["hits"]],
                                     [f"{side} task fixture"])
                    self.assertEqual([item["kind"] for item in filtered["hits"][0]["sources"]],
                                     ["task"])
                    args["sources"] = []
                    self.assertEqual(payload(ask("recall", args, agent=agent, api=api))["hits"], [])
                    args["sources"] = ["unknown"]
                    refused = ask("recall", args, agent=agent, api=api)["result"]
                    self.assertTrue(refused["isError"])
                    self.assertEqual(refused["content"][0]["text"],
                                     "Recall sources must be a list of these kinds. whatsapp, task, feed, memory.")
