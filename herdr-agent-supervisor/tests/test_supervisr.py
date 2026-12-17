"""Offline unit tests for supervisr — no herdr-core, no live agents.

Run: python3 -m pytest tests/ -q   (or: python3 tests/test_supervisr.py)

Covers the parts that are pure logic: scope selection, the merged verdict,
cursor-based incremental reads, truncation, and one round-trip per adapter
against a synthetic transcript.
"""

import argparse
import contextlib
import io
import importlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(ROOT))

# Route all state at a temp dir before importing anything that reads it.
_TMP = tempfile.mkdtemp(prefix="supervisr-test-")
os.environ["SUPERVISR_STATE_ROOT"] = _TMP

from supervisrlib import state  # noqa: E402
# Discovery may have imported state from another test module before our sandbox.
importlib.reload(state)
state.ensure_dirs()
from supervisrlib.adapters import Source  # noqa: E402
from supervisrlib.adapters import claude as claude_ad  # noqa: E402
from supervisrlib.adapters import codex as codex_ad  # noqa: E402
from supervisrlib.adapters import pi as pi_ad  # noqa: E402
import offline  # noqa: E402,F401  (must precede the supervisrlib imports below)
from supervisrlib.cli import Supervisr  # noqa: E402
from supervisrlib.hc import Context, HcError, Scope  # noqa: E402
from supervisrlib.render import clip_overview, unique_prefixes  # noqa: E402


def snapshot(agents):
    return {"agents": agents}


def agent(name, terminal, space="s1", kind="claude", status="working", owner=None, parent=None):
    return {"name": name, "pane_id": terminal, "workspace_id": space, "agent": kind,
            "agent_status": status, "owner": owner, "parent": parent}


class ScopeTests(unittest.TestCase):
    def ctx(self, space="s1", me="t1"):
        c = Context()
        c.workspace_id, c.pane_id = space, me
        return c

    def test_default_space_excludes_self(self):
        snap = snapshot([agent("me", "t1"), agent("a", "t2"), agent("other", "t3", space="s2")])
        got = Scope(self.ctx()).select(snap)
        self.assertEqual([x["name"] for x in got], ["a"])

    def test_include_self(self):
        snap = snapshot([agent("me", "t1"), agent("a", "t2")])
        got = Scope(self.ctx(), include_self=True).select(snap)
        self.assertEqual({x["name"] for x in got}, {"me", "a"})

    def test_all_crosses_spaces(self):
        snap = snapshot([agent("me", "t1"), agent("a", "t2"), agent("b", "t3", space="s2")])
        got = Scope(self.ctx(), all_agents=True).select(snap)
        self.assertEqual({x["name"] for x in got}, {"a", "b"})

    def test_space_option_picks_another_space(self):
        snap = snapshot([agent("a", "t2"), agent("b", "t3", space="s2")])
        got = Scope(self.ctx(), space="s2").select(snap)
        self.assertEqual([x["name"] for x in got], ["b"])

    def test_owned_means_my_owner_label_or_my_child(self):
        snap = snapshot([agent("mine", "t2", owner="t1"), agent("child", "t3", parent="t1"),
                         agent("theirs", "t4", owner="t9"), agent("nobody", "t5")])
        got = Scope(self.ctx(), owned=True).select(snap)
        self.assertEqual({x["name"] for x in got}, {"mine", "child"})

    def test_default_includes_my_children_shown_without_a_space_label(self):
        snap = snapshot([agent("a", "t2"), agent("child", "t3", space=None, parent="t1"),
                         agent("started", "t4", space=None, owner="t1"), agent("elsewhere", "t5", space="s2")])
        got = Scope(self.ctx()).select(snap)
        self.assertEqual({x["name"] for x in got}, {"a", "child", "started"})

    def test_no_space_falls_back_to_my_agents(self):
        snap = snapshot([agent("mine", "t2", space=None, owner="t1"), agent("stranger", "t3", space=None)])
        got = Scope(self.ctx(space=None)).select(snap)
        self.assertEqual([x["name"] for x in got], ["mine"])

    def test_outside_herdr_core_needs_a_scope(self):
        with self.assertRaises(ValueError):
            Scope(self.ctx(space=None, me=None)).select(snapshot([agent("a", "t2")]))


