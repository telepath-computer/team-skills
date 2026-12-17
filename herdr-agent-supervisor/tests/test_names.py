"""Name rotation and dispatch preflight without launching agents."""
import argparse
import concurrent.futures
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
# Initialize state in isolation before importing modules that cache its paths.
os.environ["SUPERVISR_STATE_ROOT"] = tempfile.mkdtemp(prefix="supervisr-tests-")
import offline  # noqa: F401  (must precede the supervisrlib imports below)
from supervisrlib import state
from supervisrlib.names import NAME_POOL, next_name
from supervisrlib.cli import Supervisr


class NamesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.patch = patch.object(state, "STATE_ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_rotation_wraps_without_reserving(self):
        self.assertEqual([next_name(lambda: []) for _ in NAME_POOL], list(NAME_POOL))
        self.assertEqual(next_name(lambda: []), "alice")
        self.assertNotIn("vera", NAME_POOL)

    def test_taken_names_and_exhaustion(self):
        self.assertEqual(next_name(lambda: ["alice", "bob"]), "carol")
        pointer = (self.root / "name-pointer").read_text()
        with self.assertRaisesRegex(ValueError, "all .* names"):
            next_name(lambda: NAME_POOL)
        self.assertEqual((self.root / "name-pointer").read_text(), pointer)
        self.assertEqual(next_name(lambda: []), "dave")

    def test_lookup_failure_does_not_advance(self):
        def fail():
            raise RuntimeError("server unavailable")
        with self.assertRaises(RuntimeError):
            next_name(fail)
        self.assertEqual(next_name(lambda: []), "alice")

    def test_concurrent_processes_advance_one_shared_pointer(self):
        env = dict(os.environ, SUPERVISR_STATE_ROOT=str(self.root), PYTHONPATH=str(SCRIPTS))
        def request(_):
            return subprocess.check_output([sys.executable, "-c",
                "from supervisrlib.names import next_name; print(next_name(lambda: []))"],
                env=env, text=True).strip()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            names = list(pool.map(request, range(16)))
        self.assertEqual(set(names), set(NAME_POOL[:16]))
        self.assertEqual(next_name(lambda: []), NAME_POOL[16])

    def test_cli_checks_all_agents_including_idle_other_workspace(self):
        app = Supervisr(argparse.Namespace(json=True))
        app.client = Mock()
        app.client.terminals.return_value = [
            {"name": "alice", "labels": {"herdr.space": "s2"}, "status": {"state": "idle"}}]
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(app.cmd_name(), 0)
        self.assertEqual(output.getvalue().strip(), '{"name": "bob"}')
        app.client.terminals.assert_called_once_with()

    def test_dispatch_collision_precedes_any_creation(self):
        app = Supervisr(argparse.Namespace(name="alice"))
        app.client = Mock()
        app.client.terminals.return_value = [{"name": "alice"}]
        with self.assertRaisesRegex(SystemExit, "already in use"):
            app.cmd_dispatch()
        self.assertEqual([call[0] for call in app.client.mock_calls], ["terminals"])


if __name__ == "__main__":
    unittest.main()
