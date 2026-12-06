"""Report one low memory episode with the largest agent process group."""

from types import SimpleNamespace
from unittest.mock import patch

from commandcenter import memory_guard
from tests.harness import Case


class MemoryGuard(Case):
    def test_a_fresh_job_counts_even_when_its_agent_is_asleep(self):
        memory = SimpleNamespace(rss=1024**3)
        run = SimpleNamespace(pid=10, info={"ppid": 1, "memory_info": memory})
        child = SimpleNamespace(pid=11, info={"ppid": 10, "memory_info": memory})
        with (patch.object(memory_guard.broker, "snapshot", return_value={}),
              patch.object(memory_guard.fresh, "process_roots", return_value={10: "box"}),
              patch.object(memory_guard.psutil, "process_iter", return_value=[run, child]),
              patch.object(memory_guard.os, "getpgid", return_value=10),
              patch.object(memory_guard.os, "getpgrp", return_value=99)):
            self.assertEqual(memory_guard.largest_group(), ("box", 10, 2 * memory.rss))

    def test_reports_the_largest_child_group_once_until_memory_recovers(self):
        big = 1024**3
        small = big // 10
        self.agent("box")
        self.agent("other")
        processes = [SimpleNamespace(pid=10, info={"ppid": 1, "memory_info": SimpleNamespace(rss=small)}),
                     SimpleNamespace(pid=11, info={"ppid": 10, "memory_info": SimpleNamespace(rss=big)}),
                     SimpleNamespace(pid=12, info={"ppid": 11, "memory_info": SimpleNamespace(rss=big)}),
                     SimpleNamespace(pid=20, info={"ppid": 1, "memory_info": SimpleNamespace(rss=big)})]
        free = SimpleNamespace(available=big)
        with (patch.object(memory_guard, "_warned", False),
              patch.object(memory_guard.broker, "snapshot", return_value={"box": {"pid": 10},
                                                                         "other": {"pid": 20}}),
              patch.object(memory_guard.psutil, "virtual_memory", return_value=free),
              patch.object(memory_guard.psutil, "process_iter", return_value=processes),
              patch.object(memory_guard.os, "getpgid", side_effect={10: 10, 11: 11, 12: 11, 20: 20}.get),
              patch.object(memory_guard.os, "getpgrp", return_value=99),
              patch.object(memory_guard.posts, "post") as post):
            memory_guard.check()
            memory_guard.check()
            self.assertEqual(post.call_count, 1)
            self.assertEqual(post.call_args.args[0], "box")
            self.assertIn("Group 11 uses about 2.00 GB", post.call_args.args[1])
            free.available = memory_guard.RECOVERED
            memory_guard.check()
            free.available = big
            memory_guard.check()
            self.assertEqual(post.call_count, 2)
