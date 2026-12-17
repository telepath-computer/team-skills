"""Supervisr's own on-disk state: cursors, notes, per-session caches.

Everything is keyed by the worker's native session id — the identity of its
transcript — never by pane id or herdr agent name. Panes get new ids when
moved; names can be renamed or reused; the session id survives all of that,
including a herdr restart that relaunches the agent with `--resume`.

Location (first match wins):
  $SUPERVISR_STATE_ROOT
  $HERDR_PLUGIN_STATE_DIR        (when running as a herdr plugin hook)
  $XDG_STATE_HOME/supervisr
  ~/.local/state/supervisr
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def _root() -> Path:
    for var in ("SUPERVISR_STATE_ROOT", "HERDR_PLUGIN_STATE_DIR"):
        value = os.environ.get(var)
        if value:
            return Path(value)
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return base / "supervisr"


STATE_ROOT = _root()
CURSORS_DIR = STATE_ROOT / "cursors"
NOTES_DIR = STATE_ROOT / "notes"
SESSIONS_DIR = STATE_ROOT / "sessions"      # resolved transcript + metadata cache per sid
CLAUDE_CTX_DIR = STATE_ROOT / "claude-ctx"  # statusline sidecar output per Claude session id
SIDECAR_CONFIG_PATH = STATE_ROOT / "statusline-sidecar.json"  # owned by claude-statusline-sidecar.py


def ensure_dirs() -> None:
    for d in (CURSORS_DIR, NOTES_DIR, SESSIONS_DIR, CLAUDE_CTX_DIR):
        d.mkdir(parents=True, exist_ok=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def safe_key(value: str) -> str:
    """Filesystem-safe form of a session id (ids may contain / or : for some agents)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", value)[:200]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# -- cursors -----------------------------------------------------------------

def cursor_path(sid: str) -> Path:
    return CURSORS_DIR / f"{safe_key(sid)}.json"


def load_cursor(sid: str) -> Optional[Dict[str, Any]]:
    p = cursor_path(sid)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save_cursor(sid: str, payload: Dict[str, Any]) -> None:
    payload = dict(payload)
    payload["updated_at"] = now_iso()
    _atomic_write(cursor_path(sid), json.dumps(payload, indent=2))


def reset_cursor(sid: str) -> None:
    p = cursor_path(sid)
    if p.exists():
        p.unlink()


# -- notes -------------------------------------------------------------------

def notes_path(sid: str) -> Path:
    return NOTES_DIR / f"{safe_key(sid)}.md"


def append_note(sid: str, label: str, text: str, tag: str) -> Path:
    p = notes_path(sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(f"# notes — {label} ({sid})\n\n", encoding="utf-8")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"- {now_iso()} [{tag}] {text}\n")
    return p


# -- per-session cache -------------------------------------------------------

def session_cache_path(sid: str) -> Path:
    return SESSIONS_DIR / f"{safe_key(sid)}.json"


def load_session_cache(sid: str) -> Optional[Dict[str, Any]]:
    p = session_cache_path(sid)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save_session_cache(sid: str, payload: Dict[str, Any]) -> None:
    payload = dict(payload)
    payload["updated_at"] = now_iso()
    _atomic_write(session_cache_path(sid), json.dumps(payload, indent=2))


def sessions_named(name: str) -> List[Dict[str, Any]]:
    """Cached session records whose agent was last seen under `name`, newest first.

    State is keyed by session id, so a bare agent name normally resolves through
    herdr. Once the agent is gone from herdr — its pane closed, the server
    restarted without it — this cache is the only remaining way to get from a
    name back to the session ids its state is filed under.
    """
    out: List[Dict[str, Any]] = []
    for p in SESSIONS_DIR.glob("*.json"):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(rec, dict) and rec.get("last_name") == name and rec.get("sid"):
            out.append(rec)
    out.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return out


def forget(sid: str) -> Dict[str, bool]:
    removed = {}
    for name, p in (("cursor", cursor_path(sid)), ("notes", notes_path(sid)),
                    ("session", session_cache_path(sid)),
                    ("claude-ctx", CLAUDE_CTX_DIR / f"{safe_key(sid)}.json")):
        if p.exists():
            p.unlink()
            removed[name] = True
    return removed


# -- pruning -----------------------------------------------------------------
#
# A supervised agent that simply goes away — the usual ending, a ctrl-D out of
# the TUI — leaves its cursor, session cache and context file behind, and the
# statusline sidecar writes a context file for every Claude session on the host
# whether supervised or not. So these directories grow, and `prune` is how they
# shrink. It is a command the supervisor runs deliberately; nothing calls it on
# its own, and no other code path deletes state except `forget`.

PRUNABLE = (("cursor", CURSORS_DIR), ("session", SESSIONS_DIR), ("claude-ctx", CLAUDE_CTX_DIR))


def prune(live_sids: Iterable[str], *, days: float, include_notes: bool = False,
          dry_run: bool = False) -> Dict[str, List[str]]:
    """Drop state for sessions herdr no longer knows about that have sat untouched.

    `live_sids` is every session id herdr currently reports; anything filed under
    one of them is kept whatever its age, so an idle-but-live agent is never
    disturbed. Age is the file's own mtime, which every kind of state updates as
    it is written.

    Notes are excluded by default. Cursors, session caches and context files all
    rebuild themselves from herdr and the transcript, so losing one costs a
    re-read at worst; notes hold what a supervisor wrote by hand and nothing can
    reconstruct them.

    Returns the keys removed, grouped by kind. `dry_run` reports without deleting.
    """
    live = {safe_key(s) for s in live_sids if s}
    cutoff = time.time() - days * 86400
    targets = list(PRUNABLE) + ([("notes", NOTES_DIR)] if include_notes else [])
    removed: Dict[str, List[str]] = {}
    for kind, directory in targets:
        for p in sorted(directory.glob("*")):
            if not p.is_file() or p.stem in live:
                continue
            try:
                if p.stat().st_mtime > cutoff:
                    continue
            except OSError:
                continue
            if not dry_run:
                try:
                    p.unlink()
                except OSError:
                    continue
            removed.setdefault(kind, []).append(p.stem)
    return removed


def state_summary() -> Dict[str, int]:
    """File count per state directory, for `doctor`."""
    out = {}
    for kind, directory in list(PRUNABLE) + [("notes", NOTES_DIR)]:
        try:
            out[kind] = sum(1 for p in directory.glob("*") if p.is_file())
        except OSError:
            out[kind] = 0
    return out


# -- claude statusline sidecar ----------------------------------------------

def load_claude_ctx(sid: str) -> Optional[Dict[str, Any]]:
    p = CLAUDE_CTX_DIR / f"{safe_key(sid)}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


# -- statusline sidecar config ----------------------------------------------

def load_sidecar_config() -> Dict[str, Any]:
    if not SIDECAR_CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(SIDECAR_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_sidecar_config(cfg: Dict[str, Any]) -> None:
    _atomic_write(SIDECAR_CONFIG_PATH, json.dumps(cfg, indent=2))
