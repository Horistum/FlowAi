# AI-A3-S4.10 scoped source coverage

This candidate follows PR #289 on `cbd79ed72266c772b7705463a31f860e926c1492`.
The [work package](../work-packages/scoped-operation-coverage.yaml) keeps compiler review, installed action selection and native target evidence independent.

## Change

The bounded source reader composes a runner or workload destination with each linear operation. It retains the original clause and ordering quotes, including terminal prohibitions. The original design used two parallel lists and v7 selectors. The frozen v7 schema permits only four capabilities and at most two parameters. Scoped operations now use one [v9 record](../../schemas/request-requirements-v9.schema.json) per occurrence, with a typed literal map and explicit references to earlier outputs. The compiler reconstructs automatic records from the original request. A separate reviewer may confirm an exact request in another language without disclosing the criteria to the model. The evaluator also checks the requested implementation against the authored binding and disallows extra arguments or system configuration. No new public intent type or target-specific capability is introduced.

The authoring host checks automatic records against installed module inputs and output types before dispatch. Export verifies the saved source requirements, placement receipt, graph and selected inventory. The installed compiler rechecks the proposal, then the host compares the actual target projection with the saved preview before publishing the executable. The model has no authority to mark a clause consumed.

## Verification

- Run `python3 -m unittest discover -s tools/tests -p 'test_placement*.py'` to exercise incomplete bindings, changed inputs, cross-operation role substitution and retained evidence.
- Run `./gradlew :flow-frontends:test :flow-cli:installDist`. The frontend suite generates new resources, tools and occurrence orders and mutates the source clauses and criteria.
- Run `python3 tools/verify_authoring_host.py --cli flow-cli/build/install/flow-core/bin/flow-core --infrastructure-only`. The installed test uses a deterministic provider. It examines the actual workflow for distinct refs, dependency and hosted runners. A separate external module test creates a fresh name, repeats the same operation and mutates a Boolean result between producers and output fields. The installed checks also cover native refusal of omitted, swapped, unordered, reassigned or qualified work and rejects altered session evidence.
- Run `python3 tools/flow_agent_validate.py` and `python3 tools/flow_agent_runner.py`. The pull request records hosted verification for the final commit. The local wrapper could not fetch the Gradle distribution.

## Remaining limits

Automatic coverage requires explicit linear instructions. Direct typed result fields are supported. Computed inputs and control regions remain outside this path. The source contract does not certify external repository contents, a running workload or arbitrary prose. Helm deployment still lacks a native projection. Live-model evaluation is distinct from controlled compiler verification. AI-A3 and architecture recovery remain open.
