"""Imported by every test module: keep tests away from a live herdr-core.

supervisr looks at its own process tree to tell whether it runs in a herdr-core
terminal, and then asks herdr-core about that terminal. Tests run wherever the
developer is, often inside herdr-core, so they pretend to run outside it.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from supervisrlib import where  # noqa: E402

where.detect = lambda: {"system": "none", "server_pid": None, "chain": [], "env": {}, "stale_env": []}
