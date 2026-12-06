"""A Codex agent gets its folder's safety settings, as a Claude agent does."""

import json
import os

from tests.harness import Case

from commandcenter import codex, delegates, registry
from commandcenter.codex_guard import guard

DENY = ["Bash(gh pr merge:*)", "Bash(gh api -X POST:*)", "Bash(git push --no-verify:*)",
        "Edit(/x/**)"]


class CodexSafety(Case):
    def house(self, env=True):
        home = self.dir / "ergo-work" / "acme"
        (home / ".claude").mkdir(parents=True)
        (home / ".gitconfig-agent").write_text("[core]\n")
        body = {"permissions": {"deny": DENY}}
        if env:
            body["env"] = {"GH_CONFIG_DIR": "/creds/work/gh",
                           "GIT_CONFIG_GLOBAL": str(home / ".gitconfig-agent"),
                           "CLAUDE_CODE_ARTIFACT": "1"}
        (home / ".claude" / "settings.json").write_text(json.dumps(body))
        return home

    def test_run_env_carries_settings_env_and_guard(self):
        home = self.house()
        env = codex.run_env("a", str(home))
        self.assertEqual(env["GH_CONFIG_DIR"], "/creds/work/gh")
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], str(home / ".gitconfig-agent"))
        self.assertNotIn("CLAUDE_CODE_ARTIFACT", env)
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(codex.GUARD))
        self.assertEqual(json.loads(env["ERGO_GUARD_DENY"]),
                         ["gh pr merge", "gh api -X POST", "git push --no-verify"])

    def test_invalid_guard_file_is_refused(self):
        home = self.house()
        (home / ".gitconfig-agent").unlink()
        with self.assertRaisesRegex(PermissionError, "GIT_CONFIG_GLOBAL"):
            codex.check_wall({"cwd": str(home)})
        (home / ".claude" / "settings.local.json").write_text("{not json")
        with self.assertRaisesRegex(PermissionError, "cannot be read"):
            codex.check_wall({"cwd": str(home)})

    def test_guard_refuses_what_settings_deny(self):
        env = {"ERGO_GUARD_DENY": json.dumps(["gh pr merge", "gh api -X POST"]),
               "ERGO_GUARD_GITCONFIG": "/hook.cfg", "GIT_CONFIG_GLOBAL": "/hook.cfg"}
        self.assertIsNotNone(guard.check("gh", ["pr", "merge", "7"], env))
        self.assertIsNotNone(guard.check("gh", ["api", "repos/x/issues", "-f", "t=1"], env))
        self.assertIsNone(guard.check("gh", ["pr", "view", "7"], env))
        self.assertIsNotNone(guard.check("git", ["push", "origin", "b", "--no-verify"], env))
        self.assertIsNotNone(guard.check("git", ["push"], {**env, "GIT_CONFIG_GLOBAL": ""}))
        self.assertIsNone(guard.check("git", ["status"], env))

    def test_the_guard_sees_through_env_config_aliases_and_moved_flags(self):
        """9 Nov 2026: three ways past the guard, found by an audit."""
        env = {"ERGO_GUARD_DENY": json.dumps(["gh pr merge"]), "ERGO_GUARD_GITCONFIG": "/hook.cfg",
               "GIT_CONFIG_GLOBAL": "/hook.cfg"}
        moved = {**env, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.hooksPath",
                 "GIT_CONFIG_VALUE_0": "/tmp"}
        self.assertIsNotNone(guard.check("git", ["push"], moved))
        self.assertIsNotNone(guard.check("gh", ["pr", "--repo", "o/r", "merge", "1"], env))
        self.assertIsNotNone(guard.check("gh", ["alias", "set", "mm", "pr merge"], env))
        self.assertIsNone(guard.check("gh", ["pr", "--repo", "o/r", "view", "1"], env))

    def test_make_delegate_takes_an_engine(self):
        home = self.house()
        registry.create(name="acme", cwd=str(home), model="opus")
        made = delegates.make("acme", "astra", "one topic", model="gpt-6-astra",
                              engine="codex")
        rec = registry.get(made["id"])
        self.assertEqual((rec["engine"], rec["model"]), ("codex", "gpt-6-astra"))
        self.assertEqual(registry.get(delegates.make("acme", "same", "x")["id"])["engine"],
                         "claude")
