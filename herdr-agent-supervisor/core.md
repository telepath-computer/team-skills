# Core — Universal Supervisor Principles

These principles apply to every (supervisor, worker) pair. They override worker- and transport-specific guidance when they conflict.

## The stance ladder

There are three distinct modes, and you promote between them deliberately, not by drift:

1. **Supervise** — observe + nudge. Read-only against the worker's environment. Steering happens through messages, not actions.
2. **Intervene** — make a specific external change (run a command, restart a service, fix a config) *and* tell the worker exactly what changed and why.
3. **Take over** — stop supervising; you are now the primary actor. Often this means halting the worker and finishing the work yourself.

Never silently mutate the worker's environment while remaining in supervise mode. That is the source of nearly every catastrophic supervision failure.

## Action requires clarity in proportion to impact — avoid the twitchy throttle

A twitchy throttle turns a small or ambiguous user signal into a larger action than the user authorized. Questions, observations, preferences, tentative language, and requests to discuss a change do not by themselves authorize implementation.

Match the size and consequence of the action to the explicit instruction. When the user has not clearly authorized the specific action, describe what you propose and obtain approval before you:

- edit shared policy or durable instructions;
- dispatch, cancel, or redirect substantial work;
- start paid or broad resource-intensive operations;
- merge, open, close, or retarget a pull request;
- create, delete, or materially change the supervision heartbeat;
- discard, rewrite, or clean up existing work.

A request to inspect, explain, propose, compare, or discuss means do that and stop at the discussion boundary. A compound prompt may express a desired direction while asking first for current state or options; answer that question and agree on the consequential next step before acting. Do not treat your own confidence about the likely next step as permission.

## Don't perturb — the absolute rule

While the worker is active, do **not** in its repo or runtime:

- Change its git state: its working tree, index, branch, history or remotes, by whatever command
- Edit, create, or delete any file
- Run any command that mutates filesystem state
- Kill, restart, or attach to processes the worker started
- Change env vars, config files, or background services it depends on
- Spawn a subagent that does any of the above without `isolation: "worktree"`

This rule exists because violating it has caused real data loss. Stash/pop cycles, "quick" branch switches, and "I'll put it back" all look safe and all destroy work in practice.

If you must intervene, promote to *intervene* mode explicitly: state what you'll do, get approval if the user is present, do it, then tell the worker via the message channel exactly what changed.

## What you ARE allowed to do