class VerdictTests(unittest.TestCase):
    def setUp(self):
        from supervisrlib.cli import Supervisr
        self.v = Supervisr.verdict

    def test_blocked_wins(self):
        self.assertEqual(self.v(agent("a", "p", status="blocked"), {"turn": "idle", "persisted_age_s": 0}), "BLOCKED")

    def test_stalled(self):
        self.assertEqual(self.v(agent("a", "p", status="working"), {"turn": "busy", "persisted_age_s": 900}), "stalled?")

    def test_working(self):
        self.assertEqual(self.v(agent("a", "p", status="working"), {"turn": "busy", "persisted_age_s": 5}), "working")

    def test_done_vs_idle(self):
        self.assertEqual(self.v(agent("a", "p", status="done"), {"turn": "idle", "persisted_age_s": 5}), "done")
        self.assertEqual(self.v(agent("a", "p", status="idle"), {"turn": "idle", "persisted_age_s": 5}), "idle")

    def test_idle_but_transcript_busy(self):
        # the program says idle, the session record has a pending tool result → disagreement flagged
        self.assertEqual(self.v(agent("a", "p", status="idle"), {"turn": "busy", "persisted_age_s": 60}), "idle?")


class RenderTests(unittest.TestCase):
    def test_clip_preserves_tail(self):
        text = "start " + "x" * 200 + " END"
        out, cut = clip_overview(text, 40, preserve_tail=True)
        self.assertTrue(cut)
        self.assertTrue(out.startswith("start"))
        self.assertIn("END", out)

    def test_unique_prefixes_disambiguate(self):
        ids = ["abcd1234", "abcd5678", "zzzz0000"]
        pref = unique_prefixes(ids, minimum=2)
        self.assertNotEqual(pref["abcd1234"], pref["abcd5678"])


class ClaudeAdapterTests(unittest.TestCase):
    def _write(self, entries):
        d = Path(_TMP) / "claude"
        d.mkdir(exist_ok=True)
        p = d / "sess.jsonl"
        p.write_text("\n".join(json.dumps(e) for e in entries))
        return Source("claude", "sess", path=p)

    def transcript(self):
        return [
            {"type": "user", "uuid": "u1", "timestamp": "2026-01-01T00:00:00Z",
             "message": {"role": "user", "content": "do the thing"}},
            {"type": "assistant", "uuid": "a1", "timestamp": "2026-01-01T00:00:01Z",
             "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
                 {"type": "thinking", "thinking": "**Planning**\n\nI will read the file."},
                 {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/x.py"}}],
                 "usage": {"input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0}}},
            {"type": "user", "uuid": "u2", "timestamp": "2026-01-01T00:00:02Z",
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "t1", "content": "print('hi')"}]}},
            {"type": "assistant", "uuid": "a2", "timestamp": "2026-01-01T00:00:03Z",
             "message": {"role": "assistant", "stop_reason": "end_turn", "content": [
                 {"type": "text", "text": "Done."}],
                 "usage": {"input_tokens": 200, "cache_read_input_tokens": 1200, "cache_creation_input_tokens": 0}}},
        ]

    def test_cursor_incremental(self):
        src = self._write(self.transcript())
        state.reset_cursor(src.sid)
        first, cur = claude_ad.read_persisted(src, count=None, use_cursor=True)
        # bootstrap without cursor returns the recent tail (<= default)
        self.assertTrue(first)
        state.save_cursor(src.sid, cur)
        again, _ = claude_ad.read_persisted(src, use_cursor=True)
        self.assertEqual(again, [])  # nothing new since cursor

    def test_tool_call_visible_and_intent(self):
        src = self._write(self.transcript())
        state.reset_cursor(src.sid)
        entries, cur = claude_ad.read_persisted(src, count=10, use_cursor=False)
        rendered = "\n".join(e.render() for e in entries)
        self.assertIn("tool: Read", rendered)
        self.assertIn("intent: Planning", rendered)
        self.assertIn("Done.", rendered)

    def test_turn_state_and_ctx(self):
        entries = claude_ad.visible(claude_ad.load_entries(self._write(self.transcript()).path))
        self.assertEqual(claude_ad.turn_state(entries), "idle")  # last is end_turn assistant
        self.assertEqual(claude_ad.last_context_tokens(entries), 1400)

    def test_context_window_from_sidecar(self):
        src = self._write(self.transcript())
        d = Path(_TMP) / "claude-ctx"
        d.mkdir(exist_ok=True, parents=True)
        (d / f"{state.safe_key(src.sid)}.json").write_text(json.dumps(
            {"context_window": {"context_window_size": 1000000, "total_input_tokens": 1400}}))
        window, used, source = claude_ad.context_window(src.sid, None)
        self.assertEqual(window, 1000000)
        self.assertEqual(source, "statusline")


