"""supervisr — the supervisor's command set, on herdr-core.

Every command a supervisor runs while supervising lives here. Observation reads
each worker's own session records through a cursor; control goes through the
`hc` command-line tool (see hc.py). supervisr adds what hc does not do: reading
session records, one-line summaries, notes, and starting or resuming agents with
the user's launch settings.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import sessions, state
from . import where as where_mod
from .adapters import SUPPORTED_KINDS, Source, adapter_for
from .hc import (KIND_LABEL, OWNER_LABEL, SPACE_LABEL, Client, Context, HcError, Scope, ScopeError,
                 agent_label, is_mine, stopped, wait_for)
from .names import next_name
from .render import (MAX_RENDERED_CHARS, RECENT_COUNT_DEFAULT, clip_overview, fmt_tokens, overview_page,
                     render_entries, render_overview)
from .resolve import ResolveError, resolve

SKILL_ROOT = Path(__file__).resolve().parent.parent.parent
SIDE_CAR = SKILL_ROOT / "scripts" / "claude-statusline-sidecar.py"
HC_WRAPPER = SKILL_ROOT / "scripts" / "hc"
KEY_NAMES = {"enter", "esc", "escape", "tab", "space", "up", "down", "left", "right", "backspace",
             "ctrl+c", "ctrl+d", "ctrl+u", "shift+tab", "y", "n"} | {str(d) for d in range(10)}
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")

# Launch defaults. Deliberate choices, visible in --help; override per dispatch.
DEFAULT_EFFORT = "xhigh"
DEFAULT_MODEL = {
    "claude": "claude-opus-5-5",
    "codex": "gpt-6.2-astra",
    "pi": "openai-codex/gpt-5.6-sol",   # reasoning level appended as :<effort>
}

# Startup dialogs supervisr answers itself, each a two-choice menu read from the screen:
# (the option to choose, the option it must never confirm by mistake, needs --trust-folder).
STARTUP_CHOICES = [
    ("Yes, I trust this folder", "No, exit", True),   # Claude: trust a folder
    ("Yes, add it", "No, exit", True),                # Claude: a resumed session in a folder it has not worked in
    # Claude's one-time offer to make auto mode the default; keep the user's bypass default.
    ("No, keep bypass permissions", "Yes, set auto mode as my default permission mode", False),
]

# Default age cutoff for `prune`, which only ever runs when a supervisor types it.
# Generous because a session can be resumed by id long after its terminal is gone.
PRUNE_AFTER_DAYS = 30


def eprint(*a: Any) -> None:
    print(*a, file=sys.stderr)


class Supervisr:
    def __init__(self, args: argparse.Namespace):
        for name, default in (("space", None), ("owned", False), ("all", False), ("include_self", False),
                              ("json", False), ("verbose", False)):
            if not hasattr(args, name):
                setattr(args, name, default)
        self.args = args
        self.client = Client(verbose=args.verbose)
        self.ctx = Context(self.client)
        self.scope = Scope(self.ctx, space=args.space, owned=args.owned, all_agents=args.all,
                           include_self=args.include_self)
        self.json = bool(args.json)

    # -- targets ---------------------------------------------------------------

    def agent(self, target: str) -> Dict[str, Any]:
        try:
            return self.client.agent_get(target)
        except HcError as e:
            if e.code in {"agent_not_found", "not_found"} or "no terminal" in e.message:
                raise SystemExit(f"error: no agent '{target}' in herdr-core (targets are agent names or terminal "
                                 f"addresses like t7; try `supervisr sweep --all`)")
            raise

    def source(self, agent: Dict[str, Any]) -> Source:
        return resolve(agent)

    def sid_of(self, agent: Dict[str, Any]) -> Optional[str]:
        """The agent's native session id, or None if it cannot be determined.

        State on disk is keyed by this, never by the agent's name, so anything
        that touches state must resolve it while the agent is still reachable.
        """
        try:
            return self.source(agent).sid
        except Exception:
            return (agent.get("agent_session") or {}).get("value") or None

    def target_source(self, target: str) -> Tuple[Dict[str, Any], Source]:
        agent = self.agent(target)
        try:
            return agent, self.source(agent)
        except ResolveError as e:
            raise SystemExit(f"error: {agent_label(agent)}: {e}")

    def my_id(self) -> str:
        return self.ctx.pane_id or "cli"

    # -- status line -------------------------------------------------------------

    def signals_for(self, agent: Dict[str, Any]) -> Dict[str, Any]:
        try:
            src = self.source(agent)
        except ResolveError as e:
            return {"resolve_error": e.reason, "resolve_message": str(e)}
        except Exception as e:  # noqa: BLE001
            return {"resolve_error": "error", "resolve_message": str(e)}
        sig = adapter_for(src.kind).status_signals(src)
        sig["sid"] = src.sid
        sig["path"] = str(src.path) if src.path else None
        return sig

    @staticmethod
    def verdict(agent: Dict[str, Any], sig: Dict[str, Any]) -> str:
        h = str(agent.get("agent_status") or "unknown")
        t = sig.get("turn", "unknown")
        age = sig.get("persisted_age_s", float("inf"))
        if h == "blocked":
            return "BLOCKED"
        if h == "error":
            return "ERROR"
        if h == "exited":
            return "exited"
        if h == "working":
            if t == "busy" and age > 600:
                return "stalled?"
            if t == "idle" and age > 120:
                return "working?"
            return "working"
        if h in {"idle", "done"}:
            if t == "busy" and age > 20:
                return "idle?"  # the session record expects a tool result the program does not report
            return "done" if h == "done" else "idle"
        return {"busy": "busy?", "idle": "idle?"}.get(t, "unknown")

    def status_record(self, agent: Dict[str, Any], sig: Dict[str, Any], *, with_latest: bool) -> Dict[str, Any]:
        rec = {
            "name": agent_label(agent), "kind": agent.get("agent"), "terminal": agent.get("pane_id"),
            "space": agent.get("workspace_id"), "status": agent.get("agent_status"),
        }
        if sig.get("resolve_error"):
            rec.update({"verdict": self.verdict(agent, {}), "observe": sig["resolve_error"],
                        "observe_message": sig.get("resolve_message")})
            if rec["verdict"] in {"BLOCKED", "ERROR"}:
                rec["blocked_on"] = self.blocked_evidence(agent)
            return rec
        rec.update({
            "verdict": self.verdict(agent, sig), "turn": sig.get("turn"), "unread": sig.get("unread_count"),
            "ctx_tokens": sig.get("context_input_tokens"), "ctx_window": sig.get("context_window_tokens"),
            "age_s": None if sig.get("persisted_age_s") == float("inf") else round(sig.get("persisted_age_s", 0), 1),
            "sid": sig.get("sid"), "model": sig.get("model"),
        })
        if with_latest:
            marker = sig.get("latest_marker")
            rec["latest"] = {"kind": marker[0], "text": marker[1]} if marker else None
            if rec["verdict"] in {"BLOCKED", "ERROR"}:
                rec["blocked_on"] = self.blocked_evidence(agent)
        return rec

    def blocked_evidence(self, agent: Dict[str, Any], *, full: bool = False) -> Optional[str]:
        """What the agent is blocked on: the program's own status message, and the
        bottom of its screen. Truncated for display; full=True (used to recognise
        startup dialogs) returns all of it."""
        msg = (agent.get("blocked") or {}).get("msg") or agent.get("status_msg") or ""
        try:
            screen = self.client.agent_read(agent.get("pane_id") or agent_label(agent), 30).get("text", "")
        except Exception:  # noqa: BLE001
            screen = ""
        if full:
            return f"{msg}\n{screen}".strip() or None
        if msg:
            text, _ = clip_overview(msg, 140, preserve_tail=True)
            return text
        lines = [l.strip() for l in screen.splitlines() if l.strip()]
        if not lines:
            return None
        text, _ = clip_overview(" · ".join(lines[-3:]), 140, preserve_tail=True)
        return text

    @staticmethod
    def fmt_line(rec: Dict[str, Any]) -> str:
        name = rec["name"]
        kind = rec.get("kind") or "?"
        if rec.get("observe"):
            line = (f"{name:<10} {kind:<8} {rec['verdict']:<9} no-session-record "
                    f"({rec['observe']}: {rec.get('observe_message', '')})")
            return line + (f" BLOCKED ON: {rec['blocked_on']}" if rec.get("blocked_on") else "")
        ctx = rec.get("ctx_tokens")
        win = rec.get("ctx_window")
        if ctx and win:
            ctx_s = f"ctx={fmt_tokens(ctx)}/{fmt_tokens(win)}({ctx / win * 100:.0f}%)"
        elif ctx:
            ctx_s = f"ctx={fmt_tokens(ctx)}/?"
        else:
            ctx_s = "ctx=?"
        age = rec.get("age_s")
        age_s = f"age={age / 60:.1f}m" if age is not None else "age=?"
        unread = rec.get("unread")
        parts = [f"{name:<10}", f"{kind:<8}", f"{rec['verdict']:<9}",
                 f"unread={unread if unread is not None else '?':<4}", f"{ctx_s:<18}", f"{age_s:<9}"]
        tail = ""
        if rec.get("blocked_on"):
            tail = f"BLOCKED ON: {rec['blocked_on']}"
        elif rec.get("latest"):
            text, _ = clip_overview(rec["latest"]["text"], 140, preserve_tail=True)
            prefix = "intent: " if rec["latest"]["kind"] == "intent" else ("user: " if rec["latest"]["kind"] == "user" else "")
            tail = prefix + text
        return " ".join(parts) + (" " + tail if tail else "")

    # -- commands: observe -------------------------------------------------------

    def live_sids(self, snapshot: Dict[str, Any]) -> List[str]:
        """Session ids of every agent herdr-core runs now, in every space.

        Pi's session is filed under the id resolution gives, which can differ from
        the raw value, so both are kept.
        """
        out = []
        for a in snapshot.get("agents") or []:
            raw = (a.get("agent_session") or {}).get("value")
            if raw:
                out.append(raw)
            sid = self.sid_of(a)
            if sid and sid != raw:
                out.append(sid)
        return out

    def cmd_prune(self) -> int:
        a = self.args
        snapshot = self.client.snapshot()
        removed = state.prune(self.live_sids(snapshot), days=a.days,
                              include_notes=a.notes, dry_run=a.dry_run)
        verb = "would remove" if a.dry_run else "removed"
        if not removed:
            print(f"nothing to prune: no state older than {a.days} days outside herdr-core's current agents")
            return 0
        for kind, keys in sorted(removed.items()):
            print(f"{verb} {len(keys)} {kind}:")
            for k in keys[:10]:
                print(f"  {k}")
            if len(keys) > 10:
                print(f"  … and {len(keys) - 10} more")
        if not a.notes:
            print("notes were not touched (add --notes to include them)")
        return 0

    def cmd_sweep(self) -> int:
        snapshot = self.client.snapshot()
        agents = self.scope.select(snapshot)
        if not agents:
            print(f"(no agents in scope: {self.scope.describe()})")
            return 0
        records = [self.status_record(a, self.signals_for(a), with_latest=True) for a in agents]
        if self.json:
            print(json.dumps(records, indent=1, ensure_ascii=False))
            return 0
        for rec in records:
            print(self.fmt_line(rec))
        attention = [r["name"] for r in records if r["verdict"] in {"BLOCKED", "ERROR", "done", "stalled?", "exited"} or
                     (r.get("unread") or 0) > 0]
        print(f"\nscope: {self.scope.describe()} · {len(records)} agents · attention: {', '.join(attention) or 'none'}")
        return 0

    def cmd_status(self) -> int:
        agent = self.agent(self.args.target)
        rec = self.status_record(agent, self.signals_for(agent), with_latest=True)
        print(json.dumps(rec, indent=1, ensure_ascii=False) if self.json else self.fmt_line(rec))
        return 0

    def cmd_watch(self) -> int:
        a = self.args
        agent, src = self.target_source(a.target)
        ad = adapter_for(src.kind)
        label = agent_label(agent)
        if a.count is not None and a.count <= 0:
            raise SystemExit("watch --count must be a positive integer")
        if a.reset:
            state.reset_cursor(src.sid)
        use_cursor = not a.full
        read_count = a.count if a.count is not None else (RECENT_COUNT_DEFAULT if a.reset else None)
        if a.full and a.count is None:
            read_count = sys.maxsize
        try:
            entries, new_cursor = ad.read_persisted(src, count=read_count, use_cursor=use_cursor)
        except ValueError as e:
            raise SystemExit(f"error: {label}: {e}")
        if not entries:
            print("(no new entries)")
            state.save_cursor(src.sid, new_cursor)
            return 0
        detailed = render_entries(entries)
        if len(detailed) <= MAX_RENDERED_CHARS or a.force:
            print(detailed)
            state.save_cursor(src.sid, new_cursor)
            if a.count is None and not a.reset:
                print(f"\nOBSERVATION COMPLETE — {len(entries)}/{len(entries)} unread entries shown; cursor advanced through all.")
            return 0
        page = overview_page(entries)
        complete = len(page) == len(entries)
        print(f"COMPACT OVERVIEW — detailed content shortened ({len(entries)} unread entries)\n")
        print(render_overview(page))
        if any(e.overview_was_truncated() for e in page):
            print(f"\nLines ending in … were shortened. Use `supervisr detail {label} <locator>` to inspect one entry.")
        cursor_to_save = new_cursor if complete else page[-1].cursor_after
        if cursor_to_save is None:
            raise SystemExit("internal error: overview page has no cursor boundary")
        state.save_cursor(src.sid, cursor_to_save)
        if complete:
            print(f"\nOBSERVATION COMPLETE — {len(page)}/{len(entries)} unread entries shown (compact); cursor advanced through all.")
        else:
            remaining = len(entries) - len(page)
            print(f"\n⚠ INCOMPLETE OBSERVATION — {len(page)}/{len(entries)} unread entries shown; {remaining} remain.")
            print(f"Cursor advanced through shown entries only. Run again: supervisr watch {label}")
            print("Repeat until OBSERVATION COMPLETE.")
            print(f"Intentional skip: supervisr watch {label} --reset --count <N> (discards unread remainder).")
        return 0

    def cmd_detail(self) -> int:
        a = self.args
        if a.raw != a.force:
            raise SystemExit("unbounded raw detail requires both --raw and --force")
        agent, src = self.target_source(a.target)
        ad = adapter_for(src.kind)
        try:
            if a.raw:
                print(json.dumps(ad.raw_detail(src, a.locator), indent=2, ensure_ascii=False))
                return 0
            rendered = ad.detail(src, a.locator)
        except ValueError as e:
            raise SystemExit(f"error: {e}")
        if len(rendered) <= MAX_RENDERED_CHARS:
            print(rendered)
        else:
            shown, _ = clip_overview(rendered, MAX_RENDERED_CHARS, preserve_tail=True)
            print(shown)
            print(f"\nDETAIL SHORTENED — original rendered content was {len(rendered)} characters.")
        return 0

    def cmd_recent(self) -> int:
        a = self.args
        if a.count <= 0:
            raise SystemExit("recent --count must be a positive integer")
        agent, src = self.target_source(a.target)
        ad = adapter_for(src.kind)
        entries, _ = ad.read_persisted(src, count=sys.maxsize, use_cursor=False)
        lines = [l for e in entries for l in e.overview]
        if a.kind == "messages":
            lines = [l for l in lines if l.kind in {"assistant", "user", "intent"}]
        elif a.kind == "tools":
            lines = [l for l in lines if l.kind in {"tool", "result"}]
        elif a.kind == "errors":
            pattern = re.compile(r"\b(error|failed|failure)\b|\bexit=[1-9]\d*", re.I)
            lines = [l for l in lines if pattern.search(l.text)]
        selected = lines[-a.count:]
        if not selected:
            print("(no matching recent entries)")
            return 0
        print("\n".join(l.render() for l in selected))
        if any(l.truncated for l in selected):
            print(f"\nLines ending in … were shortened. Use `supervisr detail {agent_label(agent)} <locator>` to inspect one entry.")
        print("\n(recent query did not move the watch cursor)")
        return 0

    def cmd_screen(self) -> int:
        a = self.args
        agent = self.agent(a.target)
        lines = max(1, min(a.lines, 120))
        text = self.client.agent_read(agent.get("pane_id") or a.target, lines).get("text", "").rstrip("\n")
        msg = agent.get("status_msg")
        print(f"screen {agent_label(agent)} · last {lines} lines · status={agent.get('agent_status')}"
              + (f" ({msg})" if msg else "") + " · liveness only — routine observation is `supervisr watch`")
        print("-" * 72)
        print(text)
        return 0

    # -- commands: act -------------------------------------------------------------

    def _read_message(self) -> str:
        a = self.args
        if a.message and a.file:
            raise SystemExit("send: pass either a positional message OR --file <path>, not both")
        if a.file:
            p = Path(a.file)
            if not p.exists():
                raise SystemExit(f"--file path does not exist: {p}")
            text = p.read_text(encoding="utf-8")
        else:
            text = a.message or ""
        if not text.strip():
            raise SystemExit("send: empty message")
        return text

    @staticmethod
    def is_compaction_command(text: str) -> bool:
        first = text.strip().splitlines()[0].strip() if text.strip() else ""
        return first == "/compact" or first.startswith("/compact ")

    def cmd_send(self) -> int:
        # `hc send` pastes the text and presses Enter, whatever the agent is doing
        # except blocked; an agent that is working takes the message as queued input.
        # With --wait it waits for the turn this message started, so an agent that was
        # idle before the message cannot end the wait early. supervisr adds the
        # refusal for blocked agents and the /compact caveat.
        a = self.args
        text = self._read_message()
        agent = self.agent(a.target)
        label = agent_label(agent)
        target = agent.get("pane_id") or a.target
        if agent.get("agent_status") == "blocked":
            print(f"{label} is BLOCKED at a dialog; refusing to type a prompt into it.\n"
                  f"  inspect: supervisr screen {label}\n  answer:  supervisr answer {label} <enter|esc|y|n|text>")
            return 3
        try:
            res = self.client.send(target, text, wait=a.wait, timeout_s=a.timeout)
        except HcError as e:
            if "blocked" in e.code or "blocked" in e.message:
                print(f"{label} is BLOCKED; nothing sent. `supervisr screen {label}` then `supervisr answer`.")
                return 3
            if e.code == "unavailable":
                print(f"{label} is not ready for input yet: {e.message}. Try again in a moment, "
                      f"or `supervisr screen {label}`.")
                return 5
            raise
        if res.get("started") is False or res.get("reason") == "not_started":
            print(f"{label}: the message went in but no turn started — it may be sitting unsubmitted. "
                  f"Inspect `supervisr screen {label}`.")
            return 4
        if a.wait and res.get("reason") == "timeout":
            print(f"sent {len(text)} chars to {label}; still working after {a.timeout:.0f}s")
            return 2
        print(f"sent {len(text)} chars to {label}{' and waited for that turn to end' if a.wait else ''}.")
        if self.is_compaction_command(text):
            print("\n!! COMPACTION SENT — its completion cannot be observed from the session record. !!\n"
                  "Compaction writes no persisted entry. Do NOT re-send /compact to find out whether it worked;\n"
                  "a second compaction can discard the context the first one just rebuilt. Send the\n"
                  "post-compaction orientation message now (it queues safely), and on the next heartbeat\n"
                  f"check `supervisr screen {label}` / `supervisr status {label}` for the reduced context figure.")
            return 0
        if a.wait:
            after = self.agent(target)
            print(self.fmt_line(self.status_record(after, self.signals_for(after), with_latest=True)))
        return 0

    def cmd_answer(self) -> int:
        a = self.args
        agent = self.agent(a.target)
        label = agent_label(agent)
        target = agent.get("pane_id") or a.target
        if agent.get("agent_status") != "blocked" and not a.force:
            print(f"{label} is not BLOCKED (status={agent.get('agent_status')}); `answer` is for dialogs. "
                  f"Use `supervisr send` for prompts, or --force.")
            return 3
        tokens = a.keys
        if all(t.lower() in KEY_NAMES for t in tokens):
            keys = ["esc" if t.lower() == "escape" else t.lower() for t in tokens]
            self.client.keys(target, keys)
            print(f"sent keys {keys} to {label}")
        else:
            text = " ".join(tokens)
            if a.no_enter:
                self.client.type_text(target, text)
            else:
                self.client.send(target, text, force=True)
            print(f"typed {len(text)} chars{'' if a.no_enter else ' + Enter'} into {label}")
        time.sleep(1.0)
        print(f"{label}: status={self.client.agent_get(target).get('agent_status')}")
        return 0

    def cmd_interrupt(self) -> int:
        agent = self.agent(self.args.target)
        target = agent.get("pane_id") or self.args.target
        keys = ["ctrl+c"] if self.args.hard else ["esc"]
        self.client.keys(target, keys)
        print(f"sent {keys} to {agent_label(agent)} (Escape cancels a running compaction — be sure none is in flight)")
        return 0

    # -- commands: wait / events ---------------------------------------------------

    def _scope_agents(self) -> List[Dict[str, Any]]:
        return self.scope.select(self.client.snapshot())

    def cmd_wait(self) -> int:
        """Return when an agent has stopped working: idle, done, blocked, error,
        exited — whichever. There is no option to wait for one particular state."""
        a = self.args
        if len(a.targets) == 1:
            agent = self.agent(a.targets[0])
            label = agent_label(agent)
            res = self.client.wait_stopped(agent.get("pane_id") or a.targets[0], a.timeout)
            if res.get("reason") == "timeout":
                print(f"TIMEOUT {label} still working")
                return 2
            try:
                after = self.client.agent_get(agent.get("pane_id") or a.targets[0])
            except HcError:
                print(f"EVENT {label} gone")
                return 0
            status = after.get("agent_status")
            print(f"EVENT {label} {'gone' if status == 'exited' else status}")
            return 0
        agents = [self.agent(t) for t in a.targets] if a.targets else self._scope_agents()
        if not agents:
            print(f"(no agents in scope: {self.scope.describe()})")
            return 1
        for ag in agents:
            if stopped(ag.get("agent_status")):
                print(f"EVENT {agent_label(ag)} {ag.get('agent_status')}")
                return 0
        return self._stream(agents, a.timeout, one_shot=True)

    def cmd_events(self) -> int:
        a = self.args
        agents = [self.agent(t) for t in a.targets] if a.targets else self._scope_agents()
        print(f"READY scope={self.scope.describe()} agents={','.join(agent_label(x) for x in agents) or '-'}", flush=True)
        return self._stream(agents, a.timeout, one_shot=False, rescope=not a.targets)

    @staticmethod
    def _event_status(ev: Dict[str, Any]) -> Optional[str]:
        data = ev.get("data") or {}
        status = data.get("status") if isinstance(data.get("status"), dict) else data
        return status.get("state") if isinstance(status, dict) else None

    def _stream(self, agents: List[Dict[str, Any]], timeout_s: Optional[float], *, one_shot: bool,
                rescope: bool = False) -> int:
        """Status changes from `hc events`, one line each. With one_shot, return at the
        first agent that stops working or goes away. Only reads; types nothing."""
        names = {ag["pane_id"]: agent_label(ag) for ag in agents}
        last = {ag["pane_id"]: ag.get("agent_status") for ag in agents}
        deadline = time.time() + timeout_s if timeout_s else None
        idle = 30.0 if deadline is None else max(1.0, min(30.0, deadline - time.time()))
        for ev in self.client.events(idle_timeout=idle):
            if deadline and time.time() >= deadline:
                print("TIMEOUT", flush=True)
                return 2
            et = ev.get("type")
            if et == "timeout":
                continue
            addr = ev.get("terminal")
            if addr not in names:
                if rescope and et in {"created", "status", "labels", "foreground"}:
                    try:
                        ag = self.client.agent_get(addr)
                    except (HcError, SystemExit):
                        continue
                    if self.scope.select({"agents": [ag]}):
                        names[addr] = agent_label(ag)
                        last[addr] = ag.get("agent_status")
                        print(f"EVENT {names[addr]} appeared {last[addr]}", flush=True)
                continue
            if et == "status":
                status = self._event_status(ev)
                if status is None or status == last.get(addr):
                    continue
                last[addr] = status
                print(f"EVENT {names[addr]} {status}", flush=True)
                if one_shot and stopped(status):
                    return 0
            elif et in {"finished", "removed", "lost"}:
                print(f"EVENT {names.pop(addr)} gone", flush=True)
                if one_shot:
                    return 0
                if not names and not rescope:
                    return 0
        print("(the event stream ended)")
        return 1

    # -- commands: lifecycle ---------------------------------------------------------

    def _launch_args(self, kind: str) -> List[str]:
        a = self.args
        extra = list(a.agent_args or [])
        model = a.model or DEFAULT_MODEL.get(kind)
        effort = a.effort or DEFAULT_EFFORT
        if kind == "claude":
            return ["--dangerously-skip-permissions", "--model", model, "--effort", effort] + extra
        if kind == "codex":
            # --no-daemon even though the config disables the daemon's auto-start: a daemon
            # someone else started would otherwise be joined, and commands would then run
            # with that daemon's environment instead of this terminal's.
            return ["--no-daemon", "--yolo", "-m", model, "-c", f"model_reasoning_effort={effort}"] + extra
        if kind == "pi":
            # pi encodes the reasoning level in the model string; an explicit --model with
            # its own :level wins over --effort.
            if ":" not in model:
                model = f"{model}:{effort}"
            return ["--model", model, "--session-id", f"{a.name}-{uuid.uuid4()}"] + extra
        raise SystemExit(f"unsupported kind: {kind}")

    def cmd_name(self) -> int:
        # Deliberately ignore scope: names are unique across herdr-core.
        name = next_name(lambda: (t.get("name") for t in self.client.terminals()))
        print(json.dumps({"name": name}) if self.json else name)
        return 0

    def _check_new_name(self, name: str) -> None:
        if not NAME_RE.match(name):
            raise SystemExit("name must match ^[a-z][a-z0-9_-]{0,31}$ and be unique among live terminals")
        if any(t.get("name") == name for t in self.client.terminals()):
            raise SystemExit(f"name '{name}' is already in use; request another with supervisr name")

    def cmd_dispatch(self) -> int:
        a = self.args
        self._check_new_name(a.name)
        kind = a.kind
        if kind not in SUPPORTED_KINDS:
            raise SystemExit(f"--kind must be one of {', '.join(SUPPORTED_KINDS)}")
        prompt = None
        if a.prompt or a.file:
            prompt = a.prompt or Path(a.file).read_text(encoding="utf-8")
        cwd = os.path.abspath(a.cwd) if a.cwd else os.getcwd()
        if a.worktree:
            cwd = self._make_worktree(a.worktree, a.base, a.worktree_root)
        argv = [kind] + self._launch_args(kind)
        return self._start(kind, argv, a.name, cwd, prompt=prompt)

    def cmd_resume(self) -> int:
        a = self.args
        sid = a.session
        facts = sessions.find(sid)
        if not facts:
            raise SystemExit(f"no Claude or Codex session {sid} found on disk")
        if facts["subagent"]:
            raise SystemExit(f"{sid} is a Codex sub-agent thread; resume its parent session instead")
        holder = sessions.in_use(facts, sid)
        if holder:
            raise SystemExit(f"session {sid} is still open in {holder}. End that process first: two "
                             f"processes writing one session corrupt it.")
        kind = facts["kind"]
        name = a.name or (state.load_session_cache(sid) or {}).get("last_name")
        if not name:
            raise SystemExit("pass --name: this session has no name on record")
        self._check_new_name(name)
        cwd = os.path.abspath(a.cwd) if a.cwd else facts.get("cwd")
        if not cwd or not Path(cwd).is_dir():
            raise SystemExit(f"the session's folder {cwd or '(unknown)'} does not exist; pass --cwd")
        model = a.model or facts.get("model")
        effort = a.effort or facts.get("effort")
        extra = list(a.agent_args or [])
        if kind == "claude":
            if not (model and effort):
                raise SystemExit("the session has no reply on record to take the model and effort from; "
                                 "pass --model and --effort")
            argv = ["claude", "--dangerously-skip-permissions", "--model", model, "--effort", effort,
                    *extra, "--resume", sid]
        else:
            argv = ["codex", "resume", "--no-daemon", "--yolo"]
            argv += (["-m", model] if model else []) + ([f"-c", f"model_reasoning_effort={effort}"] if effort else [])
            argv += [*extra, sid]
        print(f"resuming {kind} session {sid} ({facts['path']})")
        prompt = a.prompt or (Path(a.file).read_text(encoding="utf-8") if a.file else None)
        return self._start(kind, argv, name, cwd, prompt=prompt, expect_session=sid)

    def _space_of(self, address: str, depth: int = 0) -> Optional[str]:
        """The Herdr app space this terminal is in: its own space label, or the nearest
        ancestor's. None if neither it nor any ancestor has one."""
        try:
            t = self.client.terminal(address)
        except HcError:
            return None
        space = (t.get("labels") or {}).get(SPACE_LABEL)
        if space:
            return space
        return self._space_of(t["parent"], depth + 1) if t.get("parent") and depth < 8 else None

    def _placement(self, kind: str, name: str) -> Tuple[Optional[str], Dict[str, str]]:
        """Parent and labels for a new agent. Every agent gets a space label, so the
        Herdr app opens it as a tab in that space. A child also shows under its parent
        in the app's agents list; a child with no space label is listed there only, with
        no tab, until someone clicks it and picks a place for it.

        Normally the agent is the caller's child and goes in the caller's space. --parent T
        makes it T's child and T's worker (moving a supervisor's workers), in T's space;
        --no-parent makes it nobody's (starting a supervisor), in the caller's space.
        --space ID overrides the space in every case."""
        a = self.args
        if getattr(a, "no_parent", False):
            parent, owner = None, None
        elif getattr(a, "parent", None):
            try:
                parent = owner = self.client.terminal(a.parent)["address"]  # a name becomes its address
            except HcError as e:
                raise SystemExit(f"--parent {a.parent}: {e.message}")
        else:
            parent, owner = self.ctx.pane_id, (self.ctx.pane_id or None)
        labels = {KIND_LABEL: kind}
        if owner:
            labels[OWNER_LABEL] = owner
        space = a.space or (self._space_of(parent) if parent else self.ctx.workspace_id)
        if not space:
            where = f"its parent {parent} is in no Herdr app space" if parent else "there is no parent and no space"
            raise SystemExit(f"refusing to start '{name}': {where}, so the Herdr app would not give it a tab. "
                             f"Pass --space <id> (an id the app has not seen, `sp` plus 32 hex digits, "
                             f"makes a new space).")
        labels[SPACE_LABEL] = space
        return parent, labels

    def _start(self, kind: str, argv: List[str], name: str, cwd: str, *, prompt: Optional[str],
               expect_session: Optional[str] = None) -> int:
        """Start an agent in a new herdr-core terminal and wait until it can take input.

        It becomes this terminal's child, so the app lists it under this one and opens
        it as a tab in this terminal's space, but it keeps running if this one ends; herdr-core types nothing about it into this
        terminal. It is labelled with its owner, so `--owned` scope and `adopt` work."""
        a = self.args
        parent, labels = self._placement(kind, name)
        print(f"starting {kind} as '{name}' in {cwd}: {shlex.join(argv)}")
        try:
            t = self.client.run(argv, cwd=cwd, name=name, labels=labels, parent=parent)
        except HcError as e:
            raise SystemExit(f"agent start failed: {e}")
        addr = t.get("address") or name
        print(f"started: {name} terminal={addr}"
              + (f" (child of {parent}, keeps running if {parent} ends)" if parent else ""))
        agent = self._await_ready(name, addr, a.start_timeout, trust_folder=a.trust_folder)
        if agent is None:
            return 3
        if prompt:
            self.args.target = name
            self.args.message = prompt
            self.args.file = None
            rc = self.cmd_send()
            if rc in (3, 4, 5):
                return rc
        sid = wait_for(lambda: (self.client.agent_get(addr).get("agent_session") or {}).get("value"), 5.0, 0.5)
        if expect_session and kind == "claude" and sid != expect_session:
            print(f"WARNING: {name} runs session {sid or '(unknown)'}, expected {expect_session}")
            return 1
        print(f"session: {sid or 'not known yet (Codex opens its session file at the first prompt)'}")
        print(f"next: supervisr sweep · supervisr watch {name}")
        return 0

    @staticmethod
    def _menu_selection(text: str, want: str, other: str) -> Optional[Tuple[int, int]]:
        """For a two-choice menu showing exactly `want` and `other`, the row of `want` and
        the selected row; None if the screen does not show that menu with one selection."""
        text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
        options = []
        for line in text.splitlines():
            match = re.fullmatch(r"\s*([❯>›])?\s*(?:[12][.)]\s*)?(" + re.escape(want) + "|" + re.escape(other)
                                 + r")\s*", line, re.IGNORECASE)
            if match:
                options.append((match.group(2).lower(), bool(match.group(1))))
        if len(options) != 2 or {label for label, _ in options} != {want.lower(), other.lower()}:
            return None
        selected = [i for i, (_, marked) in enumerate(options) if marked]
        if len(selected) != 1:
            return None
        return next(i for i, (label, _) in enumerate(options) if label == want.lower()), selected[0]

    @classmethod
    def _startup_dialog(cls, text: str) -> Optional[Tuple[str, str, str, bool]]:
        """The known startup dialog on this screen, if any: (kind, want, other, needs --trust-folder)."""
        for want, other, needs_trust in STARTUP_CHOICES:
            if cls._menu_selection(text, want, other):
                return ("choice", want, other, needs_trust)
        if "Update available" in text and "Update now" in text and "Skip" in text:
            return ("codex-update", "", "", False)
        return None

    def _choose(self, pane_id: str, want: str, other: str) -> bool:
        """Select `want` and press Enter — Enter only once the screen shows `want` selected,
        so a dropped or late key can never confirm `other`. Agents ignore keys for a moment
        after drawing a menu, so a key that did not move the selection is pressed again."""
        def read() -> Optional[Tuple[int, int]]:
            return self._menu_selection(self.client.agent_read(pane_id, 60).get("text", ""), want, other)

        def on_want() -> Optional[Tuple[int, int]]:
            sel = read()
            return sel if sel and sel[0] == sel[1] else None

        selection = wait_for(read, 5.0, 0.5)
        for _ in range(3):
            if selection is None:
                return False
            target, selected = selection
            if target == selected:
                self.client.keys(pane_id, ["enter"])
                return True
            self.client.keys(pane_id, ["down" if target > selected else "up"])
            selection = wait_for(on_want, 3.0, 0.3) or read()
        return False

    def _await_ready(self, name: str, pane_id: str, timeout_s: float, *, trust_folder: bool) -> Optional[Dict[str, Any]]:
        """Wait until the new agent can take input, answering the startup dialogs supervisr
        knows (STARTUP_CHOICES, and Codex's update offer, which is always skipped). Claude
        and Codex report some of these as blocked and some not at all, so the screen is read
        whenever the agent is not working and not ready."""
        deadline = time.time() + timeout_s
        answered = 0
        while time.time() < deadline:
            agent = self.client.agent_get(pane_id)
            status = agent.get("agent_status")
            if status == "exited":
                print(f"{name}: the program ended during startup; see `hc read {pane_id}`")
                return None
            if status in {"idle", "done"}:
                return agent
            if status == "working":
                self.client.wait_stopped(pane_id, max(1, min(10, deadline - time.time())))
                continue
            dialog = self._startup_dialog(self.client.agent_read(pane_id, 60).get("text", ""))
            if dialog is None:
                if status in {"blocked", "error"}:
                    print(f"{name}: {status.upper()} at startup — "
                          f"{self.blocked_evidence(agent) or 'see supervisr screen ' + name}")
                    return None
                time.sleep(1.0)  # not reporting yet: still drawing its first screen
                continue
            if answered >= 6:
                break
            answered += 1
            kind, want, other, needs_trust = dialog
            if kind == "codex-update":
                print(f"{name}: skipping Codex's update offer (starting an agent never installs anything)")
                self.client.keys(pane_id, ["esc"])
            elif needs_trust and not trust_folder:
                print(f"{name}: BLOCKED on a folder-trust dialog for this folder.\n"
                      f"  select the affirmative option before Enter, or pass --trust-folder.\n"
                      f"  inspect: supervisr screen {name}")
                return None
            else:
                print(f"{name}: answering \"{want}\"" + (" (--trust-folder)" if needs_trust else ""))
                if not self._choose(pane_id, want, other):
                    print(f"{name}: could not verify that \"{want}\" was selected; nothing confirmed. "
                          f"Inspect with `supervisr screen {name}`")
                    return None
            time.sleep(1.0)
        print(f"{name}: not ready after {timeout_s:.0f}s; inspect with `supervisr screen {name}`")
        return None

    def _make_worktree(self, branch: str, base: Optional[str], root: Optional[str]) -> str:
        # Follows the herdr-start-worktree conventions: dir at
        # <repo_parent>/wt/<repo>/<task-slug>, branch thopter/<task-slug>, and a
        # NEW branch bases off the remote default (origin/<default>) after a
        # fetch — so the task starts from the latest published state, not stale
        # local HEAD. The dir is the task slug (a leading thopter/ is stripped),
        # not the full branch slug.
        repo = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if repo.returncode != 0:
            raise SystemExit("--worktree requires running inside the git repo the worktree should belong to")
        repo_root = repo.stdout.strip()
        root_dir = Path(root or (Path(repo_root).parent / "wt" / Path(repo_root).name))
        task_slug = re.sub(r"^thopter/", "", branch).replace("/", "-")
        path = root_dir / task_slug
        if path.exists():
            print(f"worktree exists: {path}")
            return str(path)
        root_dir.mkdir(parents=True, exist_ok=True)
        exists = subprocess.run(["git", "-C", repo_root, "rev-parse", "--verify", "--quiet", branch],
                                capture_output=True).returncode == 0
        if exists:
            cmd = ["git", "-C", repo_root, "worktree", "add", str(path), branch]
        else:
            if base is None:
                subprocess.run(["git", "-C", repo_root, "fetch", "--all", "--prune"],
                               capture_output=True, text=True)
                base = self._remote_default_ref(repo_root)
            cmd = ["git", "-C", repo_root, "worktree", "add", "-b", branch, str(path), base]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"git worktree add failed: {r.stderr.strip()}")
        print(f"worktree: {path} (branch {branch} {'reused' if exists else 'new, off ' + base})")
        return str(path)

    @staticmethod
    def _remote_default_ref(repo_root: str) -> str:
        # origin/HEAD → origin/<default>; fall back to origin/main then HEAD.
        r = subprocess.run(["git", "-C", repo_root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"],
                           capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().replace("refs/remotes/", "", 1)
        for cand in ("origin/main", "origin/master"):
            if subprocess.run(["git", "-C", repo_root, "rev-parse", "--verify", "--quiet", cand],
                              capture_output=True).returncode == 0:
                return cand
        return "HEAD"

    def _stamp_owner(self, pane_id: str) -> None:
        try:
            self.client.label(pane_id, {OWNER_LABEL: self.my_id()})
        except HcError as e:
            eprint(f"warn: could not label the owner: {e}")

    def cmd_adopt(self) -> int:
        a = self.args
        agent, src = self.target_source(a.target)
        ad = adapter_for(src.kind)
        if a.count:
            entries, new_cursor = ad.read_persisted(src, count=sys.maxsize, use_cursor=False)
            keep = entries[-a.count:]
            before = entries[:-a.count] if a.count < len(entries) else []
            cursor = before[-1].cursor_after if before else None
            if cursor:
                state.save_cursor(src.sid, cursor)
            else:
                state.reset_cursor(src.sid)
            print(f"adopted {agent_label(agent)} ({src.kind}, session {src.sid}); {len(keep)} entries left unread")
        else:
            state.save_cursor(src.sid, ad.tail_cursor(src))
            print(f"adopted {agent_label(agent)} ({src.kind}, session {src.sid}); cursor at current tail")
        if agent.get("pane_id"):
            self._stamp_owner(agent["pane_id"])
        return 0

    def refuse_self(self, agent: Dict[str, Any], pane_id: Optional[str]) -> None:
        """Refuse to end the terminal this command is running in.

        Both forms defeat themselves. `--close` ends the terminal the supervisor lives
        in, killing this process mid-command — so a `--forget` in the same call never
        reaches its delete, and the supervisor is gone either way. Without `--close`
        the ctrl+c lands on the command sending it.
        """
        if not pane_id or pane_id != self.ctx.pane_id or getattr(self.args, "yes_really", False):
            return
        why = ("ending it kills the process running this command, so a --forget in the same "
               "call never reaches its delete"
               if getattr(self.args, "close", False)
               else "the ctrl+c would land on the command sending it")
        raise SystemExit(f"error: {agent_label(agent)} is this terminal ({pane_id}) — refusing: {why}. "
                         f"Pass --yes-really to do it anyway.")

    def refuse_others(self, agent: Dict[str, Any]) -> None:
        """Refuse to stop or forget a live agent this supervisor didn't start or adopt.

        Names are unique only among live terminals, so a name you gave a worker that is
        gone can now belong to another supervisor's worker, and every supervisor files
        its state in the same place. `forget` would delete that supervisor's notes, which
        nothing can rebuild, and `stop` would end its worker. `adopt` an agent to take
        it over.
        """
        if is_mine(agent, self.ctx.pane_id) or getattr(self.args, "yes_really", False):
            return
        holder = agent.get("owner") or agent.get("parent")
        whose = f"belongs to the supervisor in {holder}" if holder else "isn't one you started or adopted"
        raise SystemExit(f"error: {agent_label(agent)} is a live agent that {whose}. "
                         f"`supervisr adopt` it first to take it over, or pass --yes-really to do it anyway.")

    def live_agent_by_sid(self, sid: str) -> Optional[Dict[str, Any]]:
        """The live agent whose session is `sid`, if a terminal still runs it."""
        try:
            agents = self.client.agents()
        except HcError:
            return None
        return next((a for a in agents if self.sid_of(a) == sid), None)

    def cmd_stop(self) -> int:
        a = self.args
        agent = self.agent(a.target)
        label = agent_label(agent)
        pane_id = agent.get("pane_id")
        self.refuse_self(agent, pane_id)
        self.refuse_others(agent)
        # Resolve the session id up front: once the terminal is gone, nothing maps
        # `label` to the id its state is filed under.
        sid = self.sid_of(agent)
        if a.close:
            self.client.kill(pane_id)
            try:
                self.client.remove(pane_id)
            except HcError:
                pass
            print(f"ended and removed terminal {pane_id} ({label})")
        else:
            self.client.keys(pane_id, ["ctrl+c"])
            time.sleep(0.4)
            self.client.keys(pane_id, ["ctrl+c"])
            print(f"sent ctrl+c ×2 to {label}; verify with `supervisr status {label}` "
                  f"(use --close to end the terminal)")
        if a.forget:
            if not sid:
                print(f"--forget: no session id for {label}; cursor and notes left in place")
                return 1
            removed = state.forget(sid)
            print(f"forgot {sid}: removed {', '.join(removed) or 'nothing'}")
        elif a.close:
            if sid:
                print(f"cursor and notes kept — `supervisr forget {sid}` to drop them, "
                      f"or `supervisr resume {sid}` to bring the agent back")
            else:
                print("cursor and notes kept (no session id resolved, so nothing is filed under this agent)")
        return 0

    def cmd_forget(self) -> int:
        t = self.args.target
        try:
            agent = self.client.agent_get(t)
        except HcError:
            # Not a live name or address: it may still be the session id of a live agent.
            agent = self.live_agent_by_sid(t)
        if agent is not None:
            self.refuse_others(agent)
        # A live agent resolves to its session id; otherwise the argument is taken
        # to be a session id already, which is how state files are named.
        sid = (self.sid_of(agent) if agent is not None else None) or t
        removed = state.forget(sid)
        if removed:
            print(f"forgot {sid}: removed {', '.join(removed)}")
            return 0
        if agent is not None:
            print(f"nothing to forget for {agent_label(agent)} (session {sid}): "
                  f"no cursor, notes, or cache stored.")
            return 0
        print(f"nothing to forget: no agent named '{t}' in herdr-core, and no state filed under "
              f"'{t}' in {state.STATE_ROOT}.")
        candidates = state.sessions_named(t)
        if candidates:
            print(f"state is keyed by session id, not agent name. {len(candidates)} past "
                  f"session{'' if len(candidates) == 1 else 's'} last went by '{t}':")
            for rec in candidates[:5]:
                print(f"  {rec['sid']}  kind={rec.get('kind', '?')} "
                      f"terminal={rec.get('last_pane_id', '?')} seen={rec.get('updated_at', '?')}")
            print(f"pass the id you mean: `supervisr forget {candidates[0]['sid']}`")
        else:
            print(f"state is keyed by session id, not agent name. No cached session ever went by "
                  f"'{t}' either — check `ls {state.SESSIONS_DIR}`.")
        return 1

    # -- commands: notes ---------------------------------------------------------------

    def cmd_note(self) -> int:
        agent, src = self.target_source(self.args.target)
        p = state.append_note(src.sid, agent_label(agent), self.args.text, self.args.tag)
        print(f"noted → {p}")
        return 0

    def cmd_notes(self) -> int:
        agent, src = self.target_source(self.args.target)
        p = state.notes_path(src.sid)
        print(p.read_text(encoding="utf-8") if p.exists() else f"(no notes for {agent_label(agent)})")
        return 0

    # -- commands: setup / doctor ---------------------------------------------------------

    def cmd_doctor(self) -> int:
        ok = True

        def line(status: str, text: str) -> None:
            nonlocal ok
            ok = ok and status != "FAIL"
            print(f"  [{status}] {text}")

        print("herdr-core")
        try:
            version = self.client.version()
            snap = self.client.snapshot()
            line("ok", f"reachable through hc ({version})")
        except Exception as e:  # noqa: BLE001
            line("FAIL", f"herdr-core not reachable through hc: {e}")
            return 1
        for text in where_mod.describe(self.ctx.where).splitlines():
            line("ok" if self.ctx.where["system"] == "core" else "warn", text)
        if self.ctx.inside():
            line("ok", f"this is terminal {self.ctx.pane_id}; space={self.ctx.workspace_id or '-'}")
        else:
            line("warn", "not inside a herdr-core terminal: default scope needs --space or --all, "
                         "and dispatched agents get no parent")
        cfg = Path.home() / ".config" / "herdr-core" / "config.toml"
        notes_off = cfg.exists() and re.search(r"(?m)^\s*notes\s*=\s*false\b", cfg.read_text())
        line("ok" if notes_off else "warn",
             "notes = false: herdr-core types nothing into an agent on its own" if notes_off else
             f"notes are on in {cfg}: herdr-core types a note into a parent terminal when a child blocks or "
             f"exits — set `notes = false` (see the toolbringer skill)")
        found_hc = shutil.which("hc") or ""
        line("ok" if Path(found_hc).resolve() == HC_WRAPPER.resolve() else "warn",
             f"hc on PATH is this skill's wrapper ({found_hc})" if Path(found_hc).resolve() == HC_WRAPPER.resolve()
             else f"hc on PATH is {found_hc or 'missing'}, not this skill's wrapper {HC_WRAPPER}: "
                  f"`hc run claude` would not be refused (see the toolbringer skill)")
        try:
            out = self.client.exec_sh("for p in claude codex; do printf '%s ' \"$p\"; command -v \"$p\" || echo MISSING; done")
            for row in out.strip().splitlines():
                prog, _, where = row.partition(" ")
                line("ok" if where and where != "MISSING" else "warn",
                     f"{prog} in herdr-core's environment: {where or 'MISSING'}")
        except HcError as e:
            line("warn", f"could not check herdr-core's PATH: {e}")

        print("claude context window (statusline sidecar)")
        settings = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
        try:
            cmd = (json.loads(settings.read_text()).get("statusLine") or {}).get("command", "")
        except Exception:
            cmd = ""
        if str(SIDE_CAR) in cmd:
            line("ok", f"sidecar installed ({settings})")
            chain = state.load_sidecar_config().get("statusline_chain")
            if chain:
                probe = json.dumps({"session_id": "", "model": {"display_name": "probe"},
                                    "context_window": {"context_window_size": 1000, "used_percentage": 0,
                                                       "total_input_tokens": 0}})
                try:
                    r = subprocess.run(chain, shell=True, input=probe, capture_output=True, text=True, timeout=5)
                    chain_ok = r.returncode == 0 and bool(r.stdout.strip())
                except Exception:
                    chain_ok = False
                if chain_ok:
                    line("ok", f"chained statusline works: {chain}")
                else:
                    line("warn", f"chained statusline is broken: {chain}\n"
                                 f"      the sidecar shows its default line instead; re-run toolbringer's status line "
                                 f"step, or fix `statusline_chain` in {state.SIDECAR_CONFIG_PATH}")
        else:
            line("warn", "sidecar not installed → `supervisr setup statusline` (Claude ctx% will show as ?)")

        print(f"state: {state.STATE_ROOT}")
        summary = state.state_summary()
        stale = state.prune(self.live_sids(snap), days=PRUNE_AFTER_DAYS, dry_run=True)
        counts = ", ".join(f"{v} {k}" for k, v in sorted(summary.items()) if v)
        line("info", f"{counts or 'empty'}")
        if stale:
            line("info", f"{sum(len(v) for v in stale.values())} files are prunable "
                         f"(sessions not running in herdr-core, untouched for {PRUNE_AFTER_DAYS}+ days) — "
                         f"`supervisr prune --dry-run` to see them; nothing is removed unless you say so")
        try:
            agents = self.scope.select(snap)
            print(f"agents in scope ({self.scope.describe()})")
        except ScopeError:
            agents = []
            print("agents in scope: none (no scope outside a herdr-core terminal; pass --space or --all)")
        if not agents:
            line("info", "none")
        for a in agents:
            try:
                src = self.source(a)
                line("ok", f"{agent_label(a)} {a.get('agent')} → {src.path or src.sid}")
            except ResolveError as e:
                line("warn", f"{agent_label(a)} {a.get('agent')}: {e.reason}: {e}")
            except Exception as e:  # noqa: BLE001
                line("warn", f"{agent_label(a)}: {e}")
        return 0 if ok else 1

    def cmd_setup(self) -> int:
        a = self.args
        if a.what == "statusline":
            return self._setup_statusline(uninstall=a.uninstall, force=a.force)
        raise SystemExit("setup: unknown target (try: statusline)")

    def _setup_statusline(self, *, uninstall: bool, force: bool) -> int:
        settings = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
        data = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
        current = data.get("statusLine") or {}
        cfg = state.load_sidecar_config()
        sidecar_cmd = f"python3 {shlex.quote(str(SIDE_CAR))}"
        if uninstall:
            if str(SIDE_CAR) not in str(current.get("command", "")):
                print("sidecar is not installed; nothing to do")
                return 0
            chain = cfg.pop("statusline_chain", None)
            if chain:
                data["statusLine"] = {"type": "command", "command": chain}
            else:
                data.pop("statusLine", None)
            settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            state.save_sidecar_config(cfg)
            print(f"restored statusLine to {chain or '(none)'}")
            return 0
        if str(SIDE_CAR) in str(current.get("command", "")) and not force:
            print("sidecar already installed")
            return 0
        if current.get("command") and str(SIDE_CAR) not in current["command"]:
            cfg["statusline_chain"] = current["command"]
            print(f"chaining existing statusline: {current['command']}")
        state.ensure_dirs()
        state.save_sidecar_config(cfg)
        backup = settings.with_name(f"settings.json.pre-supervisr-{int(time.time())}")
        if settings.exists():
            backup.write_text(settings.read_text(encoding="utf-8"), encoding="utf-8")
        data["statusLine"] = {"type": "command", "command": sidecar_cmd}
        settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"installed sidecar statusline → {settings} (backup {backup.name})\n"
              f"  writes {state.CLAUDE_CTX_DIR}/<session-id>.json on every refresh; new Claude sessions pick it up")
        return 0

# -- argparse ----------------------------------------------------------------------

def _parent_options(s: argparse.ArgumentParser) -> None:
    g = s.add_mutually_exclusive_group()
    g.add_argument("--parent", metavar="TERMINAL",
                   help="make it this terminal's child and worker instead of the caller's")
    g.add_argument("--no-parent", action="store_true",
                   help="make it nobody's child or worker (for a supervisor)")


def build_parser() -> argparse.ArgumentParser:
    # Shared flags are accepted before or after the subcommand. SUPPRESS keeps the
    # subparser copy from overwriting a value given at the top level.
    S = argparse.SUPPRESS
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("scope")
    g.add_argument("--space", default=S, help="agents in this Herdr app space (default: the caller's)")
    g.add_argument("--owned", action="store_true", default=S, help="only agents this supervisor started or adopted")
    g.add_argument("--all", action="store_true", default=S, help="every agent herdr-core runs")
    g.add_argument("--include-self", action="store_true", default=S, help="do not exclude the calling terminal")
    common.add_argument("--json", action="store_true", default=S, help="machine-readable output where supported")
    common.add_argument("--verbose", action="store_true", default=S, help="print the hc commands run, to stderr")

    p = argparse.ArgumentParser(prog="supervisr", description="agent supervision on herdr-core", parents=[common])
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, help_: str, **kw):
        return sub.add_parser(name, help=help_, parents=[common], **kw)

    add("sweep", "one line per agent in scope; never moves cursors")
    s = add("status", "one line for one agent"); s.add_argument("target")
    s = add("watch", "new session-record entries since the cursor; advances it")
    s.add_argument("target"); s.add_argument("--count", type=int); s.add_argument("--reset", action="store_true")
    s.add_argument("--full", action="store_true"); s.add_argument("--force", action="store_true")
    s = add("detail", "bounded detail for one entry or child locator")
    s.add_argument("target"); s.add_argument("locator"); s.add_argument("--raw", action="store_true"); s.add_argument("--force", action="store_true")
    s = add("recent", "non-mutating tail query")
    s.add_argument("target"); s.add_argument("--kind", choices=["all", "messages", "tools", "errors"], default="all")
    s.add_argument("--count", type=int, default=RECENT_COUNT_DEFAULT)
    s = add("screen", "bounded live screen read (for blocked dialogs; not routine observation)")
    s.add_argument("target"); s.add_argument("--lines", type=int, default=40)

    s = add("send", "send a message to an agent (paste + Enter); refuses blocked agents")
    s.add_argument("target"); s.add_argument("message", nargs="?"); s.add_argument("--file")
    s.add_argument("--wait", action="store_true", help="then wait for the turn this message started to end")
    s.add_argument("--timeout", type=float, default=600.0, help="seconds for --wait")
    s = add("answer", "answer a blocked dialog: keys (enter, esc, y, n, 1..9, up, down, tab) or free text")
    s.add_argument("target"); s.add_argument("keys", nargs="+"); s.add_argument("--no-enter", action="store_true")
    s.add_argument("--force", action="store_true", help="send even if the agent does not report blocked")
    s = add("interrupt", "send Escape (or --hard ctrl+c) to an agent"); s.add_argument("target"); s.add_argument("--hard", action="store_true")

    s = add("wait", "return when an agent has stopped working (idle, done, blocked, error or exited — any of them)")
    s.add_argument("targets", nargs="*"); s.add_argument("--timeout", type=float, help="seconds (default: none)")
    s = add("events", "stream one line per status change in scope (for a background monitor)")
    s.add_argument("targets", nargs="*"); s.add_argument("--timeout", type=float)

    add("name", "suggest an unused first name and advance the shared pointer (not a reservation)")
    s = add("dispatch", "start an agent in a new herdr-core terminal with the launch defaults; optionally send the first prompt")
    s.add_argument("name"); s.add_argument("--kind", required=True, choices=list(SUPPORTED_KINDS))
    s.add_argument("--model", help=f"default per kind: {DEFAULT_MODEL}")
    s.add_argument("--effort", help=f"default {DEFAULT_EFFORT} · claude --effort · codex model_reasoning_effort · pi :<level> model suffix")
    s.add_argument("--cwd"); s.add_argument("--worktree", metavar="BRANCH", help="git worktree add (under <repo>/../wt/<repo>/ by default)")
    s.add_argument("--base", help="base ref for a new --worktree branch"); s.add_argument("--worktree-root")
    s.add_argument("--prompt"); s.add_argument("--file"); s.add_argument("--wait", action="store_true")
    s.add_argument("--trust-folder", action="store_true", help="accept a folder-trust dialog for a new folder")
    s.add_argument("--timeout", type=float, default=600.0); s.add_argument("--start-timeout", type=float, default=60.0)
    s.set_defaults(agent_args=[])  # extra native agent flags go after --, split off in main()
    _parent_options(s)
    s = add("resume", "resume a saved Claude or Codex session in a new herdr-core terminal, with the launch defaults")
    s.add_argument("session", help="the session id")
    s.add_argument("--name", help="terminal name (default: the name it last had under supervisr)")
    s.add_argument("--cwd", help="default: the folder the session ran in")
    s.add_argument("--model", help="default: the model its last reply used")
    s.add_argument("--effort", help="default: the effort its last reply used")
    s.add_argument("--prompt"); s.add_argument("--file"); s.add_argument("--wait", action="store_true")
    s.add_argument("--trust-folder", action="store_true", help="accept a folder-trust dialog")
    s.add_argument("--timeout", type=float, default=600.0); s.add_argument("--start-timeout", type=float, default=60.0)
    s.set_defaults(agent_args=[])  # extra native agent flags go after --, split off in main()
    _parent_options(s)
    s = add("adopt", "take over an existing agent: cursor at tail (or --count N unread) + owner label")
    s.add_argument("target"); s.add_argument("--count", type=int)
    s = add("stop", "ctrl+c ×2, or --close to end and remove the terminal"); s.add_argument("target")
    s.add_argument("--close", action="store_true")
    s.add_argument("--forget", action="store_true",
                   help="also drop this agent's cursor, notes, and cache (resolved before the terminal ends)")
    s.add_argument("--yes-really", action="store_true",
                   help="allow targeting the terminal this command runs in, which ends the session, "
                        "or a live agent you didn't start or adopt")
    s = add("forget", "drop cursor, notes, and cache for an agent or session id"); s.add_argument("target")
    s.add_argument("--yes-really", action="store_true",
                   help="allow forgetting a live agent you didn't start or adopt")
    s = add("prune", "drop state for sessions not running in herdr-core")
    s.add_argument("--days", type=float, default=PRUNE_AFTER_DAYS,
                   help=f"only state untouched this long (default {PRUNE_AFTER_DAYS})")
    s.add_argument("--notes", action="store_true", help="include notes, which are otherwise always kept")
    s.add_argument("--dry-run", action="store_true", help="list what would go, delete nothing")

    s = add("note", "append a tagged note for an agent"); s.add_argument("target"); s.add_argument("text"); s.add_argument("--tag", default="supervisor")
    s = add("notes", "print an agent's notes"); s.add_argument("target")
    add("doctor", "check herdr-core, its settings, the hc wrapper, the sidecar, and session resolution")
    s = add("setup", "install helpers"); s.add_argument("what", choices=["statusline"]); s.add_argument("--uninstall", action="store_true"); s.add_argument("--force", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    # Everything after `--` is passed to the agent itself (dispatch, resume), e.g.
    # `supervisr resume <id> --name x -- --add-dir /home/user`. argparse cannot take a
    # second positional list after the first, so it is split off here.
    argv = list(sys.argv[1:] if argv is None else argv)
    extra: List[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    args = parser.parse_args(argv)
    if extra:
        if args.cmd not in {"dispatch", "resume"}:
            parser.error("flags after -- are passed to the agent, so only dispatch and resume take them")
        args.agent_args = extra
    state.ensure_dirs()
    sv = Supervisr(args)
    handler = getattr(sv, f"cmd_{args.cmd}")
    try:
        return handler() or 0
    except HcError as e:
        eprint(f"herdr-core error: {e}")
        return 1
    except (ResolveError, ScopeError) as e:
        eprint(f"error: {e}")
        return 1
    except KeyboardInterrupt:
        return 130
