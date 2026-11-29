---
name: hill-climbing
description: Iterative improvement loop against a score. Each round measures or judges the current state, makes a change, keeps it only if the score improves without breaking guardrails, and stops at a target, plateau or budget. Use when the user asks to "hill climb", "iterate until it scores 10/10", polish a UI/UX until independent judges are satisfied, or make software faster, lighter or cheaper (latency, throughput, memory, binary size, token usage).
---

# Hill climbing

Hill climbing turns a fuzzy "make it better" into a loop with a number. Every round
produces a score, every kept change must raise it, and every rejected change is reverted.
The loop ends when the score reaches the target, stops improving, or the budget runs out.

The loop works inside the authority the task already has. It adds no deployment,
spending or access rights, and the usual review and CI rules still apply to the result.
Load agent-workflow for the surrounding task, review-delegation before launching judges or
workers, and chaldea for builds and benchmarks.

## 1. Frame the climb

Write these down before the first change. They go at the top of the ledger (section 5).

- **Objective**: one sentence, such as "settings page UX" or "cold start of `foo serve`".
- **Score**: what is measured and how. It is either judged (independent reviewers rate the
  artifact against a rubric) or measured (a benchmark command produces numbers). Section 2
  and section 3 cover each kind.
- **Direction and target**: higher or lower, and the value that ends the climb. For judged
  climbs the usual target is 10/10 from every judge in the same round. For measured climbs
  pick a concrete goal such as "p50 under 200 ms" or "30% fewer input tokens"; when the user
  gave none, use "until plateau" and say so.
- **Guardrails**: what must not get worse. Tests and CI always stay green. Name the other
  metrics that must stay within a tolerance, such as "memory may not grow more than 5%"
  while optimizing latency, or "answer quality eval may not drop" while cutting tokens.
- **Budget**: maximum rounds (default 8 for judged climbs, 15 for measured ones), plus any
  time, token or quota ceiling from the task. Conserve Claude quota as review-delegation
  describes.
- **Scope**: which files, components or flows may change. Changes outside scope are notes
  for later, not steps in the climb.

Record the baseline score before changing anything. Without a baseline there is no climb.

## 2. Judged scores (UX, visuals, writing, API design)

A judged score comes from independent reviewers who rate the artifact on a 0 to 10 scale
and list the issues that cost points.

Choose judges by what is being judged:

- Visuals and UX: Astra (Codex provider) and Claude Fable. Use both when quota allows.
- Technical design, code readability, API shape: Sol and Antigravity Neon.
- Prefer at least one judge on a different provider from whoever makes the changes.

Launch every judge through T3 `delegate_task` as described in review-delegation, with a
fresh context each round. Never continue a judge thread with `t3_thread_send`: a judge that
remembers its earlier score anchors on it.

Keep the inputs identical across rounds so scores are comparable:

- The same rubric, word for word (template below).
- The same capture set: screenshots at fixed viewports and themes (for example 1440x900 and
  390x844, light and dark), or a URL plus the same list of user flows to walk through.
  Capture with the preview tools or a headless browser script, and keep captures under
  the task's scratch directory, `~/.cache/<task>/round-N/`.
- No change log and no earlier scores. The judge sees the artifact, not the story.

Take the minimum across judges as the round's score, not the mean. A 10 from one judge and
a 7 from another is a 7. Issues from all judges go into one deduplicated list.

Judges are noisy. Treat a change of one point or less as noise unless the cited issues
explain it. Before declaring the target reached, require the target score from every judge
in one round, and confirm with a second fresh round when the first 10 arrives after a jump
of more than two points.

### Judge brief template

```text
You are rating <artifact> for <audience and purpose>.
Inputs: <capture paths or URL>, flows to try: <list>.
Rubric, each scored 0-10: <criteria, e.g. clarity of primary action, visual hierarchy,
  consistency, feedback and error states, accessibility (contrast, focus, labels),
  responsiveness at both viewports, polish>.
Overall score: 0-10, where 10 means you would ship it unchanged and could not name a
  concrete improvement worth making.
For every point deducted, name the issue, where it is (screen, element, file:line when
visible), why it matters to the user, and a concrete fix.
Do not edit anything. Return only:
SCORE: <n>/10
RUBRIC: <criterion>: <n> ...
ISSUES:
- id: <short slug>  severity: high|medium|low  location: <...>
  problem: <...>
  fix: <...>
```

