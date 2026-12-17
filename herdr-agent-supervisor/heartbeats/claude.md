# Claude Code supervisor continuation

Required reading for supervisors running in Claude Code, alongside [core.md](../core.md).
Core owns supervision policy, lifecycle decisions, and reporting. This file owns
the Claude Code scheduling mechanism and cadence.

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