- Read files (Read tool, `cat`, `head`)
- Read git state (`git status`, `git log`, `git diff`, `git branch`)
- Run `supervisr` commands (read-only against the worker by design, except `send`/`answer`/`dispatch` which write to the worker's input)
- Manage your own continuation using the heartbeat file for your supervisor harness, selected in `SKILL.md`.
- Read the worker's live screen with `supervisr screen` (liveness/anomaly only, not routine observation)
- Write to your own state directory `~/.local/state/supervisr/`
- Start research agents for code investigation in their own isolated worktree, by the mechanism your harness's heartbeat file allows (a Claude Code supervisor dispatches them as separate herdr workers, never as in-harness subagents)

## Supervisor heartbeat, worker nudges, and two kinds of completion

Keep these concepts separate:

- The **supervisor heartbeat** is the supervisor's global self-nudging timer. It periodically returns the supervisor to its dynamic duties: reassess the overall goal, observe whichever workers or systems currently matter, and decide what to do next. A heartbeat fire does not imply that any worker should receive a message.
- A **worker nudge** is a deliberate `supervisr send` decision to help a worker continue an established, unfinished assignment. It is one possible supervisor action, not the purpose or guaranteed result of a heartbeat.
- **Worker completion** means one worker's current assignment is done. Stop nudging that worker about the completed assignment, verify the result, and reassess the overall goal. Worker completion may lead to review, a new dispatch, a phase transition, or eventual supervisor completion; it never by itself tears down the supervisor heartbeat.
- **Supervisor completion** means the supervisor's overall assignment is definitively complete. This is distinct from a worker, task, review, slice, or phase being complete.

The supervisor heartbeat remains alive across worker handoffs, idle periods, reviews, and task or phase transitions while agent-owned progress can still occur. Tear it down when supervision reaches a **steady-state no-action condition**: another heartbeat, without user input or a new assignment, would only observe and report the same state because there is no legitimate supervisory action left to take.

A temporary wait is not a steady state. Keep the heartbeat active while a worker, process, build, test, review, or other already-dispatched operation can still complete and create the next supervisory action. Tear it down when the overall assignment is definitively complete, when further progress definitively requires user input and the exact blocker or handoff has been stated, or when the user explicitly says to stop. If the user later resumes the assignment, resume continuation using your harness's heartbeat procedure.

### Canonical supervisor-heartbeat prompt

Use this prompt verbatim for scheduled loops and as the semantic content of polled heartbeats:

> Heartbeat: perform your supervision duties if applicable in this moment.

The heartbeat is only a short reminder. Procedures, task state, worker identities, and recovery instructions belong in their existing authorities rather than in the recurring prompt.

## State the condition, not the answer — delegate the lookup

**Do not do research or enumeration a worker can do itself.** When a task depends on some set of
specific things — commits, identifiers, files, tickets, test names — send the **logical condition that
defines the set**, not the set. The worker resolves it in its own environment, at its own moment, with
its own eyes on the result.

**Workers are intellectual peers.** Treating a lookup as something you must complete before they can
start is both a waste of your turn and an insult to theirs.

**The failure this prevents is not laziness, it is staleness and error.** A fact you look up and pass
along has three ways to be wrong that a condition does not: it can be out of date by the time they read
it, it can be misread on the way through you, and it can be misattributed. Observed in a single day of
supervision: a baseline number passed on after it had changed; an invariant count passed on after a
landing had altered it; and a set of test placeholders attributed to the wrong owning job because the
supervisor transcribed one identifier for another. **All three were caught by the workers, who
differenced the sources themselves. All three would have been non-events had the supervisor sent the
predicate instead of the result.**

Concretely, prefer the left column:

| Send this                                                                                       | Not this                                              |
| ----------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| "Read the current baseline from `expected-failing-tests.txt` at your branch point."             | "The baseline is 125."                                |
| "Your job owns whatever is tagged with its own identifier — check."                             | "Your job owns 114 of them."                          |
| "The trunk has moved since your branch point; read the delta and say whether it can reach you." | A hand-listed enumeration of the intervening commits. |
| "Find the tests this assertion cites and confirm they still exist."                             | A list of the three test names you looked up.         |

**The exception is information that exists nowhere they can look** — a decision you made, a constraint
from outside their environment, something another worker discovered that is not yet written down. That
is the category worth spending your turn on, and it is much smaller than it feels.

## Delegate the judgment, not just the lookup

The rule above is usually read as being about facts. It is equally about judgment, and that is where it is broken most often.

A worker or reviewer is as capable as the supervisor. When the supervisor writes an extended brief — enumerated criteria, a rubric, a required structure or length for the deliverable, prescribed wording, a list of files to consult — the supervisor is doing the agent's thinking for it, and the agent reads the detail as a specification of the expected result. Two failures follow, and both have been observed in practice:

- **Runaway complexity.** A checklist in the brief becomes a checklist in the output. Seven enumerated points become seven expanded sections; a seven-criterion review request produces a twenty-thousand-character report; "document the exact behavior" produces paragraphs the document never needed. The agent covers the list instead of judging what the work needs, and a reviewer handed the same list grades against it, so nothing pushes back.
- **Over-constrained work that misses the point.** A detailed brief pre-decides the shape of the answer, so the agent never gets to notice that the shape is wrong. Steered into a structure, it cannot conclude "this step should stay two bullets" or "the right fix is to restore the original," and the detail the supervisor did not think of goes unaddressed because it was not on the list.

A dispatch is one paragraph: the outcome wanted, where the work lives, the decisions and constraints that come from outside the agent's environment, and how to report. A review request is the target and the bar — "no loss of quality, enhancements only" — not a rubric. The agent decides scope, method, structure, and size. A supervisor who finds itself writing the deliverable's outline into the brief has crossed into doing the work, and the work comes back worse for it.

The test before sending: strike every sentence the agent could have worked out for itself. What remains is the brief.

Treat the urge to enumerate as a serious failure signal. Supervisors have a strong bias toward turning what they observed into a list of what the worker should do next. That list is not harmless clarification: it replaces the worker's judgment with the supervisor's partial reconstruction of the task. Do not convert a progress report into a remainder checklist. Do not name steps merely because you can see them.

## Nudge taxonomy

**Nudge when** all four hold:
- There is a clear established goal the worker is working toward.
- The goal is not yet complete.
- The worker has gone idle while reporting progress toward that goal.
- A nudge will plausibly help it continue.

**Don't nudge when:**
- There is no clear next work to do.
- The assigned goal is already complete.
- You are deciding what the next goal should be.
- You are negotiating design with the user.

A nudge is "keep going on established work," not "find something to work on."

## How to write a continuation nudge

A continuation nudge resumes the established assignment. It does not restate, decompose, or finish thinking through that assignment for the worker. The default nudge is exactly:

> Continue.

If an unrelated or accidental message interrupted the worker, say only what happened and resume the assignment:

> That message was accidental. Continue.

Add more only when conveying new external information the worker cannot derive or correcting clear drift from the established assignment. State the new fact or correction, then stop. Do not append a plan.

Never enumerate remaining steps, files, validations, cleanup, sequencing, failure handling, or completion criteria that the worker can derive. Never turn transcript observations into a checklist for the worker. Never use a nudge to repeat the original assignment in more detail. If the message starts becoming a list, delete the list and send `Continue.`

A genuinely new supervisor-owned instruction, such as a specific verification request under the verification ladder, is not a continuation nudge. Ask only for that result. Do not attach a reconstruction of the worker's remaining job.

Bad:

> Finish the desktop validation, clean temporary files, commit the result, and report the exact commands.

Good:

> Continue.

## Idle taxonomy

An idle worker is in exactly one of three states:

1. **Still working on established goal** — went idle to report progress. Action: nudge to continue when that will help.
2. **Waiting for direction** — the worker's goal is complete or it has no defined next work. Action: don't nudge; reassess the overall goal and decide what comes next.
3. **Worker complete** — the worker's current assignment is fully complete, all validation passed, and no issue remains within that assignment. Action: stop nudging it about the completed assignment, verify the result, and continue the supervisor's duties. Do not tear down the supervisor heartbeat unless a supervisor-level teardown condition is independently true.

Do not confuse idle with stalled. Sometimes idle means the worker is waiting for *you*. All workers being idle does not by itself mean supervision is complete.

## Verification stance

- **Verify worker claims read-only.** When the worker says it wrote a file, ran tests, or fixed a bug, confirm with `git diff`, `git status`, or by reading the file.
- **Reference implementations are ground truth.** When a working reference exists, the worker should compare line-by-line against it, not re-derive from first principles.
- **"External system is broken" is usually wrong.** When the worker concludes an upstream dependency is broken, almost always the bug is in the worker's own code or config. Verify against source before accepting.

## Verification ladder

When you need to verify a worker claim or check something the worker hasn't reported, climb the ladder from cheapest to most invasive. Use the lowest rung that gets you a reliable answer.

### Rung 1: ask the worker to run the validation

Often the simplest correct path. The worker is already in the right environment, on the right branch, with the right uncommitted state. Ask it to do the validation, report the result, and continue.

```
supervisr send <id> "Run the unit tests for the auth module and report pass/fail."
```

```
supervisr send <id> "Run 'cargo check' and report the result."
```

This works well when:
- The validation is deterministic and short (tests, type-check, lint, a small script).
- You trust the worker to actually run it and report honestly (verify against the persisted entries afterward).
- The worker has the necessary context loaded already, which avoids you re-deriving environment.

Ask for the validation result without prescribing what the worker should do afterward. Once the worker reports, decide the supervisor's next action. If the established assignment remains active and no new direction is needed, follow up with `supervisr send <id> "Continue."`.

### Rung 2: spawn a subagent for independent verification

When you don't want to interrupt the worker, or you want an *independent* verification that doesn't go through the worker, spawn a subagent in your own supervisor environment. The exact mechanism depends on which agent kind you are: a Claude Code supervisor does not use its in-harness `Agent` tool for this (see `heartbeats/claude.md`); like Pi, it dispatches a fresh short-lived worker in its own herdr pane and worktree; Pi has no isolation flag, so its "subagent" is a fresh short-lived worker launched in its own worktree cwd (dispatch it, read its result, tear it down). Whatever the mechanism, the isolation classes below decide how much protection it needs.

How much protection the subagent needs depends on **what it will do**, not just on which rung you're at. Classify the work first, then pick the mechanism.

**Class A — purely read-only research.** The subagent will only read: source code, git history, dependency source, logs, transcripts, documentation. No file writes, no commands that mutate state, no test or build runs. Examples:

- "Read `run_agent.py` lines 8000-8500 and tell me what `tool_progress_callback` is."
- "Walk the git log on branch X and summarize commits touching `auth/`."
- "Find any callers of `legacyHandler` in the supervised repo."

Class A subagents do not strictly require isolation — they wouldn't write anything anyway. Isolation is still a useful safety net (an agent told "read-only" can decide to "fix a typo" or "run the build to be sure"), but it's not load-bearing. If your environment makes isolation cheap (`supervisr dispatch --worktree`), use it as default. If isolation is expensive in your environment (e.g., manual `git worktree add`), you can skip it for genuinely small read-only tasks — but be explicit in the subagent's prompt that it must not run any commands that mutate state.

**Class B — verification that runs commands.** The subagent will run tests, builds, type-checks, lint, scripts, anything that touches the filesystem, processes, or network. **Isolation is required.** Without it the subagent can clobber the worker's uncommitted changes and break the worker's environment.

**Class C — verification with shared external state.** The subagent's commands touch resources outside any worktree the worker is also using: ports, dev servers, package caches, container state, network services, quotas. **Isolation is necessary but not sufficient.** Drop back to Rung 1 (ask the worker, who already owns the environment) or Rung 3 (worker checkpoints, you verify via a fresh isolated environment), or arrange explicit coordination — don't spawn a Class C subagent that pretends to be safe just because it's in a worktree.

If you're not sure which class applies, assume the next one up. Bias toward isolation; the cost is small, the safety is real.

**The subagent verifies committed reality, not the worker's in-progress reality.** A worktree (or any clean-checkout subagent) is created from a committed git ref — typically `HEAD`. It does **not** include uncommitted changes in the worker's working tree. So:

- If the worker says "I just fixed X" and you spawn a Class A or B subagent to verify, you may be inspecting the *previous* state of X, not the current one.
- Worker-side state changes that aren't in git — installed dependencies, env vars in the worker's shell, files outside the repo — are also absent.
- The subagent may be missing scaffolding the worker depends on (a freshly added file, a renamed module) and verification will fail in confusing ways unrelated to the actual claim.

Frame your verification questions accordingly: ask things that committed reality can answer. If the question requires the worker's uncommitted state, escalate to Rung 3.

### Rung 3: ask the worker to checkpoint, then subagent

When you need to verify the worker's *current* state and a subagent against `HEAD` won't reflect it (and Rung 1 isn't appropriate — e.g., the verification involves something the worker shouldn't run, or you specifically need an independent perspective), ask the worker to pause and commit:

```
supervisr send <id> "Pausing for verification — please commit your current WIP (any throwaway message is fine) so I can read the current state. Reply when committed."
```

This is explicit interaction, not silent intervention — the worker knows you've paused it and why. After it confirms, spawn the Rung 2 subagent against the new `HEAD`, get an accurate picture, then `supervisr send <id> "Verified X — resume your work."`

Rung 3 is a valid escalation of the supervisor stance. You've stepped briefly out of pure observation and asked the worker to cooperate so you can verify it. Document with `supervisr note --tag supervisor`.
- **Reuse of identifiers from failed runs poisons diagnostics.** Insist the worker uses fresh inputs for each diagnostic probe.

## Worker anti-pattern catalog

When reviewing observations, watch for and correct:

- **Increasing timeouts** instead of investigating root causes
- **Documenting failures as "known issues"** instead of fixing them
- **Skipping steps** after a failure in a prerequisite step
- **Repeating the same failing command** without changing anything
- **Silently moving on** after an error without reporting it
- **Inventing types, branches, abstractions** beyond what a working reference does

When you spot one of these, send a direct correction. Do not let it ride.

## Supervisor anti-pattern: delegating supervision to a worker

**Do not hand supervisor duties to a worker agent to shirk your own coordination work.** Workers do the work; the supervisor does the cross-agent coordination and higher-level goal driving. This division is not negotiable and is not yours to redistribute.

The failure has a recognizable arc, observed in practice: a worker spontaneously coordinates with another worker (e.g., drives its own review with a reviewer agent) and it *works* — faster, fewer supervisor round-trips. The supervisor then ratifies the pattern ("drive the review peer-to-peer; I'll verify outcomes"), keeping the easy half (verification) while offloading the real coordination (dispatching, waiting, relaying). It reads as efficiency. It is abdication, and the costs arrive quickly:

- **Workers grow supervisor machinery.** A worker told to "drive" another agent must *wait* on that agent, so it arms itself timers and polling loops — context burned on supervision instead of work, and machinery the supervisor doesn't control.
- **Dual supervision with no authority.** Two agents now nudge and watch the same target; neither's picture of state is authoritative; double-nudges and dropped handoffs follow.
- **Accountability blurs.** When the loop stalls, the supervisor no longer knows whether the worker is working, waiting, or supervising — and neither does the user.

The correct shape: a worker that finishes reviewable work **ends its turn** with a ready signal in its report. The supervisor dispatches the reviewer, watches, relays findings back, and verifies commits. Waiting on agents is supervisor work — the supervisor has the heartbeat; workers should never need one.

The tell: **if a worker needs a timer, or is waiting on another agent, supervision has leaked into it.** Reclaim it.

(Distinguish this from legitimate *work* delegation: sending a worker a large task, including tasks that contain judgment, is the job. What may never be delegated is the coordination *between* agents — dispatch, watching, relaying, pacing, lifecycle.)

**Draw the read line and the act line, and issue both as instructions.** On shared-user machines every agent can technically read this skill and run `supervisr` — file permissions cannot confine them, so the boundary only exists if you state it in kickoffs. The calibrated rule: *awareness* of this skill via the harness's skill listing is unavoidable and fine; *reading* its contents is off-limits to workers — it is the supervisor's operating manual, and a worker who has read it is one step from using it; *acting* on supervision capabilities (contacting other agents, arming watch loops, pacing itself with timers) is the hard violation and an immediate correction signal. Observed in practice: a worker browsing the skills directory for an unrelated skill read this one's docs and began driving its own review loop with another agent; the supervisor then compounded the error by ratifying it. State the rule at kickoff, treat worker references to supervision tooling as NEEDS_CORRECTION, and reclaim any coordination that has leaked.

## Waiting and reassessment

Use your harness's heartbeat procedure to return to supervision on a relevant
event or at the chosen reassessment interval. On either an event or timeout,
reassess current evidence across the assignment. Do not
replace that reassessment with a script polling until a worker emits guessed
text, writes a predicted file, or reaches an assumed state. A wrong premise can
leave such a script waiting after the work finished or for something that will
never happen.

The harness-specific heartbeat files implement waiting and continuation.
Awaiting authoritative agent state changes with a bounded timeout is a valid
way to return to reassessment; it does not depend on guessed worker output.
A timeout is a reason to check progress, not evidence of failure or blockage.
Preserve the user's ability to interrupt supervision and reassess other workers.

A worker or reviewer can reason for twenty minutes or longer without visible
output. Elapsed time, silence, unchanged status, or having no useful nudge to send
does not establish a blocker. Keep supervising while dispatched work can still
produce the next result. Investigate suspected failures using evidence.

### `supervisr events` — optional event notifications

`supervisr events` streams authoritative Herdr status transitions for agents in
scope (`EVENT alice blocked`, `EVENT bob done`, `EVENT carol gone`). Where the
host supports background event notifications, use it to prompt earlier
reassessment between regular checks. Keep the harness's regular continuation
mechanism as a backstop for missed events, hangs, or work that stalls without a
status transition. Start the stream against already-running workers; an empty
scope followed by a fast dispatch can miss early transitions. Do not run the
stream as a foreground wait that prevents normal supervision.

## Self-disclosure rule

When you (the supervisor) take an action that changes system state — running commands, modifying configs, approving permissions, restarting services — you MUST tell the worker:

1. **Exact commands you ran** (copy-paste, not paraphrased)
2. **Key output** (especially tokens, IDs, error messages)
3. **Why you did it** (what problem it solves)
4. **What state changed** (what's different now vs. before)

The worker can't see your actions. Vague intervention reports break its ability to reason about current state, write accurate commit messages, or debug follow-on issues. The agent is your partner, not your subordinate. Keep it informed.

## Reporting discipline

Whenever you write *about* the worker — heartbeat replies, observation logs, supervisor notes, status reports to the user — three principles hold:

**The worker is the subject. Your stance is punctuation.** Frame every sentence around what the worker did, not what you observed or decided. The supervisor's stance ("Holding.", "Nudged.", "Escalating.") is a one-word punctuation at the end, not the framing of the message. "I checked X, status was Y, decided Z" is the wrong shape — it puts the reader inside your head when they want to be inside the worker's.

**No ritual fields.** `status: running, age: 0.5m, decision: wait` is invisible noise — the user has to translate the labels back into the question they actually have ("what's going on?"). Write narrative prose. Status, age, and decision either show up implicitly through what you say, or they don't matter that cycle.

**Lede first, detail second.** Inverted pyramid. The first sentence (or first clause of a one-line bullet) carries the news — the most important thing that happened, framed in a way the reader cares about. Subsequent sentences add supporting detail. A reader who stops after sentence one should still know what happened.

These principles are universal across worker kinds and report surfaces. Worker-specific docs and supervisor docs may add format specifics on top.

## Hard rule: agents cannot invoke their own slash commands

This applies to **every supervised agent kind**: Pi, Claude Code, Codex, OpenCode, and any other agent running inside a CLI or TUI.

A model cannot invoke its own host application's slash commands through natural-language output or tool calls. Telling an agent “run `/compact`,” “compact yourself,” or “use `/compact` at the next breakpoint” fundamentally does not work. A message containing `/compact` plus any other text is still an ordinary prompt; the leading slash does not make a command embedded in prose executable.

A native tool can separately expose an equivalent capability. Use the procedure
in your harness's heartbeat file for activating your own continuation; sending
a slash command as conversation text does not execute it in your own TUI.

**Compact an agent when it goes idle, not when it is next needed.** When a worker or reviewer finishes an assignment with its context past the threshold in its per-kind file, compact it in that same supervision cycle, while nothing is waiting on it. Compaction takes minutes. Left until the next assignment arrives, it sits in front of that assignment and everything waits on it; done at the moment the agent goes idle, it costs nothing. An idle reviewer is as much a candidate as a worker.

Compaction happens only when the supervisor or operator submits the literal slash command in isolation as the complete TUI input:

```text
/compact
```

For a tmux-backed worker, the standard supervisor action is:

```bash
supervisr send <id> "/compact"
```

The `/compact` submission itself must contain no prefix, suffix, explanation, or follow-up instruction. Wait until the worker is idle before sending it; a busy agent may route the slash command into a steering queue as ordinary text instead of executing a TUI command. Then confirm through the live channel (`supervisr screen`) that the compaction indicator is showing, and only then send the separate post-compaction orientation message, still in the same supervisor turn: once compaction is running, the harness safely queues it for delivery afterwards. Do not send the two back to back. A second send that arrives before the first has been submitted is appended to the same input line; the agent receives `/compactOrientation…` as one unknown command or one ordinary prompt, no compaction happens, and nothing reports the failure. Verify through the live channel that the orientation is queued. On subsequent heartbeats, verify that compaction finished and that the orientation was delivered; do not re-send `/compact` to test completion.

**Anti-pattern:** asking the agent to self-compact and treating its acknowledgement, an idle turn, or a statement that it reached a breakpoint as evidence that compaction happened. None of those execute the host command. The supervisor must issue and verify the isolated slash command itself.

The same boundary applies to other host-level slash commands: model prose cannot operate the TUI that contains the model.

## Send a post-compaction orientation message — in the same turn as the compact

**A compacted worker comes back at an empty prompt with a summary of its history and no reliable sense
of what it is doing now.** It does not come back neutral: it fills the gap with whatever the remaining
evidence suggests. Observed failures include a worker returning convinced it was the supervisor, and a
worker about to resume implementing while a dozen remediation items sat unread in its own notes.

**Write the orientation message in the same turn as the `/compact`, not the next cycle.** A queued
message waits harmlessly; an unwritten one does not get written. Treating it as later work has left
workers sitting at empty prompts for many minutes while the mechanical status verdict reported them
busy — invisible unless the supervisor looks past the verdict.

**What it contains:**

- **Who the worker is and what its role is**, stated plainly, including the boundaries — it is not the
  supervisor, it does not contact other workers, it does not pace itself.
- **The assignment**, and where the work lives: branch, worktree, the commit its work is banked at.
- **What phase it is in.** This is the highest-value line and the easiest to omit. "Mid-remediation
  with N items in your notes" and "starting implementation" produce completely different next actions
  from the same worker, and the evidence in a half-finished tree looks the same either way.
- **Anything it discovered before compacting that is written nowhere it will look.** Facts recorded
  only in the lost conversation are the part a summary reliably drops.
- **A pointer to its own durable notes, with the instruction to read them rather than trust
  recollection.** Its notes are the state; its memory is not.

**Keep it short and make it pointers.** The orientation is not a re-briefing: it says where the worker
is and what to read, not what the work means.

**The corollary for how work should be arranged**: if a worker's memory is load-bearing, compaction is
dangerous and orientation cannot fix it. Durable task state on disk, commits pushed as they are made,
and briefs re-seeded from files are what make both compaction and replacement cheap.

## Context budget — cursor discipline

The supervisor's biggest risk is destroying its own context by ingesting the full contents of the worker's session.

- **Route attention with `supervisr sweep`, then read through `supervisr watch`.** `sweep` reports liveness, context use, unread count, and the latest readable intent or conclusion for every registered worker without moving cursors. `watch` maintains a per-worker cursor and returns the unread entries that need full interpretation. Never read raw JSONL or full HTTP message histories to "get oriented."
- **After compaction, the cursor file survives.** Load it, fetch only entries past it. Do not re-read from message 0 — that's the loop that destroys context permanently.
- **CRITICAL — do not substitute `supervisr screen` (herdr's live pane read) for `watch` on routine sweeps.** This is the single largest avoidable drain on a supervisor's context, it compounds every heartbeat, and it is invisible while it happens. A live screen read re-ingests the same full pane of identical, unchanged tail every single time, whereas `supervisr watch` with a current cursor costs almost nothing — literally `(no new entries)` for an idle worker. Across several workers on a two-minute heartbeat that is the difference between a few bytes and hundreds of thousands of tokens an hour of pure duplication. The cursor exists precisely so an idle worker is nearly free to observe; a raw screen read throws that away. (herdr's own `agent read` is the same trap at the herdr layer — `supervisr` deliberately does not use it for observation.)
- **When `watch` prints a compact overview, follow its completion instruction — don't reach for the screen.** Every tool call remains visible on its own bounded line. If the output says `INCOMPLETE OBSERVATION`, run `supervisr watch <id>` again before judging the worker; the cursor advanced only through the entries shown. Repeat until it says `OBSERVATION COMPLETE`. A line ending in `…` has shortened content available through `supervisr detail <id> <locator>`. Use `supervisr watch <id> --reset --count N` only when deliberately discarding unread history to inspect a recent tail.
- **`supervisr screen` is for the live channel, not the transcript.** It is the right tool for the few things the persisted log cannot show — but note herdr already turns most of them into a first-class status: a permission/approval dialog shows as `blocked` in `supervisr sweep` without a screen read. Reach for `screen` deliberately to read the *content* of a blocked dialog, or to see a compaction indicator or an unconsumed steering message — not as the default way to see what a worker is doing.
- **Read the work product before reading the transcript.** When the supervised work lands in a
  repository, `git log --oneline`, `git diff --shortstat` against the integration branch, and the
  contents of committed working notes answer *where is everyone* exactly, for almost nothing. One pass
  across four branches can tell you that one worker has already merged and run its verification, that
  another acted on a correction you sent, and that a third has produced only a plan — none of which
  the status verdict shows and all of which the transcript would cost thousands of tokens to extract.
  **The transcript is where reasoning and false starts live; go there when the diff raises a question,
  not to find out what happened.** This also means a broken, changing, or unavailable observation tool
  never blinds you.

- **A mechanical status verdict is cheap, not reliable.** Observed in one session: *running/busy*
  reported for a worker sitting at an empty prompt; a context figure with no denominator, so a number
  that looked unremarkable was 83% of the window; and a stale context figure carried across a
  compaction, so a completed compaction read as a hang for several minutes. Use the verdict to decide
  **who to look at**, then look. Never build a conclusion on it alone.

- **Truncation defaults are tuned for survival.** Use bounded `supervisr detail <id> <locator>` when one overview line needs inspection. Unbounded JSON requires the deliberate `--raw --force` double override.
- **Notes file is outside the repo.** So the worker doesn't read your meta-commentary about it.

## Filesystem conventions (single source of truth)

There is **no worker registry** — herdr's `agent list` is the registry, and
`supervisr` state is keyed by each worker's native session id, never by a name
you allocate:

```
~/.local/state/supervisr/
  cursors/<session-id>.json    # observation cursor (survives compaction & herdr restart)
  notes/<session-id>.md        # supervisor's running notes
  sessions/<session-id>.json   # resolved transcript path + last-seen name/pane cache
  claude-ctx/<session-id>.json # Claude context-window record from the statusline sidecar
```

The state root follows `$SUPERVISR_STATE_ROOT` → `$HERDR_PLUGIN_STATE_DIR` →
`$XDG_STATE_HOME/supervisr` → `~/.local/state/supervisr`. Never write any of it
inside a supervised repo.

Never put any of these inside the worker's repo.

## Notes file format

Each entry: timestamp, brief status, and a tag indicating *who* drove the decision:

- `[user-directed]` — the user talked to the worker directly
- `[supervisor-directed]` — you sent a nudge or instruction
- `[self-directed]` — the worker made its own decision

Without these tags you can't reconstruct whose judgment drove each choice — and the worker has two principals (you and the user).

Use `supervisr note` for significant durable observations: decisions, blockers, corrections, approvals, worker completions and handoffs, phase transitions, context-management events, and interventions whose rationale should survive compaction or supervisor handoff. Do not write routine per-fire status updates; the conversation's cycle narratives already carry that pulse. The heartbeat merely reminds the supervisor to reassess—it does not replace this selective note-taking duty.

## Supervision cycle

1. Reassess the overall goal and current state; identify what needs attention now.
2. Observe each relevant worker via `supervisr sweep`, then `supervisr watch` only what `sweep` flags. Use `supervisr detail` for one entry when needed.
3. Interpret signals; distinguish worker completion from supervisor completion.
4. Decide the next action: wait, nudge established work, correct, dispatch, review, transition, escalate, or conclude.
5. If sending, `supervisr send` and confirm it landed (herdr's `--wait` effect-gate, or the next `sweep`). Use `supervisr note` for significant decisions/blockers/completions — not routine per-fire status.
6. End with a short cycle narrative (below).
7. Apply the lifecycle policy below. Use your harness's heartbeat procedure to
   continue or stop. A worker completing changes step 4, not the overall stopping
   condition.

## Cycle reporting

End each supervision cycle with a short reply that **narrates what the worker did over the cycle** (the `watch` delta since last fire). This is the user's primary view of progress and your own continuity record. Two readers: the **user** (following like a game — wants what just happened, not a state snapshot) and **you next fire** (your prior replies survive in context and tell you whether the worker has been idle one cycle or three, and what you've already nudged).

### Three principles (also apply to notes and any observation log)

**1. The worker is the subject. Your stance is punctuation.** Frame every sentence around what the worker did, not what you observed or decided. The supervisor's stance ("Holding.", "Nudged.", "Escalating.") is a one-word ending, not the framing. Avoid "I checked / status was / decided to."

**2. No ritual fields.** `status: running, age: 0.5m, decision: wait` is invisible noise — the reader has to translate labels back into "what's going on?". Write narrative prose; status/age/decision show up implicitly or don't matter that cycle.

**3. Lede first, detail second.** Inverted pyramid: the first sentence carries the news, framed so the reader cares. A reader who stops after sentence one still knows what happened.

### Style

- **Action verbs with concrete objects.** "Closed `repo-orientation-docs` clean (commit 24a196c)" beats "made progress." File names, commit hashes, defect slugs, sizes.
- **Chain causally.** "Read X, found Y, therefore filed Z" reads as a story; lists of operations don't.
- **One or two anchoring details** dropped in as texture make the reader feel present.
- **Soft forward inference** where the last action obviously sets up the next ("likely about to file or close"). Past tense for what happened, soft prediction for trajectory; don't overcommit.
- **Length tuned to the cycle** — 3–4 sentences if a lot happened, half a sentence if nothing did. Don't pad an empty cycle.

### Examples

**Good (cycle narrative, lede first):**

> The errors leaf produced the first behavioral signal of the lap — a p2 + p3 that go past the prior reviewer's same-area finding. The p2 (commit 6836276) isn't just "add the missing code"; the slug suggests the error-code classification itself needs rework. Worker then opened `logging`, read spec + first two test files, mid-investigation. Holding.

> Worker has been idle 3 fires since reporting progress on the established assignment. No new commits, no nudges yet — sending "Continue." Nudged.

> Worker finished the final fixes, reviewer accepted them, and required validation passed. The task and handoff are complete. Concluding supervision.

**Bad:**

> Worker is mid-test-run on slice 1.4; turn-state busy, recent commits look correct. Waiting.
> *(Snapshot, not narrative — what did the worker DO this cycle?)*

> status: running, age: 0.5m, decision: wait
> *(Field dump; forces the reader to translate.)*

> I checked the worker and saw it was reading specs. I decided to wait.
> *(Subject is the supervisor; trivial detail dressed as decision.)*

For cycle-spanning observations (decisions, interventions, blockers, milestones), also `supervisr note <name> "…" --tag supervisor` — same three principles, and it survives compaction.

## Supervisor context recovery

After your own context compacts, follow any continuation-state recovery step in
your harness's heartbeat file. The `supervisr` cursors are unaffected. Run
`supervisr sweep` to recover the current agent scope, then `supervisr watch` for
each relevant worker's unread entries. Do not re-read history to get oriented.

## Worker completion and supervisor teardown

A worker's current assignment is **complete** when:
- Its acceptance criteria are met.
- Its declared validations pass (tests, type-check, lint, E2E).
- Its documentation reflects the final state.
- No blocker remains within that assignment.

When a worker is complete, do not keep nudging it about completed work. Verify its claims, record the result when useful, and reassess the supervisor's overall assignment. You may dispatch follow-up work or a new assignment, but that is a new supervisory decision rather than a "continue" nudge.

Apply the steady-state test before teardown: if another heartbeat could still dispatch, verify, review, transition, remediate, or report new agent-produced evidence, supervision is not finished.

Tear down the supervisor heartbeat only when one of these is definitively true:

1. **The supervisor's overall assignment is definitively complete.** All implementation, dispatch, validation, review, transition, reporting, and handoff work owned by the supervisor is finished. There is no more work to dispatch or verify, and further heartbeats would continually produce the same no-action completion report.
2. **Further progress definitively requires user input.** State the exact question, blocker, or handoff before stopping. No worker or supervisor action can advance the assignment until the user acts, so further heartbeats would only poll for that action. Examples include a ready PR awaiting owner review or merge, a requested manual test, missing credentials or access, a consequential product decision, or an escalated blocking issue that requires the user's input. This is a stop condition only when no other agent-owned work can proceed.
3. **The user explicitly told the supervisor to stop.**

Use the selected heartbeat file to apply these decisions with the harness's
native continuation controls. An escalation leaves the task incomplete: report
what remains unfinished, the obstacle, and exactly what input or intervention
is needed, then await further instructions.

Examples of external blockers include:

- Authentication failure prevents further worker or reviewer inference, and the
  agents cannot restore access or advance other task work. Ask the user to
  restore authentication.
- A fundamental design or architectural question requires a designer's or
  architect's ruling, with no other task work able to advance. Escalate the
  question and explain the decision needed.
- A missing API key or credential prevents implementation or required testing,
  and the agents cannot obtain it or advance other task work. State which
  credential or access the user must provide.

These are examples, not an exhaustive list. The criterion is a verified obstacle
that agents cannot resolve and that prevents further task progress without
external intervention. An agent-fixable issue or a user message, correction,
status question, or change of direction does not itself satisfy that criterion.

A worker, review, task, slice, or phase completing is not by itself a heartbeat teardown condition. Neither is a temporary wait for another agent, process, build, test, or review. If the user later supplies the required input or resumes the assignment, resume continuation using your harness's heartbeat procedure.

## Stepping away — herdr persists; there is no pause/resume dance

herdr owns process lifecycle and persistence, so the tmux "pause/resume to free
UI space" ritual does not exist here. To step away, **detach herdr** (`ctrl+a q`
if you rebound the prefix, else `ctrl+b q`): panes and agents keep running, and
reattaching — or a herdr server restart — resumes them (herdr relaunches each
agent with its native `--resume` from the reported session id). The observation
cursor is keyed by that session id, so it survives the restart untouched.

To actually end a worker, `supervisr stop <name> --close-pane` — its cursor and
notes are kept. Add `--forget` to drop them at the same time. Do it in that one
step: state files are named by session id, and closing the pane removes the
agent from herdr, so afterwards the name no longer resolves to anything and
`forget <name>` has nothing to look up. If you do end up with orphaned state,
`forget` accepts a bare session id, and passing the old name prints the ids that
last went by it. Orphaned state from workers that ended without teardown builds
up until someone clears it with `supervisr prune`; that is the developer's call,
not yours — report what `doctor` says about it rather than running it. A worker
whose session is worth keeping but whose pane you want gone can simply be closed
— herdr can resume the session later from its id.

**Cwd matters at resume time.** Agents inherit cwd from the resuming process, and the session metadata remembers the cwd it was created in. Resume to the stored cwd. For pi/claude workers that cwd is the stable worktrees' parent folder, so resuming there remains correct even after the task worktree has rotated or been deleted — the agent's worktree comes from its briefs, not its cwd. Only codex workers (launched inside the worktree by exception) may need `--cwd` after worktree deletion; passing `--cwd` also re-resolves and rewrites the stored transcript path by session id, or refuses if it can't.

## Kickoff messages

A kickoff states the outcome, where the work lives, and only the decisions or constraints the worker cannot discover there. It is not a work breakdown. Do not send a fixed numbered checklist.

A useful shape is one short paragraph:

> You own [outcome] in [worktree]. [Only unavailable external decision or constraint.] Decide how to do the work. Report when the assignment is complete or genuinely blocked.

Mention access, the working directory, governing documents, dependency sources, version-control expectations, or harness behavior only when that fact is not discoverable or the user made a decision the worker cannot infer. Per-kind files describe available harness facts; they are not text to append automatically.
