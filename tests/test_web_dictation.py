"""The microphone stops even when live dictation still waits for a connection."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

TEST = Path(__file__).with_name("web_dictation.mjs")
NODE = shutil.which("node") or shutil.which("node", path=os.path.expanduser("~/.local/bin"))


@unittest.skipUnless(NODE, "requires node")
class Dictation(unittest.TestCase):
    def run_check(self, name):
        result = subprocess.run(
            [NODE, "--experimental-vm-modules", str(TEST), name],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_stopping_does_not_wait_for_live_socket(self):
        self.run_check("stop")

    def test_cancel_stops_the_mic_before_a_slow_session_replies(self):
        self.run_check("cancel")
