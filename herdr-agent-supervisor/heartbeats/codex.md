# Codex supervisor continuation

Required reading for supervisors running in Codex, alongside [core.md](../core.md).
Core owns supervision policy, lifecycle decisions, and reporting. This file owns
Codex activation, continuation, timing, and goal-status mechanics.

**Use native Goal mode for Codex supervision.** It continues an active goal after
a turn ends, so the supervisor can report a cycle and end its turn without losing
the assignment. Use one goal for the whole supervision assignment, spanning
workers, reviews, fixes, and handoffs.

The user's invocation of this supervision skill includes the request for Goal
mode on Codex. Call `create_goal` when the supervision assignment starts; do not
ask the user to repeat the request with `/goal` or the words "Goal mode". For
Protocol Alpha, setup remains idle and the user's later instruction to begin or
delegate triggers goal activation. Use `get_goal` to check whether the matching
supervision goal is already active, and verify activation before entering the
observation loop. Put the actual task in the goal text. Reading the skill for
inspection or maintenance does not start a goal. Resolve the scope of an existing
unrelated goal with the user rather than replacing it.

## Goal text

Use this wording with the task filled in:

> Supervise [task] to verified completion using the herdr-agent-supervisor skill
> procedures, including required review, validation, and handoffs. Remain the
> supervisor: observe, direct workers and reviewers, verify results, and handle
> handoffs. Mark the goal complete only when the task is verified complete.
> If a verified external obstacle prevents further progress and no worker or
> supervisor can resolve it or advance other task work, bring it to the user's
> attention: explain the blocker, what remains unfinished, and exactly what input
> or intervention is needed. Examples include an authentication failure preventing
> further worker or reviewer inference, a missing API key or credential required
> for implementation or testing, or a fundamental design or architectural question
> requiring a designer's or architect's ruling. Follow the native tool's blocked
> status requirements, mark the goal blocked, and await further instructions.
> Escalation does not complete the task or the goal. Keep the goal active while
> workers or reviewers are thinking or working, or tests or builds are running;
> even twenty minutes of reasoning or many quiet supervisor turns is a normal
> wait, not evidence of a blocker. When no immediate supervisory action remains,
> await relevant agents' Herdr state changes with a five-minute timeout by default.
> Use a shorter or longer timeout when the user requests it. Reassess the whole
> assignment on either an event or timeout; timeout alone is not a blocker.
> The user can press Escape to interrupt the supervisor for immediate input.
> Use Goal mode for continuation and keep codex-heartbeat disabled.

## Running and changing goal status

Follow the same observation, nudge, verification, and cycle-reporting rules as
every other supervisor. Goal mode changes how the supervisor continues; it does
not authorize taking over worker implementation or delegating supervision away.
Use the bounded await procedure below between observations. Goal mode supplies
continuation across turns; the await supplies the event wakeup and timeout within
a turn. Ending a turn with an active goal does not itself introduce a delay.

Apply core's lifecycle decisions using these native statuses:

- After verified completion and the required report, call
  `update_goal(status="complete")`.
- After establishing and escalating a blocker under core's policy, call
  `update_goal(status="blocked")` once the native requirements below are met,
  then await further instructions. This stops automatic continuation while
  preserving the unfinished goal.

The native tool currently requires the **same established blocker** to persist
for at least three consecutive goal turns, counting the original turn and
automatic continuations. Escalate when the blocker is established; do not delay
informing the user until the third turn. During the required reassessments, check
whether that obstacle remains and whether any meaningful work can proceed. Once
the threshold is met, mark the goal blocked instead of continuing to report it
indefinitely. After a user resumes a blocked goal, the tool requires a fresh
three-turn assessment if the same blocker recurs.

**Three quiet supervisor turns do not establish a blocker.** The threshold
applies only to an established obstacle under core's escalation policy. Working
or thinking agents remain a normal wait, even across many turns.

Pausing and resuming goal status are controlled by the user or system, not by
`update_goal`. After the user supplies the intervention and resumes the goal,
recover its status with `get_goal` and continue supervision. Do not replace an
unfinished blocked goal with a new goal or label it complete to bypass resumption.
Honor an explicit user stop instruction immediately.

After compaction, use `get_goal` to recover the objective and status, then follow
core's observation recovery procedure.

## Await agent state changes with a timeout

When no immediate supervisory action remains, use `supervisr wait` rather than
an unconditional sleep. The default maximum wait is five minutes (300 seconds);
use a shorter or longer timeout on user request.

```bash
supervisr wait <active-agent> --timeout 300
# When several agents have work in flight:
supervisr wait <active-worker> <active-reviewer> --timeout 300
```

Select agents whose next state change could require attention. The default wake
conditions are `idle`, `done`, or `blocked`; disappearance also returns control.
A state event is a cue to read and interpret the agent's report, not proof that
the task is complete. Include all relevant active agents so a wait on one does
not delay attention to another. Exclude idle standby agents: an already-settled
target can return immediately and cause a busy loop if repeatedly awaited.

Start the command with a short initial tool yield. If it returns a running
process/session id, await that same command using the host's process-wait tool;
if an enclosing tool call yields a running cell, await that cell. Do not launch
a second `supervisr wait` merely because the first tool call yielded. Respect
applicable host tool limits and developer-instruction exceptions for supervision
waits. Tool yields do not themselves mean the worker needs another progress check.

On an event or `TIMEOUT`, run core's supervision cycle: sweep the current scope,
read relevant transcript deltas, act where needed, and report. Then select the
current active targets and await again if no immediate action remains. `TIMEOUT`
(exit code 2) is the normal backstop for reassessment, not a worker deadline or
an established blocker. Other wait errors require checking current state before
retrying. The timeout bounds each await, not the duration of supervisory work
between awaits.

The user can press Escape to interrupt the supervisor for immediate processing.
Automatic interruption by an ordinary user message is not required for this
procedure. After interruption, handle the user's input and reassess before
waiting again. If the previous wait process is still running, reuse it when
appropriate or stop that wait before starting a replacement; do not accumulate
orphaned waits. Keep the goal active through normal waiting and apply the goal
status procedure above only when core's lifecycle conditions are met.

## Optional Stop-hook scheduler

Use the [Stop-hook scheduler](codex-stop-hook.md) only when the user explicitly
chooses it instead of Goal mode. It is not required reading for native Goal-mode
supervision. Keep it disabled while Goal mode drives the assignment.
