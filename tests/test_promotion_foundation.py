"""The default install uses the local house and asks for the Android server address."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PromotionFoundation(unittest.TestCase):
    def test_defaults_and_packaged_origin(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('PLATFORM_') and k != 'CODEX_HOME'}
        code = '''from pathlib import Path
from commandcenter import config, sandbox
assert config.HOUSE_ROOT == Path.home().resolve()
assert config.PORT_RANGE == (8100, 8199)
assert config.CODEX_HOME == Path.home() / '.codex'
assert not sandbox.enabled()
assert config.BRAND == ''
assert config.port_range('8200-8299') == (8200, 8299)
for invalid in ('8299-8200', '1-100', '8200:8299'):
 try: config.port_range(invalid)
 except ValueError: pass
 else: raise AssertionError(invalid)
'''
        subprocess.run([sys.executable, '-c', code], env=env, check=True)
        expected = json.loads(Path('android/capacitor.config.json').read_text())
        self.assertEqual(expected['appId'], 'dev.ergo.app')
        self.assertNotIn('url', expected['server'])

    def test_sandbox_starter_agents_stay_inside_the_clone(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "clone"
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("PLATFORM_") and k not in {"CODEX_HOME", "ERGO_HOME"}}
            env.update(PLATFORM_SANDBOX="1", PLATFORM_HOUSE_ROOT=str(root),
                       PLATFORM_VAR=str(root / "var"), PLATFORM_VIEWS=str(root / "views"))
            subprocess.run([sys.executable, "-c", "from commandcenter import starter; starter.seed()"],
                           env=env, check=True)
            self.assertTrue((root / "ergo" / "assistant" / "CLAUDE.md").is_file())
            env["ERGO_HOME"] = str(Path(folder) / "outside")
            blocked = subprocess.run([sys.executable, "-c", "from commandcenter import config"],
                                     env=env, capture_output=True, text=True)
            self.assertNotEqual(blocked.returncode, 0)
            self.assertIn("sandbox ERGO_HOME", blocked.stderr)
