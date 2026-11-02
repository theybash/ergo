"""A new house starts with an assistant in the home agent's place and a creator, once only."""

from commandcenter import config, registry, starter
from tests.harness import Case


class Starter(Case):
    def test_first_start_makes_two_then_never_again(self):
        config.HOME = self.dir / "house"
        self.assertEqual(starter.seed(), [config.HOME_AGENT, "creator"])
        home = registry.get(config.HOME_AGENT)
        self.assertEqual((home["name"], home["role"]), ("Assistant", "master"))
        self.assertTrue((config.HOME / "creator" / "CLAUDE.md").read_text().startswith("# Creator"))
        registry.hide("creator")
        self.assertEqual(starter.seed(), [])
