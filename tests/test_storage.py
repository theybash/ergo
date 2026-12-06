import errno
from unittest.mock import patch

from commandcenter import storage
from tests.harness import Case


class Storage(Case):
    def test_a_failed_sync_keeps_the_previous_state(self):
        path = self.dir / "state.json"
        path.write_text('{"value": 1}')
        path.chmod(0o640)

        with patch.object(storage.os, "fsync", side_effect=OSError(errno.EIO, "sync failed")):
            with self.assertRaises(OSError):
                storage.write_text(path, '{"value": 2}')
        self.assertEqual(path.read_text(), '{"value": 1}')
        self.assertEqual(list(self.dir.glob(".state.json.*")), [])

        storage.write_text(path, '{"value": 2}')
        self.assertEqual(path.read_text(), '{"value": 2}')
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
