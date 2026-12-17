# Optional Codex Stop-hook scheduler

Use this only when the user chooses the hook-based strategy. Keep it disabled
for Goal-mode supervision so two mechanisms do not drive the same assignment.
The bundled `codex-heartbeat` script uses a global,
asynchronous `Stop` hook. Install the hook once with `codex-heartbeat install`,
then review and trust it through Codex `/hooks`. Sessions must load the hook
before they can use it. Installation preserves existing hooks and backs up
`$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`).

Any session that has loaded the hook can opt in when assigned supervision:

```bash
codex-heartbeat start "$CODEX_THREAD_ID" --interval 180
codex-heartbeat status "$CODEX_THREAD_ID"
codex-heartbeat list
codex-heartbeat stop "$CODEX_THREAD_ID"
```

The session ID defaults to `CODEX_THREAD_ID` when omitted. `start` enables the
next Stop hook; it does not send a prompt immediately. Each Stop schedules one
delayed canonical heartbeat via `codex queue`. Stops occurring within the interval
since the last scheduling are ignored. This is a delay after a completed turn,
not a fixed cron cadence; there is no catch-up for time spent working.

The hook checks opt-in state again after the delay. `stop` invalidates pending
delays; it cannot retract a message already queued. Changing the interval also
invalidates the pending delay. Repeating `start` with the same interval preserves
it. State and the last queue result live in `codex-heartbeats/` under the supervisr
state root (`CODEX_HEARTBEAT_STATE_ROOT` can override this directory).

The hook does not inspect busy/idle status or terminal liveness. If another turn starts
during the delay, delivery can queue behind that turn. Codex owns the background
hook process and cancels it when the session ends. Disable heartbeats before
ending the supervision assignment, under the lifecycle conditions in [core.md](../core.md). Queue failures are recorded by `status` and are not retried by the hook.

