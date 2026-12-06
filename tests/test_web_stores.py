"""The browser stores reconcile HTTP reads with live changes."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

TEST = Path(__file__).with_name("web_stores.mjs")
NODE = shutil.which("node") or shutil.which("node", path=os.path.expanduser("~/.local/bin"))


@unittest.skipUnless(NODE, "requires node")
class Stores(unittest.TestCase):
    def run_store_test(self, store):
        result = subprocess.run(
            [NODE, "--experimental-vm-modules", str(TEST), store],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_task_tick_survives_an_older_read(self):
        self.run_store_test("tasks")

    def test_feed_reconnect_fills_in_missed_posts_without_losing_live_updates(self):
        self.run_store_test("posts")
