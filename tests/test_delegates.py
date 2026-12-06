"""Delegates: nine at most, none of their own, and never a way to the owner except their parent."""

import json
import tomllib
from pathlib import Path
from unittest.mock import patch

from tests.harness import Case

from commandcenter import broker, codex, config, delegates, mailbox, registry, status


class DelegateTests(Case):
    def test_a_restart_does_not_restore_a_delegate_archived_before_it_stopped(self):
        parent = self.agent("box")
        child = delegates.make(parent["id"], "topic", "One topic")["id"]
        status.agent(child, True)
        with patch.object(registry, "_save", side_effect=OSError("disk stopped")):
            with self.assertRaises(OSError):
                delegates.archive(parent["id"], child)
        self.assertFalse(registry.get(child)["archived"])

        with patch.object(broker, "sleep"):
            delegates.archive(parent["id"], child)
        status.reset()
        self.assertIn(child, status.were_awake())
        self.assertEqual(broker.restore(), [])
        with self.assertRaises(PermissionError):
            broker.start(child)

    def test_work_waits_for_a_delegate_that_cannot_wake(self):
        parent = self.agent("box")
        child = delegates.make(parent["id"], "topic", "One topic")["id"]
        with patch.object(broker, "send", side_effect=FileNotFoundError("engine missing")):
            self.assertEqual(delegates.tell(parent["id"], child, "Check the jobs."), "held")
        mailbox.reset()
        self.assertEqual([row["text"] for row in mailbox.peek(child)],
                         ["[From box, your parent]\nCheck the jobs."])

    def test_a_delegate_interrupted_before_registration_can_be_made_again(self):
        parent = self.agent("box")
        folder = Path(parent["cwd"]) / "delegates" / "topic"
        with patch.object(registry, "_save", side_effect=OSError("disk stopped")):
            with self.assertRaises(OSError):
                delegates.make(parent["id"], "topic", "Review the jobs.")
        self.assertEqual(registry.delegates(parent["id"]), [])
        self.assertIn("Review the jobs.", (folder / "CLAUDE.md").read_text())

        made = delegates.make(parent["id"], "topic", "Review the jobs.")
        self.assertEqual([row["id"] for row in registry.delegates(parent["id"])], [made["id"]])
        self.assertFalse((folder / ".delegate-pending").exists())

    def test_the_rules(self):
        home = self.dir / "acme"
        (home / ".claude").mkdir(parents=True)
        (home / ".claude" / "settings.json").write_text(json.dumps(
            {"env": {"CREDENTIAL_SIDE": "work"}, "permissions": {"deny": ["Bash(gh pr merge:*)"]}}))
        registry.create(name="acme", cwd=str(home))

        made = [delegates.make("acme", f"topic {n}", "one topic") for n in range(9)]
        one = registry.get(made[0]["id"])
        assert one["parent"] == "acme" and one["cwd"] == str(home / "delegates" / "topic-0")
        copied = json.loads((home / "delegates" / "topic-0" / ".claude" / "settings.json").read_text())
        assert copied["env"]["CREDENTIAL_SIDE"] == "work"
        assert "Bash(gh pr merge:*)" in copied["permissions"]["deny"]

        with self.assertRaises(OverflowError):
            delegates.make("acme", "tenth", "one too many")
        delegates.archive("acme", made[0]["id"])
        delegates.make("acme", "tenth", "fits now")
        with self.assertRaises(OverflowError):
            delegates.revive("acme", made[0]["id"])
        with self.assertRaises(PermissionError):
            delegates.make(made[1]["id"], "grandchild", "not allowed")

        assert delegates.refuse("/api/posts", {"agent": made[1]["id"]})
        assert delegates.refuse("/api/agents/x/call", {}, call_of=made[1]["id"])
        assert delegates.refuse("/api/posts", {"agent": "acme"}) is None

        # A delegate finishing its turn rings nothing on the phone.
        from commandcenter import server
        said = server.phone_digest({"agents": [{"id": "acme"}, {"id": "d", "parent": "acme"}]})
        assert list(said["agents"]) == ["acme"]

        delegates.set_hidden("acme", True)
        assert all(d["hidden"] for d in registry.delegates("acme"))

    def test_follow_up_actions_and_handoff_still_require_the_parent(self):
        parent = self.agent("box")
        child = delegates.make(parent["id"], "topic", "My topic")["id"]
        for path in ("/api/tasks/1234567890/done", "/api/qa/123456/reply",
                     "/api/mail/drafts/abc/edit", "/api/phone/alarm/test/cancel",
                     "/api/agents/box/handoff"):
            with self.subTest(path=path):
                target = parent["id"] if path.endswith("/handoff") else None
                self.assertIn("report_to_parent", delegates.refuse(path, {}, target, child))
                self.assertIsNone(delegates.refuse(path, {}, target, parent["id"]))
        self.assertIsNone(delegates.refuse("/api/agents/box/report", {}, caller=child))

    def test_new_codex_delegate_is_trusted_in_its_local_config(self):
        parent = self.agent("box")
        config_path = config.CODEX_HOME / "config.toml"
        config_path.parent.mkdir(exist_ok=True)
        original = 'model = "gpt-5.4"\n# Keep this comment.\n[projects."/other"]\ntrust_level = "untrusted"\n'
        config_path.write_text(original)
        made = delegates.make(parent["id"], "new", "My topic", engine="codex")
        text = config_path.read_text()
        self.assertTrue(text.startswith(original))
        entries = tomllib.loads(text)["projects"]
        self.assertEqual(entries[made["folder"]]["trust_level"], "trusted")
        self.assertEqual(entries["/other"]["trust_level"], "untrusted")

    def test_relative_codex_home_is_shared_by_delegate_setup_and_launch(self):
        parent = self.agent("box")
        settings = Path(parent["cwd"]) / ".claude" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"env": {"CODEX_HOME": ".agent-codex"}}))
        made = delegates.make(parent["id"], "new", "My topic", engine="codex")
        folder = Path(made["folder"])
        expected_home = folder / ".agent-codex"
        self.assertEqual(codex.run_env(made["id"], folder)["CODEX_HOME"], str(expected_home))
        saved = tomllib.loads((expected_home / "config.toml").read_text())
        self.assertEqual(saved["projects"][str(folder)]["trust_level"], "trusted")
