---
name: herdr-agent-triad
description: "Launch a three-agent triad in herdr-core with the current agent as supervisor, a Claude (Opus 5.5) worker by default, and a Codex (GPT-6.2 Astra) reviewer by default; worker and reviewer start idle and receive task instructions only after explicit supervisor delegation. Worker and reviewer are herdr-core agents started with `supervisr dispatch` as the supervisor's child terminals. Use when the user asks to launch a triad."
---

# Herdr Agent Triad

**Depends on:** herdr-agent-supervisor (self-contained — it carries its own `core.md` stance).

Use this skill when the user asks to launch an agent triad. You must be running in a herdr-core terminal (`HC_TERMINAL_ID` is set): the worker and reviewer become your child terminals. tmux triads are retired.

An agent triad has three roles:

1. **Supervisor** — the current agent, unless the user says otherwise.
2. **Worker** — an idle implementation agent available for later delegation.
3. **Reviewer** — an idle review agent available for later review requests.

The supervisor coordinates both. The worker and reviewer are not told about each other and do not coordinate directly.

## Required dependency

Before supervising a triad, **load the `herdr-agent-supervisor` skill with the Skill tool, then read and apply it in full** — its `SKILL.md` and everything its "Required reading" block points to (its own `core.md`, the heartbeat file for your supervisor harness, and relevant worker files). Everything below assumes you know the `supervisr` command set and the supervisor discipline. Do not dispatch, send, or supervise until that read is done.

## What a triad is here

There is **no `triad` CLI**, and nothing to install. herdr-core keeps each agent running in its own terminal, enforces unique names, and the Herdr app shows the terminals. The triad is just:

