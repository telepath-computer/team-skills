---
name: herdr-agent-supervisor
description: "EXPERIMENTAL. The agent supervisor for workers running in herdr-core (the terminals the Herdr app shows). Load ONLY when a user directly tells you to — never on your own initiative. This skill replaces your role: it narrows you to supervising other agents (observe, nudge, route, unblock) and nothing else — you do not author or review code while supervising. Workers are Claude Code, Codex or Pi agents in herdr-core terminals; supervision runs through the `supervisr` CLI, which drives herdr-core through its `hc` tool and adds token-efficient, cursor-based reading of each worker's session records, the program's own blocked detection, and resuming saved sessions. Do not load this because you are curious what another agent is doing; a worker tempted to watch its peers should tell its own supervisor."
---

# herdr-agent-supervisor — agent supervision on herdr-core

This skill is **self-contained**: its `core.md` (the supervisor stance) and
`workers.md` (per-kind notes) live in this directory.

## Required reading before you supervise — MANDATORY

Read these, in full, before running any `supervisr` command:

- `./core.md` — the supervisor *stance* (stance ladder, don't-perturb, nudge/idle
  taxonomy, reporting principles, `/compact` rule, compaction orientation,
  completion/teardown). supervisr changes the transport, not the stance.
- **Exactly one heartbeat file, selected by the harness running YOU, the
  supervisor:** `./heartbeats/codex.md` for Codex, `./heartbeats/claude.md` for
  Claude Code, or `./heartbeats/pi.md` for Pi. Read that file in full before
  beginning supervision, including its activation procedure. Do not select by the
  workers' harnesses or read the other heartbeat files unless changing supervisor
  harness or explicitly inspecting the skill.
- `./workers.md` and the per-kind `./workers/<kind>.md` for each kind you will
  supervise (Claude / Codex / Pi) — the per-kind quirks and, importantly, the
  **context-window handling that differs by model and decides when you compact**.

You do not need herdr-core's own manual (`hc --skill`) to supervise, and some of
its advice is wrong for supervision: see *Where this skill overrides hc's manual*.

## What supervisr is

herdr-core runs each agent in a terminal that stays alive; the Herdr app shows
those terminals, and `hc` is its command-line tool. supervisr is a supervisor's
command set on top of `hc`:

- **control** — start, message, answer, wait for, interrupt, stop and resume
  agents — is `hc` underneath, with the user's launch settings and without hc's
  sharp edges;