A 10 with listed issues is not a 10; ask that judge again in the next round.

## 3. Measured scores (speed, memory, size, tokens)

A measured score comes from a benchmark command that anyone can rerun on the exact source.

- Run builds and benchmarks through `chaldea exec`, pinned to one host for the whole climb
  so numbers stay comparable. Pass `--host` for that reason and say why. GPU work names the
  intended device explicitly.
- Warm up, then repeat enough times to see the noise: at least 5 runs, more when the spread
  is wide. Report the median and the spread (min-max or p95). Use `hyperfine` for commands
  and the language's benchmark harness for functions.
- A change counts as an improvement only when the medians differ by more than the observed
  spread, or a repeated A/B run agrees. Otherwise it is noise; revert it unless it also
  simplifies the code.
- Profile before choosing a change, and again after every few accepted steps: the
  bottleneck moves. Use the profiler that fits (`perf`, `py-spy`, `pprof`, heaptrack,
  `/usr/bin/time -v` for peak RSS, the browser performance panel). Attack the largest
  remaining cost first.

Kinds of measured climbs:

- **Latency and throughput**: wall time of a fixed workload, requests per second at a fixed
  concurrency, startup time.
- **Memory**: peak RSS, allocations, heap at steady state. Use the same input sizes each run.
- **Size**: binary, bundle or image size, as reported by the build.
- **Token usage**: total input and output tokens over a fixed prompt or task set, read from
  the API usage fields or session transcripts, not estimated. Token climbs always need a
  quality guardrail: a fixed eval set whose pass rate, or a judged quality score, may not
  drop. Cheaper but worse is a regression.

## 4. The loop

For each round:

1. Pick the change. For judged climbs, take the highest-severity issues from the last
   round; related issues may be fixed together in one round. For measured climbs, take one
   hypothesis from the profile and change one thing, so the effect can be attributed.
2. Make the change on the climb's branch. Use the repository's normal editing rules.
3. Run the guardrails first: tests, type checks, the guardrail metrics. A guardrail failure
   rejects the change regardless of the score.
4. Score the new state the same way as the baseline.
5. Decide:
   - Better and guardrails hold: keep it. Commit with the score in the message, for example
     `perf: cache parsed config (p50 412 to 288 ms)`.
   - Same or worse: revert it. Record why in the ledger so the idea is not retried.
6. Write the round to the ledger and check the stop conditions.

Reject a change that games the score rather than improving the thing: hiding a failing
element from the screenshot, special-casing the benchmark input, dropping work the user
needs, or trimming prompts until the eval stops covering them. When the score and the real
experience disagree, fix the scoring and rebaseline, and record that in the ledger.

### Stopping

Stop when any of these holds and say which one it was:

- **Target reached**, confirmed as described in section 2 or section 3.
- **Plateau**: three consecutive rounds without an accepted improvement. Before stopping,
  try one larger move: a different approach to the biggest remaining issue, a fresh
  profile, or a structural change instead of a tweak. Stop if that also fails.
- **Budget spent**: rounds, time or quota.
- **Conflict**: the remaining issues contradict each other or the user's stated
  preferences, or need a decision only the user can make. Report them with options.

Do not keep climbing past the target to chase noise.

## 5. Ledger

Keep a ledger for every climb. For a short climb a Markdown file in the task's scratch
directory is enough; for a long or resumable climb put it in the Jocasta checkpoint. The PR
description carries the final summary.

```text
Objective: ...
Score: ... (judged by ... | measured by command ... on host ...)
Target: ...    Guardrails: ...    Budget: ...
Baseline: <score> at <commit>

Round N  <commit or "reverted">
  change: <what and why>
  score: <before> -> <after>   guardrails: pass | <which failed>
  decision: kept | reverted (<reason>)
  open issues: <ids from judges, or next profile hotspot>
```

## 6. Report

The final report gives the baseline and final score, the stop reason, the kept changes in
one line each with their effect, the notable rejected ideas, the guardrail results and any
remaining issues the judges still raised. Link the ledger and the PR. Keep raw benchmark
output and judge transcripts in the ledger or artifacts, not in chat.
