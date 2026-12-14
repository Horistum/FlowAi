# AI-A3-S4.9 placement review

The candidate follows PR #288 at `f2ee98cb1e7c208a87d69e0f40a75c13be3a271f`.
The [work package](../work-packages/infrastructure-role-evidence.yaml) covers the evidence needed to distinguish a workload destination from a tool runner.

The host binds literal role inputs using the installed action inventory. It requests a non-rendering preview of the selected target, checks the complete scoped sequence and joins actions to the original graph task IDs. Each requested role needs both graph and adapter evidence. Control regions and value edges are checked before the join. A fresh placement check repeats the compilation without calling a model.

An intermediate live run misused a launch instruction as a runner. The provider now sees only independently selected placement fields in its action choices. A separate public development probe reproduced a second issue with unrelated context enabling reuse of object names as optional inputs. The property test generates names in three languages, varies their surrounding context and preserves explicit second assignments. Concrete held-out requests are excluded from development.

Binding evidence v1.3 adds only placement parameters to existing records. The v1.0 and v1.1 migration evidence and the v1.2 additions remain unchanged. The GitHub Actions checkout projection supports the existing hosted selector. No action can request an arbitrary runner label. Helm upgrade records logical placement and still lacks a native deployment adapter.

## Reproduction

- Run `python3 -m unittest discover -s tools/tests -p 'test_placement*.py'` and the existing scope tests for permutations, role substitutions, evidence mutations and unavailable selectors.
- Run `python3 tools/flow_agent_validate.py` and `python3 tools/flow_agent_runner.py` for repository checks.
- Run the Gradle test suite and install the CLI. The checkout projection tests compare the real job selector with rendered syntax and reject missing, symbolic and cross-target evidence. The binding migration tests guard the additive manifest.
- Run `python3 tools/verify_authoring_host.py --cli flow-cli/build/install/flow-core/bin/flow-core` for installed compiler and controlled-provider scenarios, including independent replay and refusal of detached rendering.
- Use `--infrastructure-only` for the focused installed check run before the release workflow.

The local baseline and candidate share the observer tests that require unavailable Unix sockets. The local wrapper cannot download Gradle. The pull request records hosted verification for the final revision. No live cluster, Terraform implementation, model-quality promotion, complete free-prose coverage, or architecture recovery closure is claimed.
