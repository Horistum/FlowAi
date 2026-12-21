# Compiler and verification boundaries after PR #299

[PR #299](https://github.com/Horistum/FlowAi/pull/299) merged into `main` on
21 December 2026 as [0a049a6e](https://github.com/Horistum/FlowAi/commit/0a049a6ed3e8827e1c6c89e35276bcdf0e1ba0de).
Its parents are `8be7300c` and `7905b03f`. The [push selection](https://github.com/Horistum/FlowAi/actions/runs/50738769188/job/156568907546)
identified tree `792f28ad7d083595fd1c99c8b7213a754c2ec9ab`.
This record covers the merged tree and supplements the [pre-merge review](architecture-review-consolidation.md).

## What changed

The compiler shares trigger projection across direct and multi-workflow plans.
Independent triggers use identifier order while structured bodies keep source
order. The [stage rejection filter](../../src/main/kotlin/org/flowlang/compiler/FlowCompilationService.kt)
propagates cancellation and exceptions outside the argument and state
categories. A defect that throws an argument or state exception can still
appear as rejected input. Kotlin
callers need explicit opt-in for retained compatibility plan entry points.
That check takes place at compile time. Runtime authorization still belongs to
the canonical graph gate. Concrete adapters remain available to the installed
CLI through the reference distribution and stay off its production compile
classpath. The [SQLite regression](../../tools/tests/test_sqlite_connection_hygiene.py)
checks handle closure after failed inspection, successful readback and backup.

## Evidence on the merged commit

| Push check | Observed result |
| --- | --- |
| [Flow CI](https://github.com/Horistum/FlowAi/actions/runs/50738769188) | Passed. The PR-only synthetic merge job was skipped on this push. |
| [Physical isolation](https://github.com/Horistum/FlowAi/actions/runs/50738769188/job/156569226928) | Passed for the exact merged tree, including the installed product checks. |
| [Compilation, tests and installed conformance](https://github.com/Horistum/FlowAi/actions/runs/50738769188/job/156572891689) | 2,678 JVM passes and 326 of 326 conformance checks passed. Python tooling ran 874 tests with 871 passes and three skips. All 130 planning worker tests passed. |
| [Adapter Runtime Certification](https://github.com/Horistum/FlowAi/actions/runs/50738769386) | Passed for the workflow's selected native experiments. |

## Remaining work

The push did not run live goal authoring. [PR #295](https://github.com/Horistum/FlowAi/pull/295)
was closed separately. Its provider results do not describe this merge.
AI-A3 still needs independent live measurements and held-out render evidence.
AR-06 remains open for broader native behavioral equivalence. AR-07 retains
compatibility retirement and depends on AR-06. The [active roadmap](../roadmap-architecture-recovery.yaml)
continues to govern those decisions.
