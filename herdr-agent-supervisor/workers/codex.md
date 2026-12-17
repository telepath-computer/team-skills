# Worker — Codex (herdr)

OpenAI Codex CLI as a supervised herdr-core agent.

## 1. Launch and identity

Launch with `supervisr dispatch <name> --kind codex`. Default flags: `--no-daemon --yolo -m gpt-6.2-astra -c model_reasoning_effort=xhigh` (`--no-daemon` keeps its commands in its own terminal's environment even when a shared Codex daemon is running; `--yolo` = `--dangerously-bypass-approvals-and-sandbox`; override model with `--model`, effort with `--effort`). Codex accepts a positional first prompt, but `dispatch` handles the first prompt after readiness like the other kinds.

**Session id / transcript.** supervisr reads the session id from the rollout file the Codex process keeps open — its main thread's, not a sub-agent thread's (a sub-agent's `session_meta` carries `parent_thread_id`). Rollout at `~/.codex/sessions/YYYY/MM/DD/rollout-<ISO-ts>-<session-id>.jsonl`; the first line is `session_meta` with `payload.id`/`payload.cwd`. Codex does not create the rollout until its first prompt, so a fresh Codex shows no session until then.

**Startup.** Codex started with `--yolo` does not ask to trust a directory. herdr-core refuses to type into a Codex whose startup screen is still animating ("still starting: its output has not settled"); `supervisr send` retries that for up to a minute, so the first prompt waits for the banner instead of failing.

## 2. Send a message

`supervisr send <name> "<message>"` pastes the message and presses Enter (`hc send`); `--wait` waits for the turn that message started. Same honest-error surfacing as the other kinds (blocked / not ready / no turn started).

## 3. Read state

- **Persisted:** `supervisr watch <name>` reads the rollout. Entry shapes: `event_msg` (`task_started`, `task_complete`, `context_compacted`), `response_item` (`message`, `reasoning` → intent, `*_call`/`*_call_output` → tool call/result), `compacted`. Addressed by raw line index (`codex-r<N>`).
- **Live:** `supervisr screen <name>` for anomaly/liveness only.
- **Busy/idle** from rollout turn-state merged with the status Codex reports to herdr-core.

## 4. Measure context fill

Codex publishes context **in-band** — no sidecar needed. `supervisr status`/`sweep` read the most recent `event_msg` of type `token_count`:
- used = `info.last_token_usage.input_tokens` (this already **includes** cached input tokens — do NOT add `cached_input_tokens` on top),
- window = `info.model_context_window`.

If you only want the cumulative-across-turns count it is `info.total_token_usage.input_tokens`, but for staging decisions the per-turn prompt size is what matters and is what supervisr reports.

## 5. `/compact`

Codex can persist `event_msg.context_compacted` and `compacted` entries;
`supervisr watch` renders both as compaction markers. Context usage remains unknown
after a marker until a fresh token count arrives. Use the isolated `/compact`
submission and orientation procedure in `core.md`, checking live readiness before
sending orientation. Never re-send `/compact` to test completion. Codex may also
auto-compact near its window limit; use the reported window for the active model
when deciding whether an idle breakpoint warrants compaction.

## 6. Quirks

- **Rollouts are date-bucketed** — a session that spans midnight produces a second file. supervisr re-resolves to the newest file carrying the session id, and `watch` asks for a `--reset` rather than silently jumping files.
- **Linear, no branch model** — simpler than pi's tree.
- **cwd identity.** Codex binds sessions by cwd (its rollout carries `payload.cwd`), so the recommended topology launches a codex worker **inside its own worktree** (unlike claude/pi, which home in the parent). supervisr finds the session from the process, so this matters less, but keep codex workers in distinct folders to be safe. `dispatch --worktree` (which starts the worker in the worktree) satisfies this naturally.
- **Submission after a startup banner** — an "update available" banner can consume the first keystrokes; `supervisr send` retries while herdr-core reports that the startup output has not settled.

## 7. Done signals

- `event_msg.task_complete` for the active turn; final assistant `response_item.message`; `supervisr status` `turn=idle` and status `done`/`idle`.
- Assistant messages with `phase: commentary` are progress within an active turn.
  They are not completion signals; `supervisr` keeps the transcript verdict busy.

## Reviewer assignments

Launch a reviewer with the same `--kind codex` transport and give it the review
target and scope explicitly. The role comes from its assignment; there is no
separate reviewer agent kind. State whether it should only report findings or may
also edit files. A review-only assignment does not change dispatch's `--yolo`
permission defaults. The reviewer ends its turn with findings and validation
limits; the supervisor relays findings and directs implementation.

## 8. Stepping away / resume

herdr-core keeps the terminal running while nobody is attached. To end a worker and bring it back later, `supervisr stop <name> --close` prints its session id and `supervisr resume <id>` restarts it with `codex resume`, the launch defaults, and its folder, model and effort. (`codex exec resume <thread-id>` remains available for a one-shot supervisor verification query outside the TUI.)

## 9. Kickoff facts (Codex)

Do not append a fixed harness checklist. If it matters to the assignment, Codex is running with `--yolo`, and the supervisor reads its rollout through supervisr. Ask for a clear final report only when the assignment would otherwise lack a reliable done signal; `task_complete` plus assistant text is the normal signal.
