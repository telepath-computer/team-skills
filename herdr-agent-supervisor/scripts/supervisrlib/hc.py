"""herdr-core, through its command-line tool `hc`: agents, the caller's place, and scope.

supervisr never talks to herdr-core's socket. Every call runs `hc <command> --json`
and reads what it prints, so supervisr does exactly what a person typing `hc`
would, and follows `hc` when its protocol changes.

A herdr-core terminal running Claude Code, Codex or Pi becomes an agent record:

  pane_id        the terminal's address (t7, t1b)
  name           its name, or the address when it has none
  agent          claude | codex | pi
  agent_status   the program's own status word: idle, working, done, blocked,
                 error; "unknown" before it reports one; "exited" once it ended
  agent_session  the native session id, read from the program's process
  workspace_id   the Herdr app space it is shown in (label `herdr.space`)
  owner          the terminal of the supervisor that started or adopted it

Nothing here types into a terminal on its own. Text and keys reach a terminal
only through `send` and `keys`, each called by an explicit supervisor command.
"""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from . import where as where_mod
from .adapters import claude as claude_ad

KIND = {"claude-code": "claude", "claude": "claude", "codex": "codex", "pi": "pi"}
OWNER_LABEL = "supervisr.owner"
KIND_LABEL = "supervisr.kind"
SPACE_LABEL = "herdr.space"
TAB_LABEL = "herdr.tab"
# The hc wrapper in this skill refuses `hc run` of an agent; supervisr starts agents
# with exactly the flags they need, so it uses the wrapper's override.
RUN_OVERRIDE = {"HC_RUN_AGENT_WITHOUT_DISPATCH": "1"}
ROLLOUT_RE = re.compile(r"/rollout-[^/]*?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
# hc error kinds that callers test for, under the names they use.
ERROR_CODES = {"not_found": "agent_not_found"}
# How long to keep retrying hc's "still starting: its output has not settled" refusal
# (Codex animates its banner for a while after it starts).
SETTLE_RETRY_S = 60.0


class HcError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class ScopeError(ValueError):
    """The caller gave no way to tell which agents a command should see."""


def stopped(status: Optional[str]) -> bool:
    """True unless the agent is working. Idle, done, blocked, error, unknown and exited
    all count as stopped: a supervisor waits for an agent to stop working, never for
    one particular word."""
    return status != "working"


# -- running hc --------------------------------------------------------------------

def _run(args: List[str], *, timeout: Optional[float], env_extra: Optional[Dict[str, str]] = None,
         verbose: bool = False) -> subprocess.CompletedProcess:
    if verbose:
        import shlex
        import sys
        print(f"hc> {shlex.join(args)}", file=sys.stderr)
    env = dict(os.environ, **(env_extra or {}))
    try:
        return subprocess.run(["hc", *args], capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise HcError("no_hc", "hc is not on PATH (herdr-core is not installed here?)")
    except subprocess.TimeoutExpired:
        raise HcError("timeout", f"`hc {args[0]}` did not finish within {timeout:.0f}s")


def hc_json(args: List[str], *, timeout: Optional[float] = 60.0, env_extra: Optional[Dict[str, str]] = None,
            verbose: bool = False) -> Any:
    """Run `hc <args>` (args must include --json) and return the JSON it printed."""
    p = _run(args, timeout=timeout, env_extra=env_extra, verbose=verbose)
    out = p.stdout.strip()

    def parse(text: str) -> Any:
        for candidate in (text, text.splitlines()[-1] if text else ""):
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue
        return None

    data: Any = parse(out) if out else None
    if data is None and p.returncode != 0:
        data = parse(p.stderr.strip())  # some hc errors arrive on stderr
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        err = data["error"]
        kind = str(err.get("kind") or "error")
        msg = str(err.get("message") or "")
        if err.get("hint"):
            msg += f" ({err['hint']})"
        raise HcError(ERROR_CODES.get(kind, kind), msg)
    if data is None and p.returncode != 0:
        raise HcError("hc_failed", (p.stderr or out or f"hc {args[0]} exited {p.returncode}").strip())
    return data if data is not None else {}


def hc_text(args: List[str], *, timeout: Optional[float] = 60.0, verbose: bool = False) -> str:
    p = _run(args, timeout=timeout, verbose=verbose)
    if p.returncode != 0:
        raise HcError("hc_failed", (p.stderr or p.stdout or f"hc {args[0]} exited {p.returncode}").strip())
    return p.stdout


# -- sessions, read from the agent's own process -----------------------------------

def _pids(t: Dict[str, Any]) -> List[int]:
    fg = t.get("foreground") or {}
    return [p for p in (fg.get("pid"), t.get("pid")) if isinstance(p, int) and p > 0]


def _descendants(pids: List[int]) -> List[int]:
    seen: List[int] = []
    queue = list(pids)
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.append(pid)
        try:
            queue.extend(int(c) for c in Path(f"/proc/{pid}/task/{pid}/children").read_text().split())
        except OSError:
            continue
    return seen


def codex_rollout_is_main(path: str) -> bool:
    """Codex keeps sub-agent threads open in the same process; those have a parent thread."""
    try:
        with open(path, encoding="utf-8") as f:
            meta = (json.loads(f.readline()) or {}).get("payload") or {}
    except (OSError, ValueError):
        return False
    return not meta.get("parent_thread_id") and meta.get("thread_source") != "subagent"


def codex_session(pids: List[int]) -> Optional[str]:
    """The session id of the Codex main thread, from the rollout file it keeps open.
    Codex creates that file at the first prompt, so a fresh Codex has none yet."""
    for pid in _descendants(pids):
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            m = ROLLOUT_RE.search(target)
            if m and codex_rollout_is_main(target):
                return m.group(1)
    return None


def claude_session(pids: List[int]) -> Optional[Dict[str, Any]]:
    """Claude Code writes ~/.claude/sessions/<pid>.json with its session id and folder."""
    for pid in pids:
        meta = claude_ad.session_from_pid(pid)
        if meta and meta.get("sessionId"):
            return meta
    return None


def _argv_value(argv: List[str], flag: str) -> Optional[str]:
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return None


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def kind_of(t: Dict[str, Any]) -> Optional[str]:
    status = _dict(t.get("status"))
    fg = _dict(t.get("foreground"))
    labels = _dict(t.get("labels"))
    for value in (status.get("app"), t.get("agent"), fg.get("name"), labels.get(KIND_LABEL),
                  os.path.basename(str((fg.get("argv") or [""])[0])),
                  os.path.basename(str((t.get("argv") or [""])[0]))):
        if value and KIND.get(str(value)):
            return KIND[str(value)]
    return None


def as_agent(t: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A herdr-core terminal as an agent record, or None if no agent runs in it."""
    kind = kind_of(t)
    if not kind:
        return None
    labels = _dict(t.get("labels"))
    status = _dict(t.get("status"))
    fg = _dict(t.get("foreground"))
    live = t.get("state") == "live"
    cwd = fg.get("cwd") or t.get("cwd")
    session: Dict[str, Any] = {}
    if live:
        if kind == "claude":
            meta = claude_session(_pids(t))
            if meta:
                session = {"kind": "id", "value": meta["sessionId"]}
                cwd = meta.get("cwd") or cwd
        elif kind == "codex":
            sid = codex_session(_pids(t))
            if sid:
                session = {"kind": "id", "value": sid}
        elif kind == "pi":
            sid = _argv_value(list(fg.get("argv") or t.get("argv") or []), "--session-id")
            if sid:
                session = {"kind": "id", "value": sid}
    word = (status.get("state") or "unknown") if live else "exited"
    return {
        "name": t.get("name") or t.get("address"),
        "pane_id": t.get("address"),
        "agent": kind,
        "agent_status": word,
        "blocked": {"kind": status.get("kind"), "msg": status.get("msg")} if word == "blocked" else None,
        "status_msg": status.get("msg"),
        "workspace_id": labels.get(SPACE_LABEL),
        "tab_id": labels.get(TAB_LABEL),
        "where": labels.get("where"),
        "cwd": cwd,
        "pid": fg.get("pid") or t.get("pid"),
        "argv": fg.get("argv") or t.get("argv"),
        "parent": t.get("parent"),
        "turn": t.get("turn"),
        "agent_session": session,
        "owner": labels.get(OWNER_LABEL),
        "labels": labels,
        "state": t.get("state"),
    }


# -- the client ----------------------------------------------------------------------

class Client:
    """herdr-core operations supervisr needs, each one `hc` command."""

    def __init__(self, *, verbose: bool = False):
        self.verbose = verbose

    def _json(self, args: List[str], **kw: Any) -> Any:
        return hc_json(args, verbose=self.verbose, **kw)

    def version(self) -> str:
        return hc_text(["--version"], timeout=10).strip()

    def server_status(self) -> Dict[str, Any]:
        return self._json(["server", "status", "--json"], timeout=15)

    def terminals(self, *, all_: bool = False) -> List[Dict[str, Any]]:
        data = self._json(["ls", "--json"] + (["--all"] if all_ else []))
        return data.get("terminals", []) if isinstance(data, dict) else list(data or [])

    def terminal(self, target: str) -> Dict[str, Any]:
        return self._json(["get", "--json", target])

    def agents(self) -> List[Dict[str, Any]]:
        """Full records of the live terminals running an agent. `hc ls` gives only a
        summary per terminal (no labels or processes), so each agent is fetched again
        with `hc get`."""
        out = []
        for summary in self.terminals():
            if not KIND.get(str(summary.get("agent") or "")):
                continue
            try:
                agent = as_agent(self.terminal(summary["address"]))
            except HcError:
                continue  # it ended between the two calls
            if agent:
                out.append(agent)
        return out

    def snapshot(self) -> Dict[str, Any]:
        return {"agents": self.agents()}

    def agent_get(self, target: str) -> Dict[str, Any]:
        agent = as_agent(self.terminal(target))
        if not agent:
            raise HcError("agent_not_found", f"terminal {target} is not running Claude, Codex or Pi")
        return agent

    def agent_read(self, target: str, lines: int) -> Dict[str, Any]:
        text = hc_text(["read", target, "--lines", str(lines)], verbose=self.verbose)
        tail = text.rstrip("\n").splitlines()[-lines:] if lines else []
        return {"text": "\n".join(tail)}

    def _typing(self, args: List[str], **kw: Any) -> Any:
        """Typing calls, retried while hc refuses because the program's startup output
        has not settled yet."""
        deadline = time.time() + SETTLE_RETRY_S
        while True:
            try:
                return self._json(args, **kw)
            except HcError as e:
                if e.code == "unavailable" and "still starting" in e.message and time.time() < deadline:
                    time.sleep(1.0)
                    continue
                raise

    def send(self, target: str, text: str, *, wait: bool = False, timeout_s: Optional[float] = None,
             force: bool = False) -> Dict[str, Any]:
        """`hc send`: paste the text and press Enter. With wait, also wait for the turn
        this send started to end."""
        args = ["send", "--json"]
        if wait:
            args += ["--wait"] + (["--timeout", str(max(1, int(timeout_s)))] if timeout_s else [])
        if force:
            args.append("--force")
        call_timeout = (timeout_s + 30) if (wait and timeout_s) else (None if wait else 120)
        return self._typing(args + [target, "--", text], timeout=call_timeout)

    def keys(self, target: str, keys: List[str]) -> None:
        self._typing(["keys", "--json", target, "--"] + list(keys))

    def type_text(self, target: str, text: str) -> None:
        """Type text without pressing Enter: one key per character."""
        self.keys(target, ["space" if c == " " else c for c in text])

    def wait_stopped(self, target: str, timeout_s: Optional[float]) -> Dict[str, Any]:
        """`hc wait`: returns when the program stops working, in whatever state, or exits.
        Returns hc's result; `reason` is "timeout" if it was still working at the deadline."""
        deadline = time.time() + timeout_s if timeout_s else None
        while True:
            chunk = 180 if deadline is None else max(1, int(deadline - time.time()))
            res = self._json(["wait", "--json", target, "--timeout", str(chunk)], timeout=chunk + 30)
            if res.get("reason") != "timeout" or (deadline is not None and time.time() >= deadline - 1):
                return res

    def run(self, argv: List[str], *, cwd: str, name: str, labels: Dict[str, str],
            parent: Optional[str]) -> Dict[str, Any]:
        """Start an agent in a new terminal, in the background. With a parent it is that
        terminal's child (listed under it in the app) but keeps running if the parent
        ends. herdr-core never types notes about it into the parent (--no-notify)."""
        args = ["run", "--json", "--bg", "--no-notify", "--name", name, "--cwd", cwd]
        for k, v in labels.items():
            args += ["--label", f"{k}={v}"]
        args += ["--parent", parent, "--outlive-parent"] if parent else ["--no-parent"]
        return self._json(args + ["--", *argv], env_extra=RUN_OVERRIDE, timeout=120)

    def kill(self, target: str) -> None:
        self._json(["kill", "--json", target], timeout=30)

    def remove(self, target: str) -> None:
        self._json(["rm", "--json", target], timeout=30)

    def label(self, target: str, labels: Dict[str, str]) -> None:
        self._json(["label", "--json", target] + [f"{k}={v}" for k, v in labels.items()])

    def exec_sh(self, command: str) -> str:
        """Run a shell command with herdr-core's own environment, as its terminals get it."""
        return hc_text(["exec", "--", "sh", "-c", command], timeout=30, verbose=self.verbose)

    def events(self, *, idle_timeout: float = 60.0) -> Iterator[Dict[str, Any]]:
        """`hc events`: one dict per event ({type, terminal, data, seq}). Yields
        {"type": "timeout"} after idle_timeout seconds without one. Only reads."""
        proc = subprocess.Popen(["hc", "events", "--json"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, bufsize=1)
        try:
            assert proc.stdout is not None
            while True:
                ready, _, _ = select.select([proc.stdout], [], [], idle_timeout)
                if not ready:
                    yield {"type": "timeout"}
                    continue
                line = proc.stdout.readline()
                if not line:
                    return
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if msg.get("method") == "event":
                    yield msg.get("params") or {}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


# -- where the caller is, and which agents a command sees ------------------------------

class Context:
    """The caller's own herdr-core terminal and its app space.

    HC_TERMINAL_ID can be stale: a terminal server started from a herdr-core
    terminal (tmux, the Herdr terminal app) passes it on to everything it runs. So
    it is ignored when the process tree shows another terminal server nearer than
    herdr-core. A detached process whose tree ends without any server keeps it."""

    def __init__(self, client: Optional[Client] = None):
        self.where = where_mod.detect()
        self.pane_id: Optional[str] = (os.environ.get("HC_TERMINAL_ID")
                                       if self.where["system"] in {"core", "none"} else None)
        self.workspace_id: Optional[str] = None
        if self.pane_id and client is not None:
            try:
                labels = client.terminal(self.pane_id).get("labels") or {}
                self.workspace_id = labels.get(SPACE_LABEL)
            except HcError:
                pass

    def inside(self) -> bool:
        return bool(self.pane_id)


def is_mine(a: Dict[str, Any], me: Optional[str]) -> bool:
    """True if the terminal `me` started or adopted agent `a`, or is its parent."""
    return bool(me) and (a.get("owner") == me or a.get("parent") == me)


class Scope:
    """Which agents a command sees: a filter over herdr-core's terminals, never a registry.

    Default: agents in the caller's Herdr app space. A caller with no space sees the
    agents it owns (started or adopted) and its child terminals."""

    def __init__(self, ctx: Context, *, space: Optional[str] = None, owned: bool = False,
                 all_agents: bool = False, include_self: bool = False):
        self.ctx = ctx
        self.space = space
        self.owned = owned
        self.all = all_agents
        self.include_self = include_self

    def _mine(self, a: Dict[str, Any]) -> bool:
        return is_mine(a, self.ctx.pane_id)

    def describe(self) -> str:
        if self.all:
            base = "all agents"
        elif self.space:
            base = f"space {self.space}"
        elif self.ctx.workspace_id:
            base = f"my space {self.ctx.workspace_id} and agents I started or adopted"
        else:
            base = "agents I started or adopted"
        if self.owned and (self.all or self.space or self.ctx.workspace_id):
            base += " (mine only)"
        return base

    def select(self, snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
        """By default an agent is in scope if it is in the caller's space OR the caller
        started, adopted or parents it, wherever the app shows it."""
        me = self.ctx.pane_id
        if not (self.all or self.space or me):
            raise ScopeError("no scope: this is not running in a herdr-core terminal.\n"
                             "  pass --space <id>, or --all.")
        out = []
        for a in snapshot.get("agents", []):
            if not self.include_self and me and a.get("pane_id") == me:
                continue
            if self.space:
                if a.get("workspace_id") != self.space:
                    continue
            elif not self.all:
                in_my_space = bool(self.ctx.workspace_id) and a.get("workspace_id") == self.ctx.workspace_id
                if not (in_my_space or self._mine(a)):
                    continue
            if self.owned and not self._mine(a):
                continue
            out.append(a)
        return out


def agent_label(a: Dict[str, Any]) -> str:
    return a.get("name") or a.get("pane_id") or "?"


def wait_for(predicate, timeout_s: float, interval: float = 0.5):
    deadline = time.time() + timeout_s
    while True:
        value = predicate()
        if value:
            return value
        if time.time() >= deadline:
            return None
        time.sleep(interval)
