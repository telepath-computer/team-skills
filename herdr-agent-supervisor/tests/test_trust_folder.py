"""Startup dialog handling in dispatch and resume; no live agents needed."""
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
ADD_NO = "This session hasn't worked here before.\n ❯ No, exit\n   Yes, add it\nEnter to confirm"
ADD_YES = "This session hasn't worked here before.\n   No, exit\n ❯ Yes, add it\nEnter to confirm"
AUTO_YES = ("Auto mode lets Claude handle permission prompts automatically.\n"
            "  ❯ Yes, set auto mode as my default permission mode\n    No, keep bypass permissions")
AUTO_NO = ("Auto mode lets Claude handle permission prompts automatically.\n"
           "    Yes, set auto mode as my default permission mode\n  ❯ No, keep bypass permissions")
UPDATE = ("Update available · 0.171.0 → 0.173.0\n› 1. Update now (runs `npm install -g @openai/codex`)\n"
          "  2. Skip\n  3. Skip until next version\n  enter continue · esc skip")


class StartupDialogTests(unittest.TestCase):
    def setUp(self):
        self.app = Supervisr(argparse.Namespace())
        self.app.client = Mock()
        self.blocked = {"agent": "claude", "agent_status": "blocked"}
        self.ready = {"agent": "claude", "agent_status": "idle"}
        self.app.client.agent_get.side_effect = [self.blocked, self.ready]
        self.app.blocked_evidence = Mock(return_value="blocked: something")
        p = patch("supervisrlib.cli.time.sleep")
        p.start()
        self.addCleanup(p.stop)
        # One screen read per wait, instead of polling for seconds.
        p = patch("supervisrlib.cli.wait_for", side_effect=lambda pred, timeout, interval=0.5: pred())
        p.start()
        self.addCleanup(p.stop)

    def screens(self, *texts):
        self.app.client.agent_read.side_effect = [{"text": t} for t in texts]

    def run_ready(self, trust=True, timeout=45):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = self.app._await_ready("alice", "w1:p2", timeout, trust_folder=trust)
        return result, output.getvalue()

    def keys(self):
        return self.app.client.keys.call_args_list

    def test_folder_trust_with_no_preselected_selects_yes(self):
        self.screens(NO, NO, YES)
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["down"]), call("w1:p2", ["enter"])])

    def test_yes_already_selected_does_not_toggle(self):
        self.screens(YES, YES)
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["enter"])])

    def test_reversed_numbered_options(self):
        self.screens("  1. Yes, I trust this folder\n> 2. No, exit",
                     "  1. Yes, I trust this folder\n> 2. No, exit",
                     "> 1. Yes, I trust this folder\n  2. No, exit")
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["up"]), call("w1:p2", ["enter"])])

    def test_resumed_session_folder_question_reported_without_status(self):
        # Claude does not report this one as blocked; the screen shows it.
        self.app.client.agent_get.side_effect = [{"agent": "claude", "agent_status": "unknown"}, self.ready]
        self.screens(ADD_NO, ADD_NO, ADD_YES)
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["down"]), call("w1:p2", ["enter"])])

    def test_auto_mode_offer_is_answered_no_without_trust_flag(self):
        self.screens(AUTO_YES, AUTO_YES, AUTO_NO)
        self.assertEqual(self.run_ready(trust=False)[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["down"]), call("w1:p2", ["enter"])])

    def test_codex_update_offer_is_skipped(self):
        self.app.client.agent_get.side_effect = [{"agent": "codex", "agent_status": "unknown"},
                                                 {"agent": "codex", "agent_status": "idle"}]
        self.screens(UPDATE)
        result, output = self.run_ready(trust=False)
        self.assertEqual(result["agent_status"], "idle")
        self.assertEqual(self.keys(), [call("w1:p2", ["esc"])])
        self.assertIn("never installs anything", output)

    def test_unrecognized_screen_sends_nothing(self):
        self.screens("Quick safety check")
        self.assertIsNone(self.run_ready()[0])
        self.app.client.keys.assert_not_called()

    def test_failed_navigation_does_not_submit_no(self):
        # The selection never moves (keys dropped): retry a few times, never press Enter.
        self.app.client.agent_read.side_effect = None
        self.app.client.agent_read.return_value = {"text": NO}
        self.assertIsNone(self.run_ready()[0])
        self.assertNotIn(call("w1:p2", ["enter"]), self.keys())
        self.assertEqual(self.keys(), [call("w1:p2", ["down"])] * 3)

    def test_dropped_key_is_pressed_again(self):
        self.screens(NO, NO, NO, NO, YES)
        self.assertEqual(self.run_ready()[0], self.ready)
        self.assertEqual(self.keys(), [call("w1:p2", ["down"]), call("w1:p2", ["down"]), call("w1:p2", ["enter"])])

    def test_no_flag_never_answers_trust_and_hint_does_not_assume_enter(self):
        self.screens(NO)
        result, output = self.run_ready(trust=False)
        self.assertIsNone(result)
        self.app.client.keys.assert_not_called()
        self.assertIn("--trust-folder", output)
        self.assertNotIn("answer alice enter", output)

    def test_unrelated_permission_is_not_accepted(self):
        self.screens("Allow this command?\n❯ 1. Yes\n  2. No")
        self.assertIsNone(self.run_ready()[0])
        self.app.client.keys.assert_not_called()

    def test_not_ready_by_the_deadline(self):
        self.assertIsNone(self.run_ready(timeout=0)[0])
        self.app.client.keys.assert_not_called()


if __name__ == "__main__":
    unittest.main()