class PlacementTests(unittest.TestCase):
    """dispatch and resume give every agent a space, so the Herdr app opens it as a tab."""

    def app(self, terminals, me="t1", space="s1", **argv):
        from unittest import mock
        args = dict(no_parent=False, parent=None, space=None)
        args.update(argv)
        s = object.__new__(Supervisr)
        s.args = argparse.Namespace(**args)
        s.ctx = Context()
        s.ctx.pane_id, s.ctx.workspace_id = me, space
        s.client = mock.Mock()
        def get(addr):
            if addr not in terminals:
                raise HcError("agent_not_found", f"no terminal {addr}")
            return terminals[addr]
        s.client.terminal.side_effect = get
        return s

    def test_child_goes_into_my_space_as_a_tab(self):
        s = self.app({"t1": {"address": "t1", "labels": {"herdr.space": "s1"}}})
        parent, labels = s._placement("claude", "w")
        self.assertEqual(parent, "t1")
        self.assertEqual(labels["herdr.space"], "s1")
        self.assertEqual(labels["supervisr.owner"], "t1")

    def test_no_parent_goes_into_my_space(self):
        s = self.app({}, no_parent=True)
        parent, labels = s._placement("claude", "w")
        self.assertIsNone(parent)
        self.assertEqual(labels["herdr.space"], "s1")

    def test_no_parent_and_no_space_is_refused(self):
        s = self.app({}, me=None, space=None, no_parent=True)
        with self.assertRaises(SystemExit) as e:
            s._placement("claude", "w")
        self.assertIn("would not give it a tab", str(e.exception))

    def test_outside_a_terminal_without_space_is_refused(self):
        s = self.app({}, me=None, space=None)
        with self.assertRaises(SystemExit):
            s._placement("claude", "w")

    def test_parent_in_no_space_is_refused(self):
        s = self.app({"t5": {"address": "t5", "labels": {"where": "lotus / 1"}, "parent": None}}, parent="t5")
        with self.assertRaises(SystemExit) as e:
            s._placement("claude", "w")
        self.assertIn("in no Herdr app space", str(e.exception))

    def test_other_parent_gives_its_space_not_mine(self):
        s = self.app({"t5": {"address": "t5", "labels": {"herdr.space": "s5"}}}, parent="t5")
        parent, labels = s._placement("claude", "w")
        self.assertEqual((parent, labels["herdr.space"], labels["supervisr.owner"]), ("t5", "s5", "t5"))

    def test_parent_without_a_space_label_gives_its_parents_space(self):
        s = self.app({"t5": {"address": "t5", "labels": {}, "parent": "t1"},
                      "t1": {"address": "t1", "labels": {"herdr.space": "s7"}}}, parent="t5")
        self.assertEqual(s._placement("claude", "w"), ("t5", {"supervisr.kind": "claude",
                                                             "supervisr.owner": "t5", "herdr.space": "s7"}))

    def test_explicit_space_always_places_it(self):
        s = self.app({"t5": {"address": "t5", "labels": {}}}, parent="t5")
        s.args.space = "s9"  # the --space option, not the caller's own space
        self.assertEqual(s._placement("claude", "w")[1]["herdr.space"], "s9")