- **observation** — what each worker said and did — reads the worker's own session
  records (Claude's transcript, Codex's rollout, Pi's session file) through a
  cursor, which `hc` cannot do: `hc read` re-sends the whole screen every time.

The token-efficiency contract: **route with `sweep`, read deltas with `watch`,
never re-read history or screen-scrape.**

## Setup

The host is set up by the toolbringer skill (its *Agent supervision* section):
this skill's `scripts/` on PATH ahead of `~/.local/bin`, herdr-core with
`notes = false`, and Claude's and Codex's launch defaults. `setup.md` explains
each piece. Then run `supervisr doctor`.

## The rule that keeps you efficient

**Worker observation and control use `supervisr` commands.** Your own
continuation uses Codex Goal mode or the scheduler, as the selected heartbeat
file describes. Raw `hc` is for looking only (`hc ls`, `hc get <t>`); everything
that changes a terminal goes through supervisr. Pass `--verbose` to any command
to see the `hc` commands it runs.

## Where this skill overrides hc's manual

- **Start agents only with `supervisr dispatch` or `supervisr resume`.** A plain
  `hc run claude …` gets none of the launch settings (permissions, model, effort,
  Codex's `--no-daemon`) and is not recorded as your worker. This skill's `hc`
  wrapper refuses it and points here.
- **Never ask a worker to message you with `hc send`, and never message another
  agent's terminal except your own workers'.** Text sent into a terminal lands in
  its input like a person's typing, and can go out together with something the
  user had half typed there. herdr-core is configured to type nothing on its own
  (`notes = false`). Workers report by finishing their turn; you notice through
  `sweep`, `wait` and `events`, and read what they said with `watch`.
- **Never wait for one particular state.** An agent that has stopped working may
  say idle, done, blocked or error; `supervisr wait` returns on any of them, and
  never use `hc send --if idle`, which refuses an agent that says done.

## Scope — which agents you see

A filter over herdr-core's terminals, computed fresh each call. No registration.

- **default:** the agents in your Herdr app space, plus the agents you started or
  adopted and your child terminals wherever they are, excluding your own terminal.
- `--owned` only agents you started or adopted · `--space ID` another space ·
  `--all` every agent herdr-core runs · `--include-self`.

One Herdr app **space = one task**: your terminal plus its workers. Multiple
worktrees for one task are just workers with different folders. Agent **names are
unique among live herdr-core terminals**. Use `supervisr name` to obtain lowercase
first names for new agents; the triad skill owns the naming procedure. Roles
belong in assignments; task labels belong on spaces and worktrees.

## The loop

```
supervisr sweep                 # one line per agent; verdict, unread, ctx%, latest intent
supervisr watch <name>          # only for rows with unread>0 or a status worth reading
# decide, then:
supervisr send <name> "Continue."  # default continuation nudge; refuses blocked
```

`sweep` is your routing view — cheap, never moves a cursor. Read through `watch`
only what `sweep` flags. `watch` is detailed if it fits, else a compact overview
that advances the cursor only through what it showed and tells you to run again
until `OBSERVATION COMPLETE`. Follow that; never reach for the screen instead.

**Blocked.** When `sweep` shows `BLOCKED`, the trailing text is what the program
says it is waiting for. `supervisr screen <name>` shows the dialog (bounded).
Then `supervisr answer <name> enter|esc|y|n|2|"text"` for routine approvals the
user pre-authorized, or escalate. Never answer a dialog you do not recognize, and
read the screen before pressing Enter: some dialogs preselect the negative choice.

**Verdict disagreements.** `sweep` shows `?` (e.g. `idle?`, `stalled?`) when the
program's own status and the session record disagree — the program says idle but
the record has a pending tool call, or working but the record has been quiet for
minutes. That disagreement is the cue to `supervisr screen` and look, exactly as
core.md warns a mechanical verdict is a cue, not a conclusion.

## Continuation and authority

`core.md` owns shared supervision policy, lifecycle decisions, observation, and
cycle reporting. The selected `heartbeats/` file implements those decisions with
your supervisor harness's activation, timing, stopping, and recovery controls.
Worker-specific behavior belongs in `workers.md` and the selected `workers/` files.
These are complementary scopes, not competing versions of the same rules.

Read and activate your harness's continuation procedure when assigned supervision.
For setup-only workflows, read it during setup but wait for delegation before
activation. Loading the skill for inspection or editing does not start supervision.
Shared event-notification guidance is in `core.md`.

## Dispatch

```
supervisr dispatch <name> --kind claude|codex|pi \
  [--cwd PATH | --worktree BRANCH [--base REF]] \
  [--trust-folder] [--prompt "..." | --file brief.md] [--wait] \
  [--parent TERMINAL | --no-parent] [--space ID]
```

One command: start the agent in a new herdr-core terminal with the launch
defaults, label it as your worker, wait until it can take input, and optionally
send the first prompt and wait for that turn to end. While it waits it answers the
startup prompts it knows, reading the screen before every Enter: Claude's
folder-trust questions (only with `--trust-folder`; some preselect "No, exit"),
Claude's one-time offer to make auto mode the default (always "No, keep bypass
permissions"), and Codex's update offer (always skipped: starting an agent never
installs anything). `resume` does the same.
`--worktree` uses `git worktree add`, so one task can hold several checkouts.

The new terminal is **your child**: the Herdr app shows it under yours. It keeps
running if you end, and herdr-core types nothing about it into your terminal.
`--parent T` makes it T's child and worker instead; `--no-parent` makes it
nobody's (for starting a supervisor), and puts it in your Herdr app space as a
tab of its own. `--space ID` puts it in that space instead; an id the app has
not seen (`sp` plus 32 hex digits) makes a new space. The app shows a terminal
only if it has a space or a parent the app shows, so supervisr refuses to start
an agent the app would not show, and says how to place it.

**Launch defaults are deliberate choices, shown in `--help` and overridable:**
model `claude-opus-5-5` / `gpt-6.2-astra` (codex) / `openai-codex/gpt-5.6-sol`
(pi); effort `xhigh` everywhere; permissions bypassed
(`--dangerously-skip-permissions` / `--yolo`); Codex always gets `--no-daemon`, so
its commands run with its own terminal's environment. Override per dispatch with
`--model` and `--effort`.

## Resume

```
supervisr resume <session-id> [--name NAME] [--cwd PATH] [--model M --effort E] \
  [--prompt "..."] [--wait] [--parent TERMINAL | --no-parent] [-- EXTRA AGENT FLAGS]
```

Brings a saved Claude or Codex session back in a new herdr-core terminal: same
conversation, in the folder it ran in, with the model and effort its last reply
used, and the launch defaults. (A resumed Claude restores its model but not its
effort, so supervisr passes both.) It refuses a session that a running process
still has open — two processes writing one session corrupt it — so end the old
one first. Your cursor and notes for that session carry over, because they are
filed under the session id. `stop --close` prints the id to resume later.

`supervisr adopt <name>` takes over an agent someone else started (cursor at the
current tail, or `--count N` to leave N unread; plus the owner label).

## Name selection

`supervisr name` returns the next available first name and advances a shared
pointer under the supervisr state root, wrapping around the pool. It checks every
live herdr-core terminal; scope filters do not narrow that check. `--json` returns
`{"name": "alice"}`.

The pointer is locked across concurrent requests and is shared by commands using
the same state root. A suggestion is not a reservation: unused suggestions become
eligible on the next rotation. herdr-core still enforces uniqueness at launch. If
all names are occupied, the command fails without advancing the pointer. The
`name-pointer` and `name-pointer.lock` files are allocation state, independent of
worker session records and pruning.

## Command reference

Observe (never perturbs): `sweep` · `status <t>` · `watch <t> [--count N|--reset|--full|--force]` · `detail <t> <locator> [--raw --force]` · `recent <t> [--kind messages|tools|errors]` · `screen <t> [--lines N]`
Act: `send <t> "msg"|--file P [--wait]` · `answer <t> <keys|text>` · `interrupt <t> [--hard]`
Wait: `wait [t...] [--timeout S]` returns when an agent has stopped working, in whatever state (idle, done, blocked, error, exited) · `events [t...]` streams one line per status change
Lifecycle: `dispatch …` · `resume <session-id> …` · `adopt <t> [--count N]` · `stop <t> [--close] [--forget] [--yes-really]` · `forget <t> [--yes-really]`
Bookkeeping: `note <t> "…" --tag T` · `notes <t>` · `prune [--days N] [--notes] [--dry-run]` · `doctor` · `setup statusline`

`send --wait` waits for the turn that message started, so an agent that was idle
before the message cannot end the wait early. A plain `wait` right after a plain
`send` can return at once if the agent has not started working yet; use
`send --wait` when you want the answer.

`stop` refuses a target that is your own terminal, because both forms defeat
themselves: `--close` kills the process running the command, so a `--forget`
alongside it never reaches its delete, and without `--close` the ctrl+c lands on
the command sending it. `--yes-really` overrides. You cannot tear yourself down
from inside; ending a supervisor is the developer's move, from outside.

`stop` and `forget` also refuse a live agent you didn't start or adopt, whether you
name it or give its session id. A name you gave a worker that has since ended can
belong to another supervisor's worker now, and every supervisor files its state in
the same place, so forgetting it would delete that supervisor's notes. To take an
agent over, `adopt` it first. `--yes-really` overrides this too.

**Teardown.** State on disk (cursor, notes, session cache, Claude context) is keyed
by the worker's session id, not its name, and once a terminal is gone its name no
longer leads to that id. `stop --close --forget` ends an agent and drops its state
in one step; `stop --close` alone keeps it and prints the id for `resume` or
`forget`. `forget` takes a bare session id for an agent that is already gone, and
if you pass a name it no longer recognises it prints the session ids that last went
by that name.

Most agents end without any teardown at all, so state accumulates. `supervisr
prune` clears it, and it only ever runs when you type it. It drops state for
sessions not running in herdr-core and untouched for 30 days (`--days N` to
change that), keeping notes unless you pass `--notes`, since nothing can
reconstruct what a supervisor wrote by hand. `--dry-run` lists what would go.
`doctor` reports the file counts and how many are eligible.

Targets are an agent's terminal **name** or **address** (`t7`). `--json` on read
commands; `--verbose` prints the `hc` commands run.

## Recovery after context loss

Cursors, notes, and the session cache are on disk, unaffected by compaction.
`supervisr sweep` reorients you (it re-derives scope from herdr-core, so it needs
no memory of who your workers are), then `supervisr watch` each flagged worker for
the delta. Do not re-read history.

## Known limits

- A new Codex has no session record until its first prompt, so `watch` and the
  `sweep` columns for it are empty until then.
- `events` can miss the first transitions of an agent that appears *and* changes
  state at once; park it on running agents and lean on the heartbeat for freshly
  dispatched ones.
- Session-record formats are the agents' internal formats; a major version change
  in an agent could require an adapter update (`supervisr doctor` will show
  `no-session-record` / errors if so).
