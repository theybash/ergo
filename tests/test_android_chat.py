"""Opt-in single emulator check; normal suite needs no Android device."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

@unittest.skipUnless(os.environ.get('ERGO_ANDROID_TEST') == '1', 'explicit staging emulator check')
class AndroidChat(unittest.TestCase):
    def test_keyboard_stream_older_back_and_float(self):
        node = shutil.which('node')
        self.assertIsNotNone(node)
        script = Path(__file__).with_name('android_chat.mjs')
        out = os.environ.get('ERGO_ANDROID_OUT', '/tmp/ergo-android-chat-check')
        run = subprocess.run([node, str(script), out], capture_output=True, text=True, timeout=180)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