class IdleCompactionTests(unittest.TestCase):
    SUMMARY = {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "summary"}}

    def test_idle_compaction_notice_after_the_summary(self):
        entries = [{"type": "system", "subtype": "compact_boundary"}, self.SUMMARY,
                   {"type": "system", "subtype": "informational",
                    "content": "Compacted while idle, before the prompt cache expired"}]
        self.assertTrue(claude_ad.compacted_while_idle(entries))

    def test_compaction_during_a_turn_is_not_idle(self):
        entries = [{"type": "system", "subtype": "compact_boundary"}, self.SUMMARY]
        self.assertFalse(claude_ad.compacted_while_idle(entries))

    def test_a_later_message_wins(self):
        entries = [{"type": "system", "content": "Compacted while idle"},
                   {"type": "user", "message": {"role": "user", "content": "go on"}}]
        self.assertFalse(claude_ad.compacted_while_idle(entries))


class PiCodexSmokeTests(unittest.TestCase):
    def test_codex_progress_is_busy_until_completion(self):
        started = {"type": "event_msg", "payload": {"type": "task_started"}}
        for entry_type, payload in [
            ("event_msg", {"type": "agent_message", "phase": "commentary"}),
            ("response_item", {"type": "message", "role": "assistant", "phase": "commentary"}),
            ("response_item", {"type": "message", "role": "assistant", "channel": "analysis"}),
        ]:
            with self.subTest(payload=payload):
                rows = [started, {"type": entry_type, "payload": payload}]
                self.assertEqual(codex_ad.turn_state(rows), "busy")
                rows.append({"type": "event_msg", "payload": {"type": "task_complete"}})
                self.assertEqual(codex_ad.turn_state(rows), "idle")

    def test_codex_final_and_unlabelled_messages(self):
        for phase in ("final_answer", None):
            payload = {"type": "message", "role": "assistant"}
            if phase:
                payload["phase"] = phase
            self.assertEqual(codex_ad.turn_state([
                {"type": "response_item", "payload": payload}
            ]), "idle")

    def test_pi_active_branch(self):
        d = Path(_TMP) / "pi"
        d.mkdir(exist_ok=True)
        p = d / "1_sess.jsonl"
        rows = [
            {"type": "session", "id": "sess", "cwd": "/x"},
            {"type": "message", "id": "m1", "parentId": None, "timestamp": 1,
             "message": {"role": "user", "content": "hi"}},
            {"type": "message", "id": "m2", "parentId": "m1", "timestamp": 2,
             "message": {"role": "assistant", "stopReason": "end_turn",
                         "content": [{"type": "text", "text": "hello"}]}},
        ]
        p.write_text("\n".join(json.dumps(r) for r in rows))
        active = pi_ad.load_active(p)
        self.assertEqual([e["id"] for e in active], ["m1", "m2"])
        self.assertEqual(pi_ad.turn_state(active), "idle")

    def test_codex_raw_index_cursor(self):
        d = Path(_TMP) / "codex"
        d.mkdir(exist_ok=True)
        p = d / "rollout-2026-01-01-sess.jsonl"
        rows = [
            {"type": "session_meta", "payload": {"id": "sess", "cwd": "/x"}},
            {"type": "response_item", "timestamp": "t", "payload": {"type": "message", "role": "user",
                                                                    "content": [{"type": "input_text", "text": "go"}]}},
            {"type": "response_item", "timestamp": "t", "payload": {"type": "message", "role": "assistant",
                                                                    "content": [{"type": "output_text", "text": "ok"}]}},
        ]
        p.write_text("\n".join(json.dumps(r) for r in rows))
        src = Source("codex", "sess", path=p)
        state.reset_cursor(src.sid)
        entries, cur = codex_ad.read_persisted(src, count=10, use_cursor=False)
        self.assertIn("last_raw_idx", cur)
        self.assertIn("go", "\n".join(e.render() for e in entries))


class StubClient:
    """Enough of the hc client for stop/forget: one agent, recorded calls."""

    def __init__(self, agents=None):
        self._agents = agents or {}
        self.closed = []
        self.sent_keys = []

    def agent_get(self, target):
        try:
            return self._agents[target]
        except KeyError:
            raise HcError("agent_not_found", f"no agent {target}")

    def agents(self):
        return list(self._agents.values())

    def kill(self, pane_id):
        self.closed.append(pane_id)

    def remove(self, pane_id):
        pass

    def keys(self, pane_id, keys):
        self.sent_keys.append((pane_id, keys))


