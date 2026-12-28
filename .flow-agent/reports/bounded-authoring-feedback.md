# Horistum CI feedback and measurement cost

This [work package](../work-packages/bounded-authoring-feedback.yaml) changes CI
and verification code on top of `32bbed3d`. Product behavior, the active
roadmap, release state and evidence thresholds are unchanged.

## Why the wait grew

[PR 300](https://github.com/Horistum/FlowAi/pull/300) added paired measurements
and replay selection. [PR 301](https://github.com/Horistum/FlowAi/pull/301)
selected the full 26 jobs. Its ten repeated batches, six historical selections
and fresh batch compared both providers on 73 trials. Nine public partitions
covered 32 more trials. In [one run](https://github.com/Horistum/FlowAi/actions/runs/52079842403)
evaluation took about 95% of the summed measurement time. With four concurrent
workers, even perfect balancing of 17.7 runner-hours needs over four hours.
The [public partition with a miss](https://github.com/Horistum/FlowAi/actions/runs/52053344149/job/161010827499)
started over three hours into an earlier run.

## Replaying the schedule

| Historical run | Observed elapsed, rounded | Old order, four slots | Proposed order, eight slots | All public partitions, eight slots |
| --- | ---: | ---: | ---: | ---: |
| [52053344149](https://github.com/Horistum/FlowAi/actions/runs/52053344149) | 4 h 17 min | 4 h 15 min | 2 h 20 min | 52 min |
| [52079842403](https://github.com/Horistum/FlowAi/actions/runs/52079842403) | 4 h 35 min | 4 h 35 min | 2 h 24 min | 51 min |
| [52101027349](https://github.com/Horistum/FlowAi/actions/runs/52101027349) | 4 h 24 min | 4 h 23 min | 2 h 35 min | 49 min |

Only the observed column is a completed GitHub workflow. For the other columns,
match each historical measurement job by suite and index. Use its elapsed
seconds from the Actions jobs API. Start with empty slots. In dispatch order
assign the next job to the earliest free slot, adding ten seconds of transition
time per job. Track the last public completion and the last overall completion.
Only scheduling changes in this model. It retains the historical per-job builds
and excludes the separate selector, shared compiler job, final assessments and
external queueing. Actual allocation and inference speeds can vary.

The registry currently has six archives and four repeated batches. Additional
PR pins determine how much of the 26-job budget is used. A full plan saves 25
compiler installations. Reordering alone saves no runner minutes. Workflow-wide
cancellation prevents queued work on a superseded head from continuing behind
the new run. The trigger and retry rules are in the [CI cost policy](../../docs/CI_COST_POLICY.md#live-authoring).

## Verification

- All 62 focused evaluator tests and 26 CI policy tests passed locally.
  Synthetic worker tests exercise overlapping processes and either or both
  failing. Real workflow shell blocks reject a wrong revision, stale install,
  empty digest and modified archive. The CLI built with JDK 25 and Gradle 9.5.0
  retained all 55 files and modes through packaging and extraction. Both
  restored launchers started successfully.
- The 15 targeted JVM tests in five classes passed. The first call using the
  shared checkout summary took 79.769 seconds. The other four consumers took
  0.136 seconds or less each. These are local test times on one worker.
- The local tooling run discovered 1,203 tests. Three optional model checks
  skipped and twelve observer tests could not start a service. The same twelve
  failed on the clean baseline. A standalone Unix socket bind returned EPERM.
  Keep them enabled and check their results on GitHub.
- Both workflows passed actionlint 1.7.12. Twelve event examples were evaluated
  with the Actions expression library, including unrelated labels, withdrawal,
  draft, close, reopen, manual dispatch and different PR numbers. The registry
  with zero through six extra batches retained every cohort and digest. No
  private evaluation inputs were used in the scheduling analysis.

The pull request carries the current CI receipts. No new live accuracy or
promotion claim follows from a faster schedule. Compare wall time, runner time,
queueing, first public results and both final verdicts on the next opted-in run.

## GPU follow-up

The existing workflow uses CPU inference. A GPU pilot requires an available
disposable runner, an approved cost ceiling and a matching inference build.
Use a trusted revision on an isolated runner, disable access from public PR code,
and compare the same model digest, profile, compiler, complete batches and budgets.
Record throughput, timeouts, pair outcomes and cost per completed comparison.
Keep CPU and GPU results separate until the comparison is reviewed. This change
does not provision machines, change inference settings or grant runner access.
