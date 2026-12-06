import pathlib
import shutil
import tempfile
import unittest

from commandcenter import config, taskreplies


class TaskRepliedDot(unittest.TestCase):
    def setUp(self):
        self.var, config.VAR = config.VAR, pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(setattr, config, "VAR", self.var)
        self.addCleanup(shutil.rmtree, config.VAR, True)

    def test_his_task_message_gets_a_dot_until_seen(self):
        taskreplies.asked("nova", "[About his own task 0123456789: Pay rent]\nis it done?")
        self.assertEqual(taskreplies.answered("nova"), "0123456789")
        self.assertEqual(taskreplies.unseen(), ["0123456789"])
        taskreplies.seen("0123456789")
        self.assertEqual(taskreplies.unseen(), [])
        # A plain message lights nothing.
        taskreplies.asked("nova", "hi")
        self.assertIsNone(taskreplies.answered("nova"))


if __name__ == "__main__":
    unittest.main()