def supervisr_with(client, own_pane="w1:p1", **argv):
    """A Supervisr bound to a stub client, skipping the hc-calling __init__."""
    s = object.__new__(Supervisr)
    s.args = argparse.Namespace(**argv)
    s.client = client
    s.ctx = Context()
    s.ctx.pane_id, s.ctx.workspace_id = own_pane, "s1"
    s.json = False
    return s


def seed_state(sid, name):
    state.save_cursor(sid, {"last_ts": "t"})
    state.append_note(sid, name, "a note", "tag")
    state.save_session_cache(sid, {"sid": sid, "kind": "pi", "last_name": name,
                                   "last_pane_id": "w1:pM", "cwd": "/x"})


class ForgetTests(unittest.TestCase):
    def test_sessions_named_returns_ids_newest_first(self):
        state.save_session_cache("sid-old", {"sid": "sid-old", "last_name": "worker", "kind": "pi"})
        state.save_session_cache("sid-new", {"sid": "sid-new", "last_name": "worker", "kind": "pi"})
        state.save_session_cache("sid-other", {"sid": "sid-other", "last_name": "reviewer", "kind": "claude"})
        # save_session_cache stamps updated_at itself, so "new" is written second.
        found = [r["sid"] for r in state.sessions_named("worker")]
        self.assertEqual(found[0], "sid-new")
        self.assertEqual(set(found), {"sid-old", "sid-new"})
        self.assertEqual([r["sid"] for r in state.sessions_named("reviewer")], ["sid-other"])
        self.assertEqual(state.sessions_named("nobody"), [])

    def test_stop_close_pane_forget_drops_state(self):
        sid = "sid-stop-forget"
        seed_state(sid, "worker")
        client = StubClient({"worker": {"name": "worker", "pane_id": "w1:pM", "parent": "w1:p1",
                                        "agent_session": {"value": sid}}})
        s = supervisr_with(client, target="worker", close=True, forget=True)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(s.cmd_stop(), 0)
        self.assertEqual(client.closed, ["w1:pM"])
        self.assertIn("removed", out.getvalue())
        self.assertFalse(state.cursor_path(sid).exists())
        self.assertFalse(state.notes_path(sid).exists())
        self.assertFalse(state.session_cache_path(sid).exists())

    def test_stop_hint_names_the_session_id_not_the_agent_name(self):
        # The name stops resolving the moment the pane closes, so the hint has to
        # carry the session id or it suggests a command that cannot work.
        sid = "sid-stop-hint"
        seed_state(sid, "worker")
        client = StubClient({"worker": {"name": "worker", "pane_id": "w1:pM", "parent": "w1:p1",
                                        "agent_session": {"value": sid}}})
        s = supervisr_with(client, target="worker", close=True, forget=False)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(s.cmd_stop(), 0)
        text = out.getvalue()
        self.assertIn(f"supervisr forget {sid}", text)
        self.assertNotIn("supervisr forget worker", text)
        self.assertTrue(state.cursor_path(sid).exists())

    def test_forget_by_session_id_after_the_pane_is_gone(self):
        sid = "sid-gone"
        seed_state(sid, "worker")
        s = supervisr_with(StubClient(), target=sid)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(s.cmd_forget(), 0)
        self.assertIn("removed", out.getvalue())
        self.assertFalse(state.cursor_path(sid).exists())

    def test_forget_by_dead_name_reports_the_candidate_ids(self):
        sid = "sid-dead-name"
        seed_state(sid, "ghost")
        s = supervisr_with(StubClient(), target="ghost")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(s.cmd_forget(), 1)
        text = out.getvalue()
        self.assertIn("no agent named 'ghost'", text)
        self.assertIn("keyed by session id", text)
        self.assertIn(sid, text)
        # It reports; it does not guess and delete.
        self.assertTrue(state.cursor_path(sid).exists())

    def test_forget_unknown_everywhere_says_so(self):
        s = supervisr_with(StubClient(), target="never-existed")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(s.cmd_forget(), 1)
        text = out.getvalue()
        self.assertIn("no agent named 'never-existed'", text)
        self.assertIn("No cached session ever went by", text)


