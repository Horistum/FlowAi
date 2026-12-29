# Horistum architecture

Horistum separates automation intent, canonical meaning, implementation binding and target execution. Flow Core validates and plans; external runtime systems execute emitted artifacts. The [architecture constitution](../.flow-agent/architecture-constitution.md) defines the ownership rules. This page describes their implemented boundaries.

For development, follow the [active-roadmap route](../.flow-agent/README.md#active-roadmap-route). Completed milestone receipts and versioned documents describe their recorded revisions; they do not select current work.

## One compiler, three frontends

```mermaid
flowchart TD
  S["Flow Source"] --> C["Shared compiler"]
  I["Intent YAML"] --> C
  A["Reviewed AI proposal"] --> C
  C --> G["Authorized canonical graph"]
  G --> M["Materialization gates"]
  M --> T["Provider-owned artifact"]
```

[FlowSourceFrontend](../src/main/kotlin/org/flowlang/frontend/source/FlowSourceFrontend.kt), [IntentYamlFrontend](../src/main/kotlin/org/flowlang/frontend/intent/IntentYamlFrontend.kt) and [ReviewedAiProposalFrontend](../src/main/kotlin/org/flowlang/frontend/ai/ReviewedAiProposalFrontend.kt) capture input and provenance, then call [FlowCompilationService](../src/main/kotlin/org/flowlang/compiler/FlowCompilationService.kt). Intent validation and lowering are implemented and precede the shared AST pipeline. Source parsing alone is not acceptance.

The compiler receives a decoded module catalog, environment policy and expression-parser interface. [FrontendCompilerComposition](../src/main/kotlin/org/flowlang/frontend/FrontendCompilerComposition.kt) supplies reference frontend components; the compiler does not discover YAML registries or concrete targets. It computes path-sensitive availability and supplies that result to validation and planning. Accepted output contains a typed canonical graph, digest, source evidence and authorization.

AI proposals retain provider identity, the authored request and the complete typed response. Deterministic review and Intent validation remain compiler-owned. Scenario normalization is heuristic; its confidence fields are not calibrated probabilities. Existing review/provenance boundaries do not close the AI cleanup assigned to AR-07.

The reusable frontend can compose and check operations without a scenario
registry on its classpath. The reference distribution owns the legacy registry,
its twelve templates, fallback and compatibility aliases. For a preview it can
supply an optional suggestion function after declaration reading. Such a
suggestion has no source contract. The CLI uses the declaration-only route for
planning, regardless of the preview flag. The external proposal path retains
its separate compiler review and evidence requirements.

## Source interpretation and repair

The external [catalog author](../examples/goal-authoring/catalog_author.py) accepts
several kinds of source evidence. A single command, an ordered procedure, a record
template and a reconciled portable sketch all enter the same
[operation model](../examples/goal-authoring/operation_graph.py) when their source
outline is established. A call has a catalog selector and either source evidence or
explicit bindings. Control regions identify protected and failure arms, retries and
branch membership. The common lowering step derives the operation inventory from
materialized slots. Source outlines are retained before argument repair. For a
reconciled sketch the provider first checks retry bounds and the failure outcome.
Only the reviewed control tree constrains later repairs. A confirmed handler
phrase can establish an omitted action and its object. A fragment alone cannot
remove other arguments or authorize an approval gate.

A complete replacement must match that structure. [Input bindings](../examples/goal-authoring/source_identity.py)
identify each occurrence by catalog selector and ordinal within that selector.
For example, moving a measurement past an unrelated notification preserves
both the measurement and the notification in a separate failure handler.
The consumer's canonical field retains its typed value or a particular producer
occurrence and output. Allocated node names may change. The original clause key
survives removal of temporal wording. Only newly disputed bindings on that
clause are open to correction. A malformed review cannot verify a new value.

The order check includes dependencies through steps with no unique literal match.
It evaluates mutually exclusive branches separately. A failure handler follows
a failing prefix of the protected body. A recovering handler can precede later
ordinary work. Propagated failures can reach an enclosing handler. A partial
order permits an independent operation to move within its arm when each selector
there identifies one occurrence. Repeated ambiguous anchors provide no independent
proof of a source mapping.

Extraction and dispute resolution share the installed input signature and
the visibility rules of each control arm. A dispute over a missing field
can be resolved by independently reconstructing a single call from its source.
A source check may reject a proposed assignment. It cannot author a replacement.

The [catalog inference boundary](../examples/goal-authoring/catalog_inference.py)
owns internal decoding limits, token accounting and incomplete responses.
Only complete model decisions reach the semantic checks. The host continues to
own process timeouts and external dispatch reservations. The paired evaluator
uses the host ledger and rechecks independent plan evidence on both passes
and failures. No private criteria are sent to the provider.

[Input recovery](../examples/goal-authoring/input_evidence.py) and retry placement
share a bounded bipartite matching check. It can disprove a proposed assignment
or establish that an ownership edge is mandatory in every feasible placement.
A compatible edge alone never supplies a value. Direct retry ownership constrains
the operation and its producer dependencies before equivalent placements collapse.
Record procedures repeat the same ordered columns for each verified row.

The [measurement registry](../.flow-agent/evidence/authoring-replays.json)
pins required cohorts outside the PR description. Paired runs can collect bounded
per-dispatch counters on a private channel. These have no effect on provider
responses, scoring or compiler decisions. The workflow checks coverage and
measured quality separately. Both are required for promotion.

Trigger selection, service declarations and record discovery still need their own evidence. A free sketch
without an established outline has fewer provider checks. The [independent evaluator](GOAL_AUTHORING_GROUNDING.md#paired-provider-measurement)
checks the resulting plan against separate criteria.

## Meaning, construction and authorization

The [system automation direction](SYSTEM_AUTOMATION_DIRECTION.md) separates
managed resources, implementation bindings and orchestration targets.
Intent 2.0 retains flat `steps`. [Intent 3.0](STRUCTURED_AUTHORING.md) adds
ordered bodies with branches, local values and explicit merges.
[Intent 3.1](FAILURE_REGIONS.md) adds protected bodies, failure handlers and
bounded retries. These contracts describe what the compiler can represent.
The [external author](GOAL_AUTHORING.md) still has to identify the requested
operations and their relationships from the supplied evidence.

An operation can occur more than once. Its capability alone cannot identify
which occurrence supplies a value or which failure path runs a handler.
[Requirements 10](../schemas/request-requirements-v10.schema.json) can check
the operation position, binding, inputs and enclosing control regions against
the compiled graph. Compare the [structured proposal](../conformance/operation-regions/observations.proposal.json)
with its [independent requirements](../conformance/operation-regions/observations.requirements.json).
Execution order and producer-to-consumer value edges are separate obligations.
Passing these checks establishes plan fidelity only for the properties tested.

[Requirements 11](../schemas/request-requirements-v11.schema.json) adds
[explicit joined fields](REQUEST_FIDELITY_REVIEW.md#independent-review-of-joined-fields).
The frontend projects each operation into `OperationEvidence` with its original
criterion, origin, position, typed literals and references. Confirmed quotes
partition the complete source and retain distinct UTF-16 ranges for identical
instructions. Older grammar-owned checks retain the quoted evidence without
assuming contiguous ownership of separators. Only grammar-owned contracts
can supply a normalization draft. A separate path reads reviewer criteria
and checks the authorized graph after compilation.

A [module-defined operation](MODULE_OPERATIONS.md) uses a qualified identity. Portable capabilities remain inventory-independent. For an installed meaning the selected action owns the typed signature and effects. [Resource bindings](MODULE_OPERATIONS.md#binding-effects-to-resource-addresses) associate each declared effect with the address input and optional scope input. An allocation identifies a new output address. A preserving role ties one returned field to its input identity. The compiler snapshots these roles in the graph. [Run evidence](RUN_EVIDENCE.md#resource-continuity) checks producer paths, concurrency and compensation independently of module names. Precondition and outcome checks resolve identities from that graph and independent observations. Exact target feature checks remain separate.

The semantic kernel owns canonical capability, control, effect, workflow and dependency meaning. Module contracts describe explicit actions, bindings, schemas and obligations; a module name or concrete platform does not define universal meaning.

The planner is a construction stage. `CanonicalExecutionGraph` owns represented execution meaning. `ExecutionPlan`, `CanonicalExecutionPlan` and `WorkflowExecutionPlanSet` are derived compatibility/public views. [CompilationAuthorization](../src/main/kotlin/org/flowlang/compiler/CompilationAuthorization.kt) validates the graph, recomputes its digest and checks that projected workflow plans still match.

Graph integrity protects meaning that reached the graph. It cannot recover an authored field omitted before graph construction; source-level admission and preservation tests are a separate obligation. Workflow identities, availability joins and failure regions are explicit. Multi-workflow compilation does not imply native multi-workflow materialization.

Direct planning and multi-workflow compilation project trigger declarations through one function. Independent triggers use identifier order to match the canonical graph. Execution steps retain their authored order. Unknown trigger or schedule kinds fail before target selection.

Product Kotlin callers use a compiled unit. Retained raw-plan APIs require an explicit `CompatibilityPlanIngress` opt-in, including the deprecated module-internal constructors. Only verification builds opt in globally. This compiler diagnostic provides no runtime authorization. The retained APIs remain on the AR-07 removal inventory.

## Actual build boundaries

[settings.gradle.kts](../settings.gradle.kts) includes fourteen independently compiled Kotlin/JVM modules. The root aggregates verification and distributions and has no residual production implementation. These are actual Gradle names, not conceptual future names from older roadmap planning.

| Gradle module | Owned responsibility | Direct production project dependencies |
| --- | --- | --- |
| [flow-semantic-kernel](../flow-semantic-kernel/build.gradle.kts) | Typed canonical graph, digest and semantic contracts | None |
| [flow-module-contracts](../flow-module-contracts/build.gradle.kts) | Typed AST and decoded module-catalog contracts | semantic-kernel |
| [flow-compiler](../flow-compiler/build.gradle.kts) | Validation, availability, planning and canonical authorization | semantic-kernel, module-contracts |
| [flow-frontends](../flow-frontends/build.gradle.kts) | Parsing, source capture, strict readers, catalogs, declared operation composition and JSON presentation | semantic-kernel, module-contracts, compiler |
| [flow-adapter-contracts](../flow-adapter-contracts/build.gradle.kts) | Explicit immutable adapter catalog | None |
| [flow-adapter-runtime](../flow-adapter-runtime/build.gradle.kts) | Compiler-side materialization, binding, continuity, control and topology gates | semantic-kernel, module-contracts, compiler, frontends, adapter-contracts |
| [flow-adapter-evidence](../flow-adapter-evidence/build.gradle.kts) | Generic provider evidence, certification and registry validation | semantic-kernel, compiler, frontends, adapter-contracts, adapter-runtime; internal: module-contracts |
| [flow-adapter-jenkins](../flow-adapter-jenkins/build.gradle.kts) | Jenkins projection, expressions and native definitions | module-contracts, compiler, adapter-runtime; internal: semantic-kernel, frontends |
| [flow-adapter-github-actions](../flow-adapter-github-actions/build.gradle.kts) | GitHub Actions projection, conditions and transport policies | module-contracts, compiler, adapter-runtime; internal: semantic-kernel, frontends |
| [flow-adapter-tekton](../flow-adapter-tekton/build.gradle.kts) | Tekton projection and native definitions | adapter-runtime; internal: module-contracts, compiler, frontends |
| [flow-standard-artifacts](../flow-standard-artifacts/build.gradle.kts) | Artifact contracts, public views, provenance and bundle integrity | adapter-runtime; internal: module-contracts, frontends |
| [flow-reference-distribution](../flow-reference-distribution/build.gradle.kts) | Provider composition, packaged contracts, optional scenario suggestions and reference facades | module-contracts, compiler, adapter-contracts, adapter-runtime, adapter-evidence, standard-artifacts; internal: frontends, adapter-jenkins, adapter-github-actions, adapter-tekton |
| [flow-cli](../flow-cli/build.gradle.kts) | Product commands, bounded input, diagnostics and publication | compiler, frontends, adapter-runtime, adapter-evidence, standard-artifacts; internal: module-contracts, adapter-contracts, reference-distribution |
| [flow-conformance-kit](../flow-conformance-kit/build.gradle.kts) | Conformance, certification experiments, governance and verification commands | internal: semantic-kernel, module-contracts, compiler, frontends, adapter-contracts, adapter-runtime, adapter-evidence, adapter-github-actions, standard-artifacts, reference-distribution, cli |

Dependency names in the last column omit the `flow-` prefix. The table covers project dependencies. Modules declare direct source references, including inlined constants. Public JVM signature types use `api`. Dependencies listed after `internal:` use `implementation`.

The CLI resolves concrete adapters only at runtime through the reference distribution. The build rejects a concrete adapter on the CLI production compile classpath, including a transitive export. Tests can declare their own adapter dependencies. The verification kit uses the GitHub Actions adapter directly. The kernel excludes serialization and adapters. The compiler excludes frontend implementations, concrete adapters and verification code. The adapter runtime uses the frontend for parsing and strict evidence readers.

Most files retain paths under `src/main/kotlin/org/flowlang`. Package directories do not identify compilation ownership. Sorted `gradle/*-sources.txt` manifests partition files; [source ownership enforcement](../gradle/production-source-ownership.gradle.kts) reconciles them with actual Gradle source sets. [Classpath gates](../gradle/production-module.gradle.kts) validate resolved compile and runtime dependencies. Product modules cannot depend on the conformance kit, and test fixtures cannot become production inputs. Physical source-deletion proofs exercise kernel, compiler, generic-adapter and installed-product isolation.

The [AR-03D module-boundary record](COMPILER_MODULE_BOUNDARIES.md) explains the extraction and retained APIs at that revision. Its historical counts and lifecycle statements do not describe the current release state.

## Materialization and target evidence

[ReferenceTargetProjections](../src/main/kotlin/org/flowlang/distribution/reference/ReferenceTargetProjections.kt) explicitly composes Jenkins, GitHub Actions and Tekton providers. Generic materialization consumes a supplied catalog; a target name or empty catalog cannot silently install reference providers.

The [target generation pipeline](../src/main/kotlin/org/flowlang/generators/manifest/TargetProjectionProvider.kt) checks authorization and the submitted plan, target selection, lowering, bindings, continuity, controls, topology and executable readiness before invoking a provider. The provider owns concrete syntax and artifact bytes. A diagnostic manifest is not permission to emit executable target syntax.

| Evidence or view | What it establishes |
| --- | --- |
| Registry declaration | A declared profile or capability, not implemented behavior |
| Provider mapping scope | The implementation's admitted shapes and limitations |
| Plan-specific readiness | Whether the selected provider can preserve this authorized plan |
| Authenticated runtime assessment | Observed behavior for an identity-bound, bounded scenario and its mutants |
| CI composition replay | Independently replayed source/graph/manifest/native observations for an admitted composition |

The `targets` command reports declarations, provider scopes and repository reference maturity. It does not authenticate native certification or authorize a plan. See [target maturity v2](migrations/target-maturity-report-v2.md) and [composition coverage](validation/composition-coverage.md) for the separate report contracts.

Jenkins control support is bounded by provider scopes, including finite literal loops, supported literal matches, fixed zero-delay retries and specified parallel behavior. GitHub Actions Boolean conditions and workspace transport have their own endpoint and context restrictions. Tekton has a provider without a certified native runtime portfolio. These facts do not establish general platform support or portable execution.

Signed assessments and CI composition observations are separate evidence classes. Composition coverage independently admits and replays the bounded GitHub workspace experiment against current compiler output, file bytes and same-attempt native job identities. Workspace producers may be conditional when every consumer retains their lexical branch and native guard. Producer-failure experiments, repeated-control transport and general value/state continuity remain gaps. Green examples or scenario counts cannot close AR-06.

## Admission limits and migration ownership

The compiler explicitly rejects unsupported source meaning before graph authorization:

| Boundary | Current contract |
| --- | --- |
| Action-local result-handler rules | [Rejected until typed handler preservation exists](ACTION_RESULT_HANDLER_CONTAINMENT.md) |
| Data-operation payloads | [Unsupported transform filters/selections, aggregate fields and validation rules are rejected](DATA_OPERATION_PAYLOAD_CONTAINMENT.md) |
| Global variable declarations | [Rejected until initialization, ordering and lifetime semantics exist](GLOBAL_VARIABLE_INITIALIZER_CONTAINMENT.md) |
| Input values and approval parameters | [Explicit types, static defaults, option domains and message-only approval admission](INPUT_APPROVAL_VALUE_INTEGRITY.md) |
| Availability growth | [Deterministic budgets and neutral-join reduction; general state compaction remains open](AVAILABILITY_ANALYSIS_LIMITS.md) |

Admission boundaries do not implement rejected features. A-06 does not add approval timeouts, approver identity, quorum or dynamic defaults.

The [compatibility inventory](../.flow-agent/architecture/compiler-adapter-boundary-inventory.yaml) records retained facades, owners and exit criteria. New frontend flows use `CompilationUnit`; legacy raw-plan diagnostic/compatibility entries remain inventoried. Caller migration, behavioral parity and facade retirement belong to AR-07. Their presence alone is not evidence of an authorization bypass, and this update does not remove them or close F-20.

The [2026-10-20 audit](audits/2026-10-20-system-roadmap/README.md) remains a historical diagnosis. Follow the active recovery roadmap for subsequent containment and validation evidence.

## Distribution and verification

The product CLI composes providers and packaged, hash-checked contracts. Bounded input handling and [atomic artifact publication](migrations/atomic-artifact-publication.md) protect actual bytes; [packaged CLI contracts](migrations/packaged-cli-contracts.md) describe resource provenance and explicit overrides.

Product and verification executables have distinct classpaths. The root reference distribution's `flow-core` command includes verification commands; the standalone product distribution excludes the conformance kit. Neither owns native workflow execution.

The build compiles with a JDK 25 Gradle toolchain and configures no toolchain download repository, so JDK 25 must be installed where Gradle detects it; Gradle itself may run on an older supported JDK. On Ubuntu 24.04, including WSL, `sudo apt-get install openjdk-25-jdk-headless` installs it from the `universe` component into `/usr/lib/jvm/java-25-openjdk-amd64`. Installed launchers also need JDK 25. They use `JAVA_HOME`, or `java` on `PATH` when it is unset, and the authoring host passes only `JAVA_HOME` to the compiler it starts.

Use the supported JDK 25 toolchain and existing checks:

```bash
python3 -m unittest discover -s tools/tests -p 'test_*.py'
python3 tools/flow_agent_validate.py
python3 tools/flow_agent_runner.py
./gradlew --no-daemon test installDist
./build/install/flow-core/bin/flow-core conformance
```

CI separately validates the exact PR head and synthetic merge candidate, including installed conformance and source-deletion isolation. A push to `main` validates the merged commit. The [PR #299 merge record](../.flow-agent/reports/merged-architecture-remediation.md) identifies the tested tree, results and remaining limits. Native runtime certification and live authoring use separate workflows. Each new revision needs its own evidence.
