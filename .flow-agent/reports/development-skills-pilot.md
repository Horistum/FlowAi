# Project-local development pilot

[Work package](../work-packages/development-skills-pilot.yaml) · [Contributor entry point](../../AGENTS.md)

This pilot targets the time to find the responsible code and obtain meaningful first feedback. It adds five on-demand workflows, a read-only navigation helper and a focused test selector. It preserves the compiler, product, public contract, approval rules, CI jobs and release state. No external skill collection is required.

## Try it on a checkout

Run from the root with the usual Python tooling dependencies.

```sh
git rev-parse HEAD
python3 -B tools/flow_dev.py context
python3 -B tools/flow_dev.py owners \
  src/main/kotlin/org/flowlang/compiler/CanonicalExecutionGraph.kt \
  src/main/kotlin/org/flowlang/compiler/FlowCompilationService.kt
python3 -B tools/flow_dev.py check authoring semantics --list
python3 -B tools/flow_dev.py check authoring semantics
```

The two files share a directory but belong to the semantic kernel and compiler respectively. Lookup reports exact declarations. Verify actual inputs and supported module composition with Gradle. Unclaimed production Kotlin files, conflicting claims and symbolic redirects are errors.

The context command follows the active bounded-authoring route. It checks matching selectors, package versions, follow-up baseline and predecessor, corresponding report paths and gate field types. It assumes the current package/report naming convention. It never interprets report prose or proves that a commit was merged. If the route changes or the documents disagree, inspect the [authority chain](../README.md#active-roadmap-route) manually. The existing context generator remains available for full context.

## Local verification

The pilot files were tested over the following independent snapshots. PR checkouts were temporary. Their results do not describe later commits.

| Underlying revision | Selected follow-up | Kotlin and host source claims | Focused tests | Pilot tests |
| --- | --- | --- | --- | --- |
| Merged `a39ab851` | AI-A3-S4.12 | 492 + 24 | 145 passed | 10 passed |
| PR #301 `cc9e4baf` | AI-A3-S4.13 | 496 + 26 | 148 passed | 10 passed |
| PR #301 `68b3f236` | AI-A3-S4.13 | 496 + 26 | 148 passed | 10 passed |

Each snapshot reported blocked promotion. The scan checked all production Kotlin files and every entry of the installed authoring host manifest. The five groups were run together with `check architecture adapters semantics authoring evaluation`. They exercise tooling and fixtures. The isolation harness tests do not establish physical product isolation.

The 10 new tests cover incomplete and contradictory authority, stale or redirected reports, duplicate keys, manifests, module selection, invalid or empty suites, skipped and failed checks, and links between local workflows and test groups. The repository validator and existing context generator also succeeded.

An initial local full tooling run executed 1,094 tests with 12 failures, 3 errors and 3 skips. The three compiler fixture errors passed on individual rerun. The same 12 observer tests failed on the unmodified base. A minimal local Unix socket bind returned EPERM. The focused groups and pilot tests were rerun after final navigation changes. Check the PR's Flow CI for a clean Linux run and the separate build and conformance gates. No local JVM build, infrastructure deployment or live model measurement was performed.

## One paired investigation

Two fresh sessions used the same model, merged source revision, read-only constraints and budget of two minutes and twelve shell commands. One used the existing checkout and the other also used the pilot guidance and helper. Both investigated an independent step inserted between ordered operations with a local retry. They had to locate the active decision, explain placement and handler preservation during repair, run relevant offline checks and bound promotion claims.

| Observable outcome | Existing checkout | With pilot |
| --- | --- | --- |
| Correct follow-up, package and report | Yes | Yes |
| Identified order and policy ownership constraints | Yes | Yes |
| Located handler protection during repair | Yes | Yes |
| Relevant passing offline checks | 31 in five modules | 37 in six modules |
| Preserved the live and independent acceptance boundary | Yes | Yes |

Both met all five criteria. The pilot run also exercised handler activation. The additional six tests improve the scope of this particular check. Neither the number of tests nor their run time quantifies developer productivity. The two-group command completed in 2.758 and 4.368 seconds in two local runs. No comparable end-to-end session timings or token counts were captured. Grading was manual and unblinded. One task offers no estimate of production speed, general quality improvement or automatic routing accuracy.

## Decision for the next changes

Keep the pilot local to this repository. For subsequent work, record a fresh issue, exact base, allowed scope and an independent acceptance case before implementation. Compare with and without guidance under the same conditions. Alternate run order. Include unrelated small tasks to detect excess overhead.

Record time to the first relevant reproducer, total time to a correct change, confirmed defects and false positives, missed controls, rework after review and CI minutes. Report incomplete trials and regressions. For runtime claims, use identical workloads, inputs and toolchains on both revisions and compare output correctness before measuring throughput or latency. Keep the existing acceptance gates intact.
