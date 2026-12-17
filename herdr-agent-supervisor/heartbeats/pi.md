# Pi supervisor continuation

Required reading for supervisors running in Pi, alongside [core.md](../core.md).
Core owns supervision policy, lifecycle decisions, and reporting. This file owns
the Pi scheduling mechanism and cadence.

## Start and maintain the heartbeat

Pi requires the `pi-loop` plugin (`pi install npm:@koltmcbride/pi-loop`).
If `LoopCreate` is unavailable, install the plugin before starting supervision.

Use one recurring heartbeat for the whole assignment. Supply the canonical
heartbeat prompt from core verbatim. Start it when supervision begins; setup-only
workflows wait for user delegation before starting it.

```text
LoopCreate(triggerType: "cron", trigger: "*/2 * * * *", prompt: <canonical heartbeat prompt>)
```

Keep the returned id for teardown. Each fire runs core's supervision cycle;
report the cycle and end the turn. The recurring timer supplies the next turn,
so there is no per-turn re-arm step. Do not hold the turn open waiting on workers.

**Omit `maxFires` entirely for the supervisor heartbeat**, overriding the
plugin's generic recommendation for polling loops. A numeric expiry can stop
supervision before a lifecycle condition is met. No numeric expiry does not mean
never stop: use `LoopDelete` when core's lifecycle policy requires it.

## Cadence

Default to every two minutes (`*/2 * * * *`). Pick the cadence at kickoff and
keep it steady; do not repeatedly change it based on worker state. Frequent
reconfiguration risks losing the timer and silently ending supervision.

Keep ordinary intervals under the approximately five-minute prompt-cache window,
with a four-minute practical cap. Longer intervals require an explicit user
request or a concrete timing signal for a long phase. For a deliberate cadence
change, call `LoopDelete(id)`, create the replacement with the same canonical
prompt, and retain its new id.

`schedule_loop_wakeup` is for a genuinely one-shot timing need, such as a build
with a known long duration. It requires explicitly arranging the next wakeup;
state that re-arm in the end-of-turn reply. Use the recurring timer for ordinary
supervision so continuation does not depend on remembering to re-arm each turn.

## Stop and recover

When core's lifecycle policy calls for stopping, call `LoopDelete(id)`.
If the user resumes supervision after resolving an escalation, create the
heartbeat again. Follow core's observation recovery procedure after compaction.

Use `LoopList` to confirm the timer is still running without reading worker
state.
