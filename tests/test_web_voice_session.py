"""The web call cleans up startup when its connection fails or the user hangs up."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

TEST = Path(__file__).with_name("web_voice_session.mjs")
NODE = shutil.which("node") or shutil.which("node", path=os.path.expanduser("~/.local/bin"))


@unittest.skipUnless(NODE, "requires node")
class VoiceSession(unittest.TestCase):
    def run_check(self, name):
        result = subprocess.run(
            [NODE, "--experimental-vm-modules", str(TEST), name],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_hangup_while_the_daemon_is_slow_stops_the_microphone(self):
        self.run_check("hangup")

    def test_bad_connection_answer_closes_the_microphone_and_call_session(self):
        self.run_check("bad-answer")
