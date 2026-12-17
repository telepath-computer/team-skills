"""Startup trust selection regressions; no live agents needed."""
import argparse
import contextlib
import io
import os
import tempfile
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
# Initialize state in isolation before importing modules that cache its paths.
os.environ["SUPERVISR_STATE_ROOT"] = tempfile.mkdtemp(prefix="supervisr-tests-")
import offline  # noqa: F401  (must precede the supervisrlib imports below)
from supervisrlib.cli import Supervisr

NO = "Quick safety check:\n❯ No, exit\n  Yes, I trust this folder\nEnter to confirm"
YES = "Quick safety check:\n  No, exit\n❯ Yes, I trust this folder\nEnter to confirm"


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.app = Supervisr(argparse.Namespace())
        self.app.client = Mock()
        self.blocked = {"agent": "claude", "agent_status": "blocked"}
        self.ready = {"agent": "claude", "agent_status": "idle", "interactive_ready": True}
        self.app.client.wait_stopped.return_value = {"reason": "status"}
        self.app.client.agent_get.side_effect = [self.blocked, self.ready]
        self.app.blocked_evidence = Mock(return_value="trust_prompt Quick safety check")
        self.sleep = patch("supervisrlib.cli.time.sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
        # One screen read per wait, instead of polling for seconds.
        self.wait = patch("supervisrlib.cli.wait_for", side_effect=lambda pred, timeout, interval=0.5: pred())
        self.wait.start()
        self.addCleanup(self.wait.stop)

    def run_ready(self, trust=True):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = self.app._await_ready("alice", "w1:p2", 45, trust_folder=trust)
        return result, output.getvalue()

    def test_home_default_no_selects_yes_and_checks_readiness_each_launch(self):
        for _ in range(2):
            self.app.client.reset_mock()
            self.app.client.wait_stopped.return_value = {"reason": "status"}
            self.app.client.agent_get.side_effect = [self.blocked, self.ready]
            self.app.client.agent_read.side_effect = [{"text": NO}, {"text": YES}]
            self.assertEqual(self.run_ready()[0], self.ready)
            self.assertEqual(self.app.client.keys.call_args_list,
                             [call("w1:p2", ["down"]), call("w1:p2", ["enter"])])
            self.assertTrue(self.app.client.agent_get.called)

    def test_yes_already_selected_does_not_toggle(self):
        self.app.client.agent_read.return_value = {"text": YES}
        self.assertEqual(self.run_ready()[0], self.ready)
        self.app.client.keys.assert_called_once_with("w1:p2", ["enter"])

    def test_reversed_numbered_options(self):
        self.app.client.agent_read.side_effect = [
            {"text": "  1. Yes, I trust this folder\n> 2. No, exit"},
            {"text": "> 1. Yes, I trust this folder\n  2. No, exit"}]
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.app.client.keys.call_args_list,
                         [call("w1:p2", ["up"]), call("w1:p2", ["enter"])])

    def test_unrecognized_selection_sends_nothing(self):
        self.app.client.agent_read.return_value = {"text": "Quick safety check"}
        self.assertIsNone(self.run_ready()[0])
        self.app.client.keys.assert_not_called()

    def test_failed_navigation_does_not_submit_no(self):
        # The selection never moves (keys dropped): retry a few times, never press Enter.
        self.app.client.agent_read.return_value = {"text": NO}
        self.assertIsNone(self.run_ready()[0])
        sent = self.app.client.keys.call_args_list
        self.assertNotIn(call("w1:p2", ["enter"]), sent)
        self.assertEqual(sent, [call("w1:p2", ["down"])] * 3)

    def test_dropped_key_is_pressed_again(self):
        self.app.client.agent_read.side_effect = [{"text": NO}, {"text": NO}, {"text": NO}, {"text": YES}]
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.app.client.keys.call_args_list,
                         [call("w1:p2", ["down"]), call("w1:p2", ["down"]), call("w1:p2", ["enter"])])

    def test_no_flag_never_answers_and_hint_does_not_assume_enter(self):
        result, output = self.run_ready(False)
        self.assertIsNone(result)
        self.app.client.keys.assert_not_called()
        self.assertNotIn("answer alice enter", output)

    def test_codex_behavior_unchanged(self):
        self.blocked["agent"] = "codex"
        self.app.blocked_evidence.return_value = "Do you trust the contents"
        self.assertEqual(self.run_ready()[0], self.ready)
        self.app.client.agent_read.assert_not_called()
        self.app.client.keys.assert_called_once_with("w1:p2", ["enter"])

    def test_unrelated_permission_is_not_accepted(self):
        self.app.blocked_evidence.return_value = "Allow this command?"
        self.assertIsNone(self.run_ready()[0])
        self.app.client.keys.assert_not_called()

    def test_still_starting_at_the_deadline_is_not_ready(self):
        self.app.client.wait_stopped.return_value = {"reason": "timeout"}
        self.assertIsNone(self.run_ready()[0])
        self.app.client.keys.assert_not_called()


if __name__ == "__main__":
    unittest.main()
