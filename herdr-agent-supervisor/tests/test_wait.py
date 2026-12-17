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


if __name__ == "__main__":
    unittest.main()
