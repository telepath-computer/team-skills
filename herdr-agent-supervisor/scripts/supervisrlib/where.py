"""Which terminal system this process runs under: herdr-core, the Herdr terminal app, tmux, or none.

Environment variables alone can lie. A program started from a Herdr terminal-app
pane keeps HERDR_PANE_ID even when it later starts something under herdr-core,
and every child inherits it. So the answer comes from the process tree: walk up
from this process to the nearest terminal server, then check that the
environment agrees with it.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _proc(pid: int) -> Tuple[int, List[str], str]:
    stat = Path(f"/proc/{pid}/stat").read_text()
    ppid = int(stat.rsplit(")", 1)[1].split()[1])
    argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    comm = Path(f"/proc/{pid}/comm").read_text().strip()
    return ppid, [a.decode(errors="replace") for a in argv if a], comm


def _system_of(argv: List[str], comm: str) -> Optional[str]:
    prog = os.path.basename(argv[0]) if argv else ""
    if prog == "herdr-core" and "hold" in argv[1:2]:
        return "core"
    if prog == "herdr" and "server" in argv[1:2]:
        return "tui"
    if comm.startswith("tmux") and ("server" in comm or prog.startswith("tmux")):
        return "tmux"
    return None


def detect() -> Dict[str, Any]:
    chain: List[Dict[str, Any]] = []
    pid = os.getpid()
    system, server_pid = None, None
    while pid > 1:
        try:
            ppid, argv, comm = _proc(pid)
        except (OSError, ValueError, IndexError):
            break
        chain.append({"pid": pid, "comm": comm})
        found = _system_of(argv, comm)
        if found and pid != os.getpid():
            system, server_pid = found, pid
            break
        pid = ppid
    env = {
        "core": bool(os.environ.get("HC_TERMINAL_ID")),
        "tui": bool(os.environ.get("HERDR_PANE_ID")),
        "tmux": bool(os.environ.get("TMUX")),
    }
    stale = [k for k, present in env.items() if present and k != system]
    return {"system": system or "none", "server_pid": server_pid,
            "chain": [c["pid"] for c in chain], "env": env, "stale_env": stale}


def describe(info: Dict[str, Any]) -> str:
    names = {"core": "herdr-core (Herdr app)", "tui": "the Herdr terminal app", "tmux": "tmux", "none": "no terminal server"}
    lines = [f"running under {names[info['system']]}" + (f" (server pid {info['server_pid']})" if info["server_pid"] else "")]
    vars_ = {"core": "HC_TERMINAL_ID", "tui": "HERDR_PANE_ID / HERDR_WORKSPACE_ID", "tmux": "TMUX"}
    for k in info["stale_env"]:
        lines.append(f"ignoring {vars_[k]}: set in the environment, but this process is not under {names[k]} (inherited from an ancestor)")
    return "\n".join(lines)
