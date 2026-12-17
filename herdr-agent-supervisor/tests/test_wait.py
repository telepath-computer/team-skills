"""Waiting has one meaning: until the agent stops working, whatever it stops in."""
import unittest

import offline  # noqa: F401  (must precede the supervisrlib imports below)
from supervisrlib.cli import build_parser
from supervisrlib.hc import stopped


class StoppedTest(unittest.TestCase):
    def test_every_state_but_working_counts_as_stopped(self):
        for status in ("idle", "done", "blocked", "error", "unknown", "exited", None):
            self.assertTrue(stopped(status), status)

    def test_working_is_not_stopped(self):
        self.assertFalse(stopped("working"))


class WaitOptionsTest(unittest.TestCase):
    def test_there_is_no_option_to_wait_for_one_state(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["wait", "worker", "--until", "done"])
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["events", "--until", "idle"])


class ExtraAgentFlagsTest(unittest.TestCase):
    def test_flags_after_double_dash_go_to_the_agent(self):
        from unittest import mock
        from supervisrlib import cli
        seen = {}
        class Fake:
            def __init__(self, args): seen["args"] = args
            def cmd_resume(self): return 0
        with mock.patch.object(cli, "Supervisr", Fake), mock.patch.object(cli.state, "ensure_dirs"):
            cli.main(["resume", "sid-1", "--name", "x", "--", "--add-dir", "/home/user"])
        self.assertEqual(seen["args"].session, "sid-1")
        self.assertEqual(seen["args"].agent_args, ["--add-dir", "/home/user"])

    def test_other_commands_refuse_them(self):
        from supervisrlib import cli
        with self.assertRaises(SystemExit):
            cli.main(["sweep", "--", "--add-dir", "/x"])


if __name__ == "__main__":
    unittest.main()
