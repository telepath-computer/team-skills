# Claude Code supervisor continuation

Required reading for supervisors running in Claude Code, alongside [core.md](../core.md).
Core owns supervision policy, lifecycle decisions, and reporting. This file owns
the Claude Code scheduling mechanism and cadence.

## Work runs in separate processes, never in your own subagents

A Claude Code supervisor must not launch work in a subagent inside its own
Claude Code process, through the `Agent` tool, a fork, a workflow or any similar
in-harness mechanism, unless the user specifically tells it to for that piece of
work. Every agent it starts, whether a worker, a reviewer, a researcher or a
verifier, runs as a separate process in its own herdr pane, launched with
`supervisr dispatch` and supervised as this skill directs.

The reason: even in bypass-permissions mode, agents still occasionally run
into permission prompts. An agent that isn't a separate process, watched by an
independent supervisor who can see the prompt and act on it, waits at that
prompt until a person happens to notice. An in-harness subagent is that kind of
agent. Its prompt appears in the supervisor's own pane and stops the supervisor
too. `supervisr sweep` doesn't report it as blocked, and `supervisr` can't
observe, nudge or stop it.

This makes long-running autonomous work impossible, such as a multi-phase plan
or a build expected to progress overnight. One prompt can set a project back by
a full night. In one observed case, an overnight build subagent waited at a
single prompt for seven and a half hours before anyone saw it.

Where `core.md` mentions spawning a subagent, such as Rung 2 of the verification
ladder, a Claude Code supervisor does that by dispatching a short-lived worker in
its own herdr pane and worktree, reading its result, and stopping it.

## Start and maintain the heartbeat

Claude Code provides the scheduling tools natively.

Use one recurring heartbeat for the whole assignment. Supply the canonical
heartbeat prompt from core verbatim. Start it when supervision begins; setup-only
workflows wait for user delegation before starting it.

```text
CronCreate(cron: "*/2 * * * *", prompt: <canonical heartbeat prompt>)
```

Keep the returned id for teardown. Each fire runs core's supervision cycle;
report the cycle and end the turn. The recurring timer supplies the next turn,
so there is no per-turn re-arm step. Do not hold the turn open waiting on workers.

To react sooner than the next heartbeat when a worker finishes or blocks, run
`supervisr wait <name> --timeout <seconds>` or `supervisr events` with the Bash
tool's background mode (`run_in_background: true`). It returns at once, the user
can keep talking to you, and you are notified with the command's output when it
exits; handle that notification as a supervision cycle. Never run
`supervisr wait` in the foreground: it blocks the conversation until it returns.

## Cadence

Default to every two minutes (`*/2 * * * *`). Pick the cadence at kickoff and
keep it steady; do not repeatedly change it based on worker state. Frequent
reconfiguration risks losing the timer and silently ending supervision.

Keep ordinary intervals under the approximately five-minute prompt-cache window,
with a four-minute practical cap. Longer intervals require an explicit user
request or a concrete timing signal for a long phase. For a deliberate cadence
change, call `CronDelete(id)`, create the replacement with the same canonical
prompt, and retain its new id.

`ScheduleWakeup` is for a genuinely one-shot timing need, such as a build
with a known long duration. It requires explicitly arranging the next wakeup;
state that re-arm in the end-of-turn reply. Use the recurring timer for ordinary
supervision so continuation does not depend on remembering to re-arm each turn.

## Stop and recover

When core's lifecycle policy calls for stopping, call `CronDelete(id)`.
If the user resumes supervision after resolving an escalation, create the
heartbeat again. Follow core's observation recovery procedure after compaction.

There is no timer-list tool equivalent here; retain the cron id in the
conversation so you can manage and delete it.