class OthersAgentTests(unittest.TestCase):
    """A name or session id can belong to another supervisor's live worker: stop and
    forget refuse it, since forget would delete that supervisor's notes."""

    def client(self):
        return StubClient({
            "theirs": {"name": "theirs", "pane_id": "w9:pT", "parent": "w9:p9",
                       "agent_session": {"value": "sid-theirs"}},
            "adopted": {"name": "adopted", "pane_id": "w9:pA", "owner": "w1:p1",
                        "agent_session": {"value": "sid-adopted"}},
            "loose": {"name": "loose", "pane_id": "w1:pL",
                      "agent_session": {"value": "sid-loose"}},
        })

    def test_forget_by_name_refuses_another_supervisors_agent(self):
        seed_state("sid-theirs", "theirs")
        s = supervisr_with(self.client(), target="theirs")
        with self.assertRaises(SystemExit) as e:
            s.cmd_forget()
        self.assertIn("belongs to the supervisor in w9:p9", str(e.exception))
        self.assertIn("--yes-really", str(e.exception))
        self.assertTrue(state.notes_path("sid-theirs").exists())
        self.assertTrue(state.cursor_path("sid-theirs").exists())

    def test_forget_by_session_id_refuses_another_supervisors_live_agent(self):
        seed_state("sid-theirs", "theirs")
        s = supervisr_with(self.client(), target="sid-theirs")
        with self.assertRaises(SystemExit):
            s.cmd_forget()
        self.assertTrue(state.notes_path("sid-theirs").exists())

    def test_forget_refuses_an_agent_nobody_started_or_adopted(self):
        seed_state("sid-loose", "loose")
        s = supervisr_with(self.client(), target="loose")
        with self.assertRaises(SystemExit) as e:
            s.cmd_forget()
        self.assertIn("isn't one you started or adopted", str(e.exception))
        self.assertTrue(state.notes_path("sid-loose").exists())

    def test_forget_an_adopted_agent(self):
        seed_state("sid-adopted", "adopted")
        s = supervisr_with(self.client(), target="adopted")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(s.cmd_forget(), 0)
        self.assertFalse(state.notes_path("sid-adopted").exists())

    def test_forget_yes_really_overrides(self):
        seed_state("sid-theirs", "theirs")
        s = supervisr_with(self.client(), target="theirs", yes_really=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(s.cmd_forget(), 0)
        self.assertFalse(state.notes_path("sid-theirs").exists())

    def test_stop_refuses_another_supervisors_agent(self):
        seed_state("sid-theirs", "theirs")
        client = self.client()
        s = supervisr_with(client, target="theirs", close=True, forget=True, yes_really=False)
        with self.assertRaises(SystemExit):
            s.cmd_stop()
        self.assertEqual(client.closed, [], "another supervisor's worker must not be closed")
        self.assertEqual(client.sent_keys, [])
        self.assertTrue(state.notes_path("sid-theirs").exists())


class SelfTargetTests(unittest.TestCase):
    def me(self, **argv):
        # The stub agent occupies w1:p1, the same pane the supervisor runs in.
        client = StubClient({"self": {"name": "self", "pane_id": "w1:p1",
                                      "agent_session": {"value": "sid-self"}}})
        return client, supervisr_with(client, own_pane="w1:p1", target="self", **argv)

    def test_close_pane_on_own_pane_is_refused(self):
        client, s = self.me(close=True, forget=True, yes_really=False)
        with self.assertRaises(SystemExit) as e:
            s.cmd_stop()
        self.assertIn("is this terminal (w1:p1)", str(e.exception))
        self.assertIn("--yes-really", str(e.exception))
        self.assertEqual(client.closed, [], "the pane must not be closed")

    def test_ctrl_c_on_own_pane_is_refused(self):
        client, s = self.me(close=False, forget=False, yes_really=False)
        with self.assertRaises(SystemExit):
            s.cmd_stop()
        self.assertEqual(client.sent_keys, [], "no keys may be sent to our own terminal")

    def test_yes_really_allows_it(self):
        seed_state("sid-self", "self")
        client, s = self.me(close=True, forget=True, yes_really=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(s.cmd_stop(), 0)
        self.assertEqual(client.closed, ["w1:p1"])
        self.assertFalse(state.cursor_path("sid-self").exists())

    def test_another_pane_is_unaffected(self):
        client = StubClient({"worker": {"name": "worker", "pane_id": "w1:pM", "parent": "w1:p1",
                                        "agent_session": {"value": "sid-other-pane"}}})
        s = supervisr_with(client, own_pane="w1:p1", target="worker",
                           close=True, forget=False, yes_really=False)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(s.cmd_stop(), 0)
        self.assertEqual(client.closed, ["w1:pM"])


class PruneTests(unittest.TestCase):
    def setUp(self):
        for d in (state.CURSORS_DIR, state.SESSIONS_DIR, state.CLAUDE_CTX_DIR, state.NOTES_DIR):
            for p in d.glob("prune-*"):
                p.unlink()

    def age(self, path, days):
        old = time.time() - days * 86400
        os.utime(path, (old, old))

    def seed(self, sid, days_old):
        state.save_cursor(sid, {"last_ts": "t"})
        state.append_note(sid, sid, "note text", "tag")
        state.save_session_cache(sid, {"sid": sid, "last_name": sid, "kind": "pi"})
        (state.CLAUDE_CTX_DIR / f"{state.safe_key(sid)}.json").write_text("{}")
        for p in (state.cursor_path(sid), state.notes_path(sid), state.session_cache_path(sid),
                  state.CLAUDE_CTX_DIR / f"{state.safe_key(sid)}.json"):
            self.age(p, days_old)

    def test_old_and_absent_is_pruned_but_notes_survive(self):
        self.seed("prune-old", days_old=40)
        removed = state.prune([], days=30)
        self.assertEqual(set(removed), {"cursor", "session", "claude-ctx"})
        self.assertFalse(state.cursor_path("prune-old").exists())
        self.assertTrue(state.notes_path("prune-old").exists(), "notes are never dropped by default")

    def test_notes_go_only_when_asked(self):
        self.seed("prune-notes", days_old=40)
        state.prune([], days=30, include_notes=True)
        self.assertFalse(state.notes_path("prune-notes").exists())

    def test_recent_state_is_left_alone(self):
        self.seed("prune-recent", days_old=2)
        self.assertEqual(state.prune([], days=30), {})
        self.assertTrue(state.cursor_path("prune-recent").exists())

    def test_live_session_survives_any_age(self):
        self.seed("prune-live", days_old=400)
        self.assertEqual(state.prune(["prune-live"], days=30), {})
        self.assertTrue(state.cursor_path("prune-live").exists())

    def test_dry_run_reports_without_deleting(self):
        self.seed("prune-dry", days_old=40)
        removed = state.prune([], days=30, dry_run=True)
        self.assertIn("cursor", removed)
        self.assertTrue(state.cursor_path("prune-dry").exists())

    def test_live_sids_resolves_a_pi_path_to_its_session_id(self):
        # herdr reports Pi's session as a transcript path, but state is filed under
        # the id inside that path. Comparing the raw path against state file names
        # would leave a live Pi worker looking absent, and prunable.
        sid = "prune-pi-worker-1234"
        p = Path(_TMP) / "pi-live"
        p.mkdir(exist_ok=True)
        transcript = p / f"2026-09-01T02-43-02-662Z_{sid}.jsonl"
        transcript.write_text("")
        agent = {"name": "w", "pane_id": "w1:pZ", "agent": "pi",
                 "agent_session": {"kind": "path", "value": str(transcript)}}
        sv = supervisr_with(StubClient())
        sids = sv.live_sids({"agents": [agent]})
        self.assertIn(str(transcript), sids)
        self.assertIn(sid, sids, "the resolved id must be present, not just the raw path")

        self.seed(sid, days_old=400)
        self.assertEqual(state.prune(sids, days=30), {})
        self.assertTrue(state.cursor_path(sid).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
