"""The CLAUDE.md files on Config: a save writes the file, logs what it replaced for the master
agent to read, and Put back the previous swaps the two."""

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from commandcenter import config, instructions
from tests.harness import Case


class Instructions(Case):
    def test_replay_requires_the_saved_base_and_preserves_other_edits(self):
        home = self.dir
        folder = home / "ergo"
        folder.mkdir()
        md = folder / "CLAUDE.md"
        md.write_text("Old rule.\n")
        with (patch.object(instructions, "HOME", home),
              patch.object(config, "HOME", folder)):
            key = instructions.files()[0]["key"]
            real_write = instructions.storage.write_text

            def interrupt_target(path, text, **kwargs):
                if path == md:
                    raise OSError("disk stopped before replacement")
                real_write(path, text, **kwargs)

            with patch.object(instructions.storage, "write_text", side_effect=interrupt_target):
                with self.assertRaises(OSError):
                    instructions.save(key, "New rule.\n")
            instructions.recover()
            instructions.recover()
            history = config.VAR / "instructions" / "edits.jsonl"
            rows = [json.loads(line) for line in history.read_text().splitlines()]
            self.assertEqual([(r["before"], r["after"]) for r in rows],
                             [("Old rule.\n", "New rule.\n")])
            self.assertEqual(instructions.restore(key)["text"], "Old rule.\n")

            # If the document landed, finish its history and undo without writing it again.
            with patch.object(instructions.logs, "append_row", side_effect=OSError("disk stopped")):
                with self.assertRaises(OSError):
                    instructions.save(key, "Live rule.\n")
            self.assertEqual(md.read_text(), "Live rule.\n")
            with patch.object(instructions.storage, "write_text", side_effect=interrupt_target):
                instructions.recover()
                instructions.recover()
            rows = [json.loads(line) for line in history.read_text().splitlines()]
            self.assertEqual([(r["before"], r["after"]) for r in rows[-1:]],
                             [("Old rule.\n", "Live rule.\n")])
            self.assertEqual(instructions.restore(key)["text"], "Old rule.\n")

            with patch.object(instructions.storage, "write_text", side_effect=interrupt_target):
                with self.assertRaises(OSError):
                    instructions.save(key, "Stale rules.\n")
            real_sync = instructions.storage.os.fsync

            def edit_while_syncing(fd):
                md.write_text("Edited by the owner.\n")
                real_sync(fd)

            with patch.object(instructions.storage.os, "fsync", side_effect=edit_while_syncing):
                instructions.recover()
            self.assertEqual(md.read_text(), "Edited by the owner.\n")
            self.assertEqual(len(list(history.parent.glob("edit-conflict-*.broken"))), 1)

            (history.parent / "edit-pending.json").write_text("")
            instructions.recover()
            self.assertEqual(instructions.doc(key)["text"], "Edited by the owner.\n")
            self.assertEqual(len(list(history.parent.glob("edit-unreadable-*.broken"))), 1)

    def test_a_save_is_written_logged_and_can_be_put_back(self):
        home = Path(tempfile.mkdtemp())
        (home / ".claude").mkdir()
        (home / ".claude" / "CLAUDE.md").write_text("Global rules.\n")
        (home / "ergo" / "assistant").mkdir(parents=True)
        md = home / "ergo" / "assistant" / "CLAUDE.md"
        md.write_text("Old rule.\nKeep this.\n")
        saved = instructions.HOME
        instructions.HOME = home
        config.HOME = home / "ergo"
        self.addCleanup(lambda: setattr(instructions, "HOME", saved))

        names = [f["name"] for f in instructions.listing()["files"]]
        self.assertEqual(names, ["Global, every Claude", "Ergo: assistant"])
        key = instructions.listing()["files"][1]["key"]
        instructions.save(key, "Keep this.\n")
        self.assertEqual(md.read_text(), "Keep this.\n")
        row = json.loads((config.VAR / "instructions" / "edits.jsonl").read_text().splitlines()[-1])
        self.assertEqual((row["before"], row["after"]), ("Old rule.\nKeep this.\n", "Keep this.\n"))
        with self.assertRaises(ValueError):
            instructions.save(key, "   ")
        instructions.restore(key)
        self.assertEqual(md.read_text(), "Old rule.\nKeep this.\n")
