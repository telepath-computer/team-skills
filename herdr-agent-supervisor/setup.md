# supervisr — setup

Everything the host needs before `supervisr` can supervise. The toolbringer skill
sets all of it up (its *Agent supervision* section lists each item and why); this
file explains what each piece does for supervision. Run `supervisr doctor` at any
point; it checks every item below and names the fix for whatever is missing.

## 0. Prerequisites

- **herdr-core** installed and running (`hc --version`, `hc server status`). The
  Herdr desktop and phone apps show its terminals. supervisr drives it only
  through the `hc` command-line tool.
- **Python 3** (standard library only — no packages to install).
- The agent CLIs you intend to supervise, findable from herdr-core's own
  environment: `claude`, `codex`, `pi`. `doctor` checks this with `hc exec`,
  because herdr-core starts agents with the environment it was started with, not
  with your shell's.

## 1. `scripts/` on PATH, ahead of `~/.local/bin`

All examples call `supervisr` as a bare command. The same directory holds this
skill's `hc` wrapper, which passes every `hc` command to the real one in
`~/.local/bin` except `hc run` of a coding agent: that it refuses, pointing at
`supervisr dispatch`, because an agent started with plain `hc run` gets none of
the launch settings and is not recorded as anyone's worker. The wrapper only
works when this directory comes before `~/.local/bin` on PATH in every way a
shell starts, which toolbringer arranges. Verify: `command -v supervisr hc` both
name this skill's `scripts/`.

## 2. herdr-core types nothing on its own

`~/.config/herdr-core/config.toml` must contain `notes = false`. Without it,
herdr-core types a note into a parent terminal whenever one of its children
finishes, blocks or exits, and that text lands in the parent's input like a
person's typing — including into a supervisor where the user has half typed a
message. supervisr's dispatch also passes `--no-notify`, but the setting covers
terminals started any other way.

Messages an agent sends on purpose (`supervisr send`, `hc send`) still go through.
While the user has an unsent draft in the target terminal, herdr-core holds such a
message until 60 seconds after their last keystroke, then delivers it, and the
draft goes out with it. That is the accepted behavior for deliberate messages,
which is one reason workers must never message their supervisor (see `SKILL.md`).

## 3. Launch defaults in the agents' own settings

`supervisr dispatch` and `resume` pass the launch settings as flags, but agents
also get started without them (by hand, by a script). So the defaults also live
in each agent's own settings: Claude without permission prompts on Opus 5.5 at
xhigh (`~/.claude/settings.json`), Codex in YOLO mode on GPT-6.2-Astra at xhigh
(`~/.codex/config.toml`), plus `features.daemon_auto_start = false` for Codex.
`--no-daemon` is still passed on every Codex start, because a daemon that
something else started would otherwise be joined, and Codex's commands would then
run with that daemon's environment instead of the worker's.

## 4. How supervisr finds a worker's session

supervisr reads each worker's own session records to show what it said and did,
so it needs the worker's native session id. It reads it from the worker's process,
with no hooks to install:

| kind | where the session id comes from |
|---|---|
| claude | `~/.claude/sessions/<pid>.json`, which Claude Code writes for each running process |
| codex | the rollout file the Codex process keeps open (its main thread's, not a sub-agent's); Codex creates it at the first prompt |
| pi | the `--session-id` that `supervisr dispatch` starts Pi with |

**First-launch dialogs.** Claude asks to trust a folder it has not run in before,
and on a host where nobody has answered it yet, a Claude started with no flags
asks once whether to make auto mode the default (answer "No, keep bypass
permissions"). `dispatch --trust-folder` accepts the folder dialog, reading the
screen before pressing Enter, since Claude can preselect "No, exit". Without the
flag, `supervisr screen <name>` then `supervisr answer <name> down` and `enter`.
Codex started with `--yolo` does not ask.

**Note on the record formats.** supervisr reads the agents' own session files
(`~/.claude/projects/**.jsonl`, `~/.codex/sessions/**.jsonl`,
`~/.pi/agent/sessions/**.jsonl`). Claude Code's docs call this format internal and
subject to change between releases; the adapters are version-tolerant but a major
format change could require an adapter update. There is no supported alternative
that yields per-tool-call activity.

## 5. The Claude context-window sidecar — RECOMMENDED (Claude workers)

**Why it exists.** A Claude worker's transcript records how many tokens each
turn used, but never the context-window *size*. So without this, supervisr shows
`ctx=380k/?` — a numerator with no denominator, and no percentage. The window size
is exposed in exactly one place: the Claude Code **statusLine** command's JSON
input (`context_window.context_window_size`, `used_percentage`). No hook event
carries it, and screen-scraping is unreliable because the user's own statusline
script controls its formatting.

**What the sidecar does.** The visible status line is toolbringer's
(`~/.claude/statusline.sh`); the sidecar piggybacks on it. It installs itself as
the `statusLine` command. On every refresh Claude Code pipes it the status JSON;
the sidecar records `context_window` + `model` per session id under supervisr's
state dir, then runs **whatever statusLine command you had before** with the same
input, so your visible status bar is unchanged. If the chained command fails or
prints nothing, it prints a compact default line. `supervisr doctor` probes the
chained command and warns if it is broken; the fix is to re-run toolbringer's
status line step.

```bash
supervisr setup statusline            # installs; chains any existing statusLine; backs up settings.json
supervisr setup statusline --uninstall   # restores your previous statusLine exactly
```

New Claude sessions pick it up automatically. Codex and Pi publish their window
in their own records, so they need no sidecar.

## 6. Supervisor continuation setup

Select the required heartbeat file for your own supervisor harness as directed by
`SKILL.md`. It contains that harness's prerequisites and activation procedure.
Native Codex Goal mode requires no hook installation. If the user explicitly
chooses the optional Codex Stop-hook scheduler, its installation and trust
instructions are in [the optional reference](heartbeats/codex-stop-hook.md).

## 7. Verify

```bash
supervisr doctor
```

Green means: herdr-core reachable through `hc`; you are in a herdr-core terminal
(so default scope works); `notes = false`; `hc` on PATH is this skill's wrapper;
`claude` and `codex` are in herdr-core's environment; the sidecar is installed;
and every agent in scope resolves to a session record. Anything else prints the
specific remediation.

## State supervisr keeps

Under `$SUPERVISR_STATE_ROOT` → `$XDG_STATE_HOME/supervisr` →
`~/.local/state/supervisr` (first that is set):

```
cursors/<session-id>.json      observation cursor (survives compaction & restart)
notes/<session-id>.md          supervisor's running notes
sessions/<session-id>.json     resolved record path + last-seen name/terminal cache
claude-ctx/<session-id>.json   sidecar's per-session context-window record
statusline-sidecar.json        the previous statusLine command (so uninstall restores it)
```

These worker records are keyed by the worker's **native session id**, never by
terminal address or name — so a renamed agent, or a session resumed in a new
terminal, keeps the same cursor and notes. Nothing is ever written inside a
supervised repo.

Name selection also keeps `name-pointer` and `name-pointer.lock` in the state
root. This shared rotating pointer is independent of worker records and is not
pruned when agents disappear. It reserves no names.
