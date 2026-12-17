"""A coding agent's saved session on disk, for `supervisr resume`.

Resuming needs four facts the session records hold: which program wrote it, the
folder it ran in, and the model and effort its last reply used. A resumed Claude
gets its model back but falls back to the per-model default effort in
~/.claude/settings.json, so supervisr passes both explicitly. It also refuses to
resume a session that a running process still has open: two processes writing one
session corrupt it.
"""

from __future__ import annotations

import glob
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .hc import codex_rollout_is_main


def _claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _tail(path: Path, nbytes: int = 4_000_000) -> List[Dict[str, Any]]:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - nbytes))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    if size > nbytes:
        lines = lines[1:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _claude(path: Path) -> Dict[str, Any]:
    cwd = model = effort = None
    for e in _tail(path):
        if e.get("cwd"):
            cwd = e["cwd"]
        m = e.get("message") or {}
        if e.get("type") == "assistant" and m.get("model") and m["model"] != "<synthetic>":
            model = m["model"]
            if isinstance(e.get("effort"), str):
                effort = e["effort"]
    return {"kind": "claude", "path": path, "cwd": cwd, "model": model, "effort": effort, "subagent": False}


def _codex(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        try:
            meta = (json.loads(f.readline()) or {}).get("payload") or {}
        except json.JSONDecodeError:
            meta = {}
    model = effort = None
    cwd = meta.get("cwd")
    for e in _tail(path):
        if e.get("type") == "turn_context":
            pl = e.get("payload") or {}
            model = pl.get("model") or model
            effort = pl.get("effort") or pl.get("reasoning_effort") or effort
            cwd = pl.get("cwd") or cwd  # a session resumed elsewhere works in its latest turn's folder
    return {"kind": "codex", "path": path, "cwd": cwd, "model": model, "effort": effort,
            "subagent": not codex_rollout_is_main(str(path))}


def find(sid: str) -> Optional[Dict[str, Any]]:
    """The session's facts, or None if no Claude or Codex session has this id."""
    claude = glob.glob(str(_claude_home() / "projects" / "*" / f"{sid}.jsonl"))
    if claude:
        return _claude(Path(max(claude, key=os.path.getmtime)))
    codex = glob.glob(str(_codex_home() / "sessions" / "**" / f"rollout-*{sid}.jsonl"), recursive=True)
    if codex:
        return _codex(Path(max(codex, key=os.path.getmtime)))
    return None


def _cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        return " ".join(a.decode(errors="replace") for a in raw if a)[:160]
    except OSError:
        return "?"


def in_use(facts: Dict[str, Any], sid: str) -> Optional[str]:
    """Describe the running process that has this session open, or None."""
    if facts["kind"] == "claude":
        for f in (_claude_home() / "sessions").glob("*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            pid = d.get("pid")
            if d.get("sessionId") == sid and isinstance(pid, int) and Path(f"/proc/{pid}").exists():
                return f"process {pid} ({_cmdline(pid)})"
        return None
    target = str(facts["path"])
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    if os.readlink(fd) == target:
                        return f"process {proc.name} ({_cmdline(int(proc.name))})"
                except OSError:
                    continue
        except OSError:
            continue
    return None
