import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from supervisrlib.cli import UNTIL_CHOICES, expand_until  # noqa: E402


class UntilTest(unittest.TestCase):
    def test_stopped_means_idle_and_done(self):
        self.assertEqual(expand_until(["stopped"]), ["idle", "done"])

    def test_other_states_pass_through(self):
        self.assertEqual(expand_until(["stopped", "blocked"]), ["idle", "done", "blocked"])
        self.assertEqual(expand_until(["working"]), ["working"])

    def test_no_until_means_default(self):
        self.assertIsNone(expand_until(None))

    def test_idle_and_done_cannot_be_named_alone(self):
        self.assertNotIn("idle", UNTIL_CHOICES)
        self.assertNotIn("done", UNTIL_CHOICES)


if __name__ == "__main__":
    unittest.main()