- **one Herdr app space** = the task (the supervisor's own space);
- the worker and reviewer each start with `supervisr dispatch` as **your child terminals**: the app shows them under yours, and they keep running if you end;
- herdr-core keeps them running whether or not anyone is looking, so there is no pause/resume dance.

So "launch a triad" is two `supervisr dispatch` calls plus the idle-prompt discipline below.

## Launch

Run from your own terminal, the supervisor's. Dispatch each agent **idle** — with an idle setup prompt, not a task:

```bash
# Worker: Claude (Opus 5.5, xhigh) by default. --prompt carries only the idle setup framing (see below).
worker_name=$(supervisr name) || exit
supervisr dispatch "$worker_name" --kind claude --prompt "<worker idle prompt>"

# Reviewer: Codex (GPT-6.2 Astra, xhigh) by default.
reviewer_name=$(supervisr name) || exit
supervisr dispatch "$reviewer_name" --kind codex --prompt "<reviewer idle prompt>"
```

`supervisr dispatch` starts the agent in a new herdr-core terminal named after it, as your child terminal, with the deliberate launch defaults (model, `xhigh` effort, permissions bypassed — see the herdr-agent-supervisor skill), labels it as your worker, waits until it can take input (clearing a folder-trust dialog with `--trust-folder`), sends the idle prompt, and reports the session id. After both, `supervisr sweep` shows the triad.

**Names.** Give each new agent a lowercase first name from `supervisr name`,
using the returned name in its idle prompt and as its dispatch name. Do not use role labels or task-prefixed names. The pool matches the
tmux first-name pool; `vera` is reserved. Selection advances a locked, shared
pointer, skips names of live herdr-core terminals, and
wraps around. It does not reserve names, so abandoned suggestions need no cleanup.

herdr-core enforces uniqueness when the agent starts. Dispatch checks for an
occupied name before creating a worktree or terminal, but another launch can
still win the race; then the start fails and nothing runs. Request a fresh name
and dispatch again; do not disturb the agent that already owns the name.
Existing agents keep their names.

**Worktrees.** If the task wants an isolated checkout, add `--worktree <branch>` to `dispatch` (it runs `git worktree add` under `<repo>/../wt/<repo>/<branch>` by default). Several worktrees for one task are just several dispatched agents with different `--worktree`/`--cwd` — all in the one space.

**Placement.** Each dispatched agent is its own terminal, shown under yours in the Herdr app; there is no split or tab to choose.

**Model / effort overrides.** Same flags as `dispatch`: `--model`, `--effort`. Defaults: Claude `claude-opus-5-5`, Codex `gpt-6.2-astra`, Pi `openai-codex/gpt-5.6-sol:xhigh`, effort `xhigh`.

## Setup is not delegation

Launching a triad is setup only. Dispatch the worker and reviewer **idle**.

- Do not give the worker a task to perform during setup.
- Do not give the reviewer a review target during setup.
- A one-line task blurb, worktree name, or repo name is **not** authorization to begin implementation, planning, inspection, or review.

The supervisor delegates real work later only when: the task is clear; the supervisor is ready with concrete instructions; the user has explicitly authorized starting work (or clearly asked for delegation now); and the prompt states the outcome, where the work lives, and the outside constraints clearly enough to act on — delegation style is owned by `herdr-agent-supervisor` (core.md, "Delegate the judgment, not just the lookup"); a brief is not a specification.

## Isolation rule: do not introduce the agents to each other

- Do **not** tell the worker about the reviewer.
- Do **not** tell the reviewer about the worker as a reachable peer.
- Do **not** encourage either launched agent to load a supervision skill, discover other agents, or message anyone. A worker or reviewer that starts driving its own review loop is a supervision leak — the supervisor is the only coordinator (see the "delegating supervision to a worker" anti-pattern in `herdr-agent-supervisor/core.md`).

The supervisor knows both agents and routes information between them. Each launched agent gets a minimal role-specific idle prompt framing the supervisor as its only point of contact.

## Initial worker idle prompt

Tell the worker only:

- its assigned name;
- that it is an implementation worker for the supervisor;
- that it should wait for explicit instructions from the supervisor;
- that it must not inspect the repo, plan, edit files, run tests, or begin work until instructed;
- optionally, the worktree path it should be prepared to use later.

Do not include the task description unless intentionally delegating now. Do not mention the reviewer.

## Initial reviewer idle prompt

Tell the reviewer only:

- its assigned name;
- that it is a reviewer for the supervisor;
- that it should wait for an explicit review request from the supervisor;
- that it must not inspect the repo, read diffs, run tests, or begin reviewing until instructed;
- optionally, the worktree path it should be prepared to inspect later.

Do not include the task or review target unless intentionally requesting review now. Do not mention the worker. The reviewer does not take over implementation unless the supervisor explicitly asks.

## Default roles and kinds

Unless the user says otherwise: supervisor = current agent (often Claude); worker = Claude (Opus 5.5, xhigh); reviewer = Codex (GPT-6.2 Astra, xhigh). Claude is usually preferred for the supervisor role for coordination quality and human-friendly status updates; Pi is equally capable of scheduled supervision. Detect the actual current agent kind and follow the supervisor skill accordingly.

## Supervising the triad

One supervisor loop covers both agents. Route with `supervisr sweep`, read deltas with `supervisr watch`, nudge with `supervisr send`. Heartbeat or nudge only the agents that actually have delegated work in flight — a reviewer sitting as idle capacity usually needs no heartbeat until a concrete review request goes out. Keep per-agent notes with `supervisr note`. Shared supervision policy is in `herdr-agent-supervisor/core.md`; pacing and continuation mechanics are in the required heartbeat file for the supervisor's own harness.

## Teardown

- To end one agent: `supervisr stop <name> --close` (keeps its cursor and notes and prints its session id; `supervisr resume <id>` brings it back; add `--forget` to drop them).
- Worktree cleanup, if you used `--worktree`, is `git worktree remove` — nothing deletes checkouts for you.
- Stepping away needs nothing: herdr-core keeps the agents running whether or not anyone is looking.

## Operating principle

```text
Supervisor coordinates.
Worker waits until delegated, then implements.
Reviewer waits until requested, then evaluates.
Worker and reviewer do not coordinate directly.
Setup is not execution.
One space = one triad; dispatch is idle until the supervisor delegates.
```
