"""Offline heartbeat tests; queue delivery is mocked and state is temporary."""

import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/codex-heartbeat"
loader = importlib.machinery.SourceFileLoader("heartbeat", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
hb = importlib.util.module_from_spec(spec)
loader.exec_module(hb)
SID = "11111111-1111-4111-8111-111111111111"
EVENT = {"session_id": SID, "hook_event_name": "Stop"}


class HeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {
            "CODEX_HEARTBEAT_STATE_ROOT": self.temp.name + "/state",
            "CODEX_HOME": self.temp.name + "/codex",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def read(self):
        return json.loads((hb.root() / f"{SID}.json").read_text())

    def test_inactive_session_does_nothing(self):
        with patch.object(hb.time, "sleep") as sleep, patch.object(hb.subprocess, "run") as run:
            hb.hook(EVENT)
            sleep.assert_not_called()
            run.assert_not_called()
        self.assertFalse(hb.root().exists())

    def test_delay_and_cooldown(self):
        hb.start(SID, 180)
        result = subprocess.CompletedProcess([], 0, "Queued message", "")
        with patch.object(hb.time, "time", return_value=1000), \
             patch.object(hb.time, "sleep") as sleep, \
             patch.object(hb.subprocess, "run", return_value=result) as run:
            hb.hook(EVENT)
            hb.hook(EVENT)
            sleep.assert_called_once_with(180)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0],
                             ["codex", "queue", "--thread", SID, "--message", hb.PROMPT])
        self.assertEqual(self.read()["last_queued_at"], 1000)
        self.assertIsNone(self.read()["pending"])
        with patch.object(hb.time, "time", return_value=1180), \
             patch.object(hb.time, "sleep"), \
             patch.object(hb.subprocess, "run", return_value=result) as run:
            hb.hook(EVENT)
            run.assert_called_once()

    def test_stop_cancels_pending_send(self):
        hb.start(SID, 180)
        with patch.object(hb.time, "sleep", side_effect=lambda _: hb.stop(SID)), \
             patch.object(hb.subprocess, "run") as run:
            hb.hook(EVENT)
            run.assert_not_called()

    def test_stop_then_restart_does_not_revive_old_timer(self):
        hb.start(SID, 180)
        def restart(_):
            hb.stop(SID)
            hb.start(SID, 180)
        with patch.object(hb.time, "sleep", side_effect=restart), \
             patch.object(hb.subprocess, "run") as run:
            hb.hook(EVENT)
            run.assert_not_called()

    def test_repeated_start_preserves_pending_timer(self):
        hb.start(SID, 180)
        with hb.record(SID) as (path, data):
            data["pending"] = "token"
            hb.save(path, data)
        self.assertEqual(hb.start(SID, 180)["pending"], "token")
        self.assertIsNone(hb.start(SID, 90)["pending"])

    def test_queue_failure_is_recorded_without_retry(self):
        hb.start(SID, 180)
        with patch.object(hb.time, "sleep"), \
             patch.object(hb.subprocess, "run", side_effect=subprocess.TimeoutExpired("codex", 30)) as run, \
             patch("sys.stderr"):
            hb.hook(EVENT)
            run.assert_called_once()
        self.assertEqual(self.read()["last_exit_code"], -1)
        self.assertIsNone(self.read()["pending"])

    def test_interval_validation(self):
        for value in (0, -1, float("nan"), float("inf"), hb.HOOK_TIMEOUT):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hb.start(SID, value)

    def test_install_preserves_hooks_and_is_idempotent(self):
        home = Path(os.environ["CODEX_HOME"])
        home.mkdir()
        other = {"hooks": [{"type": "command", "command": "existing-hook"}]}
        original = {"hooks": {"SessionStart": [other], "Stop": [other]}}
        (home / "hooks.json").write_text(json.dumps(original))
        hb.install()
        hb.install()
        data = json.loads((home / "hooks.json").read_text())
        self.assertEqual(data["hooks"]["SessionStart"], [other])
        self.assertEqual(data["hooks"]["Stop"][0], other)
        self.assertEqual(len(data["hooks"]["Stop"]), 2)
        self.assertTrue(data["hooks"]["Stop"][1]["hooks"][0]["async"])
        self.assertEqual(len(list(home.glob("hooks.json.backup-*"))), 1)


if __name__ == "__main__":
    unittest.main()
