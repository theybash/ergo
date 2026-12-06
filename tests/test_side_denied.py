"""A house can disable selected connectors for its agents."""
import unittest
from unittest.mock import patch

from commandcenter.terminal import side_denied


class ConnectorPolicy(unittest.TestCase):
    def test_configured_connectors_are_denied(self):
        with patch.dict("os.environ", {"PLATFORM_DENY_TOOLS": "example_a, example_b"}):
            self.assertEqual(side_denied("/workspace/agent"), ["example_a", "example_b"])
