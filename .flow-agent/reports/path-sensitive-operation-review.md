# AI-A3-S4.11 control paths and occurrence review

This [work package](../work-packages/path-sensitive-operation-review.yaml) starts from merged PR #290 at `1918ae659aa4c11ee151a5ac594b50b82ee138a7`.

## Reproduction and correction

A module with a public text output and an equally typed input was enough to reproduce the bug. One operation wrote its result under `then` and an operation under `otherwise` referenced it. The previous host returned `scope-ready` because the producer appeared first in the inventory. These operations cannot execute together.

The host now checks operation order, enclosing control identity and arm ancestry before dispatch and again when inspecting the compiled plan. An earlier position only supplies a direct value in the same arm or a descendant. This conservative rule deliberately requires separate semantics for joins. Public control paths produce a structured Intent layout for binding selection with the local profile. No branch or handler gains a serial dependency on a sibling alternative.

The compiler separately checks [confirmed reviewer criteria](../../docs/REQUEST_FIDELITY_REVIEW.md#operations-in-control-regions) on the canonical plan. It compares all required Boolean inputs, task identities, arm membership, retry bounds, original failure propagation and typed input origins. Version 9 remains linear. Private criteria never supply a prompt or a layout.

## Verification

- Run `python3 -m unittest discover -s tools/tests -p 'test_path_sensitive_operations.py'` to exercise generated nested inventories, sorted JSON round trips, unavailable values, invalid controls and private review preflight. The 50 generated cases vary installed names, scope positions, retry policies, failure disposition and selected earlier producers.
- Run `./gradlew :flow-frontends:test :flow-conformance-kit:test --tests '*RequestFidelityConformanceTests*' :flow-cli:installDist`. The [paired example](../../conformance/operation-regions/observations.requirements.json) checks the schema and native compilation. The tests rename candidate labels, substitute literal conditions, move operations, alter arguments and change retry and recovery policy.
- Run `python3 tools/verify_authoring_host.py --cli flow-cli/build/install/flow-core/bin/flow-core --infrastructure-only`. A deterministic peer selects installed bindings for a fresh external module. The local profile constructs the actual structured response. A separate Czech review checks the same proposal without a public scope. The native compiler must reject all five well-formed changes to control meaning. No inference or external effect is required.
- Run `python3 tools/flow_agent_validate.py` and `python3 tools/flow_agent_runner.py`. Hosted checks and exact revisions are recorded on the PR. Local Unix socket binding returned EPERM. The same 12 deployed observer tests failed on the baseline and the candidate.

## Boundary

The profile consumes explicit branch, retry and failure decisions. Parallel, loop and match paths retain their existing canonical comparison behavior. Automatic arbitrary-language control extraction, output joins and new executable target support remain open. Live regression results do not establish free-prose generation of these new controls. No runtime, adapter or architecture closure is claimed.
