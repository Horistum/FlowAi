# AI-A3-S4.14 · Production path review for PR 304

## Scope and verdict

This is a candidate for PR 304. The same source declaration can be compiled
without enabling a scenario provider. Catalog substitution still requires
evidence of a compatible action, a complete request and an adapter capable
of the requested work. Open-ended language and execution remain separate
problems. This review establishes no general model success rate.

I scanned the Kotlin production tree by Gradle source owner and the two
Python authoring directories. That covers 501 Kotlin files, including 188
in the conformance kit, 38 Python catalog author files and 32 host files.
The scan searched for concrete product names, branches on capabilities,
template access, regular expressions and tokenization. I traced the paths
below manually. A scan is a way to locate decisions. It cannot certify every
branch in the tree. Held-out prompts and independent expected answers were
outside the development inputs.

| Decision | Counterexample on the earlier path | Owner and current check |
| --- | --- | --- |
| Source coverage | Even a complete sequence had to opt into heuristic packs. An unknown provisioning tool could be lost to a matching trigger. | The CLI and OperationIntentNormalizer admit complete draft contracts directly. The compatibility registry shares composition and requires a unique owner for a standalone hint. |
| Operation vocabulary | An unscoped declaration relied on a few verb patterns. A switch, repository branch or build context could gain a different interpretation under a new spelling. | SourceArguments uses standard catalog fields and operand forms. Portable selectors retain text. Scoped signatures preserve typed values and direct reads. The same URL, revision, image and directory validators serve both forms. An isolated assignment such as `method=POST` cannot claim the surrounding conditional request. It also cannot silently supply an argument to a template. |
| Installed action selection | Module names in operands, unrelated context and partially specified commands could bias available choices. A bare verb could identify two owners. | Python source readers share candidate evidence. Qualified actions, complete argument sets, protocol collisions and portable collisions have separate controls. Kotlin resolves public input and output types before any permission check. |
| Denial | A replacement description, an action advertising multiple capabilities or an implicit failure action could hide forbidden work. | Independent source and description snapshots retain complete negated capability clauses. Intent validation checks steps, bound declarations and failure actions. The older backup evidence rule also remains in force. |
| Effective inputs | A source-exact checkout could acquire a depth default or an extra system parameter. System configuration reached rendering after approval checks. | Closed source reviews compare effective task fields. Safety and planning share the same schema-authorized parameters. Explicit action arguments take precedence. |
| Placement | A sensitive workload could be represented only by its destination. A runner name is a different role. | Baseline policy classifies known workload values. Unknown literal site names convey no environment classification. A dynamic destination remains unknown pending evidence. A sensitive signal cannot be downgraded by a second, benign value. |
| Mutation | An action claiming to inspect a value could declare external writes. Canonical effects could conceal them. | Binding rejects conflicting declared mutations independently of the generator. Local workspace effects and network transport remain distinct. |
| Producer and consumer | The earlier v11 check accepted a missing direct edge after a merge. Earlier direct reviews accepted an optional Boolean output as the only source of a required input. | Versions 9–11 compare the complete direct relations and the captured signatures. Each selected field must pass. Only v11 admits local pairs. The synthetic relay explicitly guarantees its two outputs. Optional outputs remain covered by negative tests. |
| Feature selection | A literal in the parameter named operation changed the required standard feature. A new capability could inherit support from a similarly named one. | FlowPlanner uses the portable operation identity. CompatibilityAnalyzer honors exact feature declarations and modeled execution primitives. An arbitrary suffix never creates a feature. |

## Execution paths and installed authoring

Two compatibility templates used to emit rollback as both a normal step
and a workflow failure flag. An accepted deployment could therefore undo
itself after success. All eleven templates that support notification had
the same routing problem. A bare notification also picked a channel by
default. The source reader now separates ordinary and failure mentions.
Explicit channel configuration remains data. The two corpus readers include
handler capabilities in their inventory. The published expectations are
unchanged. [Compiled path checks](../../tests/FlowAiNormalizationTests.kt)
verify the actual handler and the absence of an ordinary rollback. A
standalone rollback remains an ordinary operation.

An independent installation also exposed a difference between the test
catalog and the CLI. A fixture used `standard` as a lowering strategy. The
CLI publishes semantic and module actions. Installed signature matching now
uses the actual binding and keeps approval gates separate. The installed
unscoped test exercises a newly named module, a condition, a bounded retry
and a recovery handler. The provider receives no reviewer-owned criteria.

## Distribution checks

The direct transfer check keeps a negative control with the installed checkout.
Its optional path cannot guarantee a required chart. The interactive and file
paths both stop. A separate temporary installation changes only the test
producer guarantee and exercises the positive transfer and wrong-edge controls.
No production module gains that guarantee.

The first installed relocation comparison exposed a second issue. A change
in JVM getter order swapped two compatibility flags and changed the manifest
digest. The report now gives the flags stable field positions and still checks
for added issues. In 12 separate launches on the corrected build, each target
returned identical stdout in four working directories, two with misleading
local files. This includes the expected unsupported result for one target.
The comparison covers serialization and exit codes only.

## Removing template authority after 52637fff

A declaration could already bypass the packs, but the frontend still shipped
their implementations. More importantly, `normalize --scenario-pack --lower`
could compile a suggestion without a source contract. A request to build and
test a service could acquire a checkout. The previous positive CLI regression
used that path. The replacement [CLI tests](../../src/test/kotlin/ReviewedAiProposalCliConvergenceTests.kt)
exercise an explicit two-operation plan and retain the original prose as a
negative test for lowering, pipeline generation and rendering. A preview
remains available. No plan or output directory may be created on rejection.

The reference distribution owns the five scenario sources and the historical
provider facade. [Frontend boundary tests](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/FrontendBoundaryTests.kt)
check their absence. Inspection of the installed product found all 27 classes
in the scenario package and both provider classes in the reference JAR. The
frontend JAR contains zero references to the scenario package. The CLI still
depends on the distribution for compatibility previews and inventory.
[Compatibility tests](../../flow-reference-distribution/src/test/kotlin/org/flowlang/scenarios/CompatibilitySuggestionTests.kt)
check that neither a partial selection nor an unresolved placement becomes
a fallback operation.

Two compatible actions in one module previously left no way to name the
intended action without a separate scope or review. The [named declaration](../../docs/AI_NORMALIZATION_CONTRACT.md#named-actions-without-placement)
records an exact installed owner, action, standard capability, typed arguments
and references in v9. It does not invent a location. The existing permission
and independent compilation checks still apply. The model sees only the
selected public bindings for this sequence. The [installed check](../../tools/verify_infrastructure_goals.py)
uses two calls to the same renamed module, a Boolean operand, a direct
reference and a nonexistent field. The latter must fail before dispatch.
[Mutation tests](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/NamedOperationTests.kt)
independently change the installed action, producer occurrence and field
on an otherwise compilable proposal.

The catalog author also used to treat an unquoted output reference as
ordinary text. The [signature reader](../../examples/goal-authoring/source_signatures.py)
retains its position and field until allocation. The source order of a
negative condition can differ from compiled arm order. Each arm gets its
own visible producer set. [Tests](../../tools/tests/test_installed_signatures.py)
check swapped arms, quoted data, incompatible signatures and references
that would escape a retry or the attempted body of a handler. These checks
apply to complete catalog declarations. They do not infer missing data flow
from natural-language proximity.

### Local verification of the follow-up

Two offline JDK 25 runs passed 505 and 353 tests, with 28 overlapping names.
The first covered all 317 frontend, 35 reference distribution and 92 CLI
tests plus 61 integration tests. The installed conformance command passed
326 checks. These overlap with the JVM suite. The documented two-call
example and a renamed installation also passed through the authoring host
using deterministic provider replies. No live model or private inputs were
used. The focused repository checks passed 168 tests. Local Python discovery
ran 1,224 tests with three skips and twelve observer failures. The environment
denied Unix-domain sockets. See the hosted tooling result on the current
revision for the observer tests. These runs do not establish native execution
or replace the independent merge gates.

## Evidence

- [Portable and scoped source checks](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/SourceGoalContractTests.kt) cover permutations, Unicode, duplicate fields, partial declarations and typed references.
- [Binding tests](../../flow-frontends/src/test/kotlin/org/flowlang/scenarios/DeclaredOperationsTests.kt) substitute schemas and reuse an accepted proposal against a different installation. The compiler must veto conflicting effects even when generation is bypassed.
- [Effective fields](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/SourceOperationScopeTests.kt), [direct reads](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/OperationDirectReviewTests.kt) and [joined reads](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/OperationJoinReviewTests.kt) distinguish an ordering proof from the value it accompanies.
- [Generated projections](../../flow-cli/src/test/kotlin/org/flowlang/cli/honest/GeneratedOperationProjectionTests.kt) exercise six generated installations, 39 compilations and 117 evaluations across three provider configurations. They include 81 negative verdicts. Cases vary capabilities, two joins, repeated consumption, direct fields, sibling regions and nested recovery.
- [Safety checks](../../src/test/kotlin/EnvironmentSafetyProductionIntegrationTests.kt) cover explicit overrides, finite input domains, sensitive destinations, opaque sites, runner placement and system configuration in both Flow and Intent.
- [Negotiation](../../src/test/kotlin/TargetNegotiationReportAnalyzerTests.kt) pairs undeclared siblings with explicit partial support. [Installed signatures](../../tools/tests/test_installed_signatures.py) test owner collisions and renamed operands.

Use the [reproduction commands](independent-operation-evidence.md#verification)
and review the exact PR head and merge checks before relying on a change.
The test cases above exercise public generated contracts. They do not
establish execution readiness for any new adapter.

## Module-owned meanings after dd1eeec7

A new action previously needed a meaning already known to the compiler.
The [installation example](../../docs/MODULE_OPERATIONS.md) now defines
a new meaning and a transfer without changing any source code or replacing
a packaged module. The local name belongs to one module, and a declaration
cannot also claim a portable capability. Standard names and their aliases
remain available to existing consumers.

| Boundary | What the check establishes | Counterexample |
| --- | --- | --- |
| Source and binding | The request retains the qualified identity and exact action. Only a matching installed declaration supplies description, fields, defaults, effect categories and required features. | A missing module, wrong namespace, padded action, incompatible literal or a bare fallback fails validation. |
| Control evidence | Module arguments remain data. A portable policy needs its own evidence. | A Boolean named `backup` cannot contradict a veto of portable backup or discharge a backup policy. A `dryRun` field cannot discharge a dry-run policy. A denial of the actual qualified operation still blocks it. |
| Data flow | A required operand needs the bound, public, typed and guaranteed output of the selected occurrence. | The [frontend test](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/ModuleOperationTests.kt) generates five pairs of owners, reverses registration order and changes the source occurrence or field without changing its type. |
| Planning and rendering | A task retains its exact semantic feature, declared effects, binding and effective parameters. A target still has to support the operation. | [Plan mutations](../../flow-adapter-runtime/src/test/kotlin/org/flowlang/generators/manifest/ModuleOperationMaterializationTests.kt) change both operand maps, inherited values, effects, feature requirements or the installed contract. |
| Replay | The host checks captured declarations during authoring and against the caller-selected installation for explicit replay. Provider binding hints are optional. | The [installed probe](../../tools/verify_infrastructure_goals.py) creates two post-build module files with a shared random local name, reads twice and writes from the first result. Replay survives relocation and rejects a single changed effect. |

For local verification the installed CLI also ran with three fresh namespaces
and randomized signatures. The checks compared plans with and without
compatibility suggestions, mixed a portable action with a module producer,
then changed ownership, types, guarantees, safety declarations and availability.
The public example and installed authoring check use deterministic inputs.
Neither needs a live model or private evaluation data.

Architecture checks exposed an outdated owner for the legacy normalizer on
the previous PR head. Its owner is the reference distribution. The updated
responsibility catalog records the lowering and effect checks that now use
the binding authorities. The checks themselves keep their original strictness.

## Module resource relationships after a381a11

A module can now name the input carrying an address, or a pair of inputs
carrying its key and scope. The type stays in the effect declaration.
Matching by type, parameter spelling or argument equality would incorrectly
merge two uses of the same type. Each bound effect retains its exact role in
the canonical graph, independent of the installation used later for review.
The [worked example](../../docs/MODULE_OPERATIONS.md#binding-effects-to-resource-addresses)
uses equal keys in different scopes and requires independent evidence for both.

| Boundary | Invariant | Verification |
| --- | --- | --- |
| Installation | The descriptor and programmatic catalog must provide a complete, public and type-correct set of bindings. | [Descriptor mutations](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/ai/ModuleResourceDescriptorTests.kt) cover all eight buckets, repeated types, shared scopes, mixed formats, conflicting roles, safety and snapshot mutation. |
| Compilation | Changing only the read parameter, key parameter or scope parameter changes graph identity. | [Compiler and snapshot tests](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/outcomes/ModuleResourcePreconditionTests.kt) also reject malformed addresses and secret references through Intent and direct Flow source. |
| Independent evidence | Address equality determines aliasing. Parameter identity determines coverage. Contemporaneous evidence is required for each claim. | [Signed reviews](../../flow-frontends/src/test/kotlin/org/flowlang/frontend/outcomes/ModuleResourceOutcomeTests.kt) exercise independent ownership, read and write aliases, late creation, missing producer evidence and invalid allocation claims. |
| Distribution | Projection and replay must retain every role. | [Materialization](../../flow-adapter-runtime/src/test/kotlin/org/flowlang/generators/manifest/ModuleOperationMaterializationTests.kt) and [installed replay](../../tools/verify_infrastructure_goals.py) change a role to another field with the same value. Relocation alone succeeds. |

Local checks passed 326 conformance cases. The installed probe added two
fresh modules after packaging. The provider input and both plan views agreed.
The public example returned two missing-observation results without execution.
The original data-copy proposal produced byte-identical plan views and a
byte-identical proposal review on the base and candidate builds. The review checks contracts and evidence. It does not establish that an
external implementation disclosed every side effect. No live automation,
private evaluation input, model promotion or release decision is involved.

## Second review of PR 305 at 4ff4155

The first revision checked the syntax of a deferred address before it knew
the producer. A reference with a valid name could survive with a sensitive,
untyped or optional value. A second weakness was using one operation selector
for two indistinguishable calls. The fixes follow the lifecycle of the claim.

| Priority | Counterexample | Change and regression |
| --- | --- | --- |
| P0 | A local alias hides a secret default, one arm of a merge carries the wrong address type, or a producer field is optional. | Validate references against the existing availability analysis at the consumer, visit each reachable producer and inspect its declared output. Exercise valid and invalid arms, shadowing and direct Flow source. |
| P0 | A plan binds an effect to an absent parameter or owner. An unresolved local edge shares the name of a workflow input. | Graph validation checks ownership, feature, effect projection, safety and complete role coverage. Resource review uses the unique resolved value edge. A local candidate prevents external fallback. |
| P1 | Two calls have identical meanings and input values. A snapshot of one might be submitted for the other. | The graph-bound selector can include the exact node ID. A signed four-operand review covers two calls. Omitting one role, redirecting a proof, removing the pin or changing its workflow prevents satisfaction. |
| P1 | A replay silently collapses a duplicate action or treats a boolean and a number as equal. | Check unique selected owners in each installation and compare typed canonical declarations. Preserve the historic field subset only for portable captures. |
| P1 | A valid implementation plan has class-style kinds, while the canonical plan has semantic kinds. | The presence of the flattened task view selects the implementation grammar. Both formats validate nested branches, handlers and effect bindings. Negative controls mutate the kind and delete a parameter in each projection. |

Matching by strings at the destination would lose shadowing, merge arms and
the real producer occurrence. Using a global union of both node vocabularies
would also admit a mixed plan. Keep source validation at compilation, compare
the role structure again at graph admission and match observations only to a
graph that has passed integrity checks. The public schema checks shape. The
compiler and materialization validator check relationships across fields,
including agreement between the two copies of a task.

## Resource lifecycle in PR 305

On top of 0a1912e, the missing unit of review was a generation of one address.
Per-call checks can accept a correctly signed read of an instance already
deleted earlier in the run. A second allocation of the same key can also make
an old handle look current. The [declaration and transition contract](../../docs/MODULE_OPERATIONS.md#resource-lifecycle)
now links those calls without a provider registry.

| Decision | Owner | Falsifying check |
| --- | --- | --- |
| Effect compatibility for one unordered set of roles | Semantic kernel | Enumerate traces up to five calls against an independent existence model. Reverse alias order and contradict the precondition or the final state. |
| Exact address at the point of use | Compiler validation | Pass a deleted key through two local names and an explicit merge. A different scope stays independent. Reconcile provisional lexical issues before checking joined values. |
| Issued address | Module contract and canonical graph | Substitute a sibling map output, drop the result or pass the issued field to a role of another resource type. |
| Invocation and physical generation | Attempt-aware outcome review | Reverse requirements and observations, redirect a signed binding, read after deletion, reuse a retired instance via upsert or relabel the old handle after a fresh allocation. |
| Reuse of portable effect contracts | Shared portable role lookup | A mixed run must establish the exact portable operand or stay unresolved. The existing intent authority still owns portable contracts. |

Allocation evidence names a result slot and binds both directions. Each logical
resource must match its own allocation, and another resource cannot claim that
same output through a binding assertion. A module allocation can flow through one or more
explicit preserving roles. Each role needs its own signed binding and independently
checked input. Historical portable allocations keep their existing forwarding rules.

The lifecycle fold checks unordered conflicts before applying authenticated
transitions. Unsupported concurrent shapes, missing roles, unconfirmed failed
changes and unknown generations prevent a successful assessment. No run order is reconstructed from observation
file order, lexical IDs or timestamps. Static validation can reject known
contradictions. It does not assert that external resources exist. Outcome version
1 has no authenticated trace and cannot offer generation tracking.

## Continuity review after dd8f17a

The [evidence contract](../../docs/RUN_EVIDENCE.md#resource-continuity) defines
the following checks independently of provider and operation names.

| Risk | Decision | Negative control |
| --- | --- | --- |
| A map with the right shape hides a different producer. | Carry an exact input-to-output relation in the graph and verify each transfer. | Drop an intermediate binding, swap equal-typed fields or change the generation. |
| A matching address hides unrelated scalar inputs. | Resolve the actual source for each coordinate before comparing the address. | Substitute an invocation, change the component role, contradict a shared input or remove evidence for one address. |
| A lucky schedule hides an unsafe parallel plan. | Derive ancestry once for capture and replay. Require exclusive non-read access across siblings. | Serialize a conflicting pair, leak a sibling output, omit a leaf or start before the join. |
| A rollback succeeded only as a command. | Compare typed baseline and final snapshots or prove absence on the exact deleted instance. | Change a fact type, insert another write, provide an early snapshot or omit presence evidence. |
| Clock ties hide causality. | Use the verified sequence and fork relation for creation and compensation order. | Read before creation with identical timestamps. |
| A failed handler appears to rethrow the original error. | Preserve the first actual terminal failure of the handler. | Stop before the trailing rethrow and substitute the original error ID. |

Static and runtime checks answer different questions. The compiler follows
known assignments and merges. The signed reviewer needs the actual source
for each transfer. It cannot certify an unobserved state change or a second
lifetime in v2. Recovery checks establish only the requested facts and
instance presence at observation time. A provider can still misdeclare
its effects or emit false evidence.

## Review against main after 2ccebd4

The comparison starts at a381a11, the merge of #304. The changes preserve
the module catalog as the owner of action signatures, the compiler as the
owner of value edges and the independent reviewer as the consumer of
observations. The planner and materialization checks are unchanged from
main. The signed payloads
extend v2 and v3 with optional fields. Use matching observer and CLI builds
for graphs with decisions or fail-fast forks.

| Drift found during review | Correction | Falsification |
| --- | --- | --- |
| Reviewers independently mapped a parameter to the effects of the whole call. | Use the captured module role or the portable catalog's operand contract in preconditions, outcomes, compensation and lifecycle review. | Give a read parameter credit for a sibling's creation. Repeat with a partially bound portable declaration. |
| A second decoder could assign a different meaning to a planner SET. | Share the canonical assignment projection. Validate references and the compiler merge separately. Follow the selected producer per invocation. | Rename the module, role and both coordinates, reverse declaration and arm order, remove a local from the executed path and exchange equal-valued witnesses. |
| An attempted fix for local Booleans added ordering edges to structural decisions. The plan had no matching predecessor evidence. | Restore the original planner. Resolve a bare Boolean only from values visible on the verified path. Alias assignments still require compiler-owned value edges. Keep implicit match fields separate. | Contradict a false alias, exercise partial existence and short-circuit guards, and verify that result-based conditions add no ordering dependency. |
| A fixed branch length hid early termination. A failure handled within one arm could be mistaken for the cause of sibling cancellation. | Partition invocation streams by canonical ancestry. Evaluate the disposition of each retry and try before confirming terminal failure. Use the actual join time. | Move a start past the failure, overlap a completion, cancel a reached or unrelated target, recover the alleged cause, or omit part of a suffix. |
| The replay and fidelity evaluators disagreed on which reads and recovery regions were admissible. | Share the retry bounds and declared-read predicate. Return the region matched by structural verification. Require a verified visit for run evidence. | Present a sibling as handler or a mutation as a read. Static fidelity still withholds an unconditional verdict for a conditional visit. |

Adapter certification on e70daca caught the ordering regression that the
first local selection missed. A direct reproducer reported
`planning.dependency.path.unordered`. Recheck the checkout-result, retry,
loop and match compositions plus the behavior matrix and certification
portfolio. Adding a permissive exception to materialization would hide the
original contract violation. No target-specific exception is needed.

The [trace contract](../../docs/RUN_EVIDENCE.md#admission-limits) records
the supported subset. The observer attests dynamic predicate results
and never-started calls. A missing event cannot replace that attestation.
A signed failure does not establish that a remote write left no effects.
Lifecycle rules are generic over declared roles and existing effect
transitions. A new transition family still requires a semantic definition.
Portable placement syntax still needs an exact action for a module-owned
operation. The source-only version 6 checkout contract retains its original
scope. No new scenario templates, provider dispatch or language aliases were
introduced.

## What remains specialized

- Free prose, natural-language guards, time expressions and some HTTP
  forms still use bounded language rules. Unicode identifiers do not
  imply general multilingual understanding. An unknown verb has no
  authority over a provider.
- The opt-in registry still has 12 templates and a fallback. It can rank
  unstructured legacy requests. The provision template still knows its
  supported resource and implementation. Legacy deployment can still add
  preparatory tasks in a preview. CLI planning requires a complete source
  declaration. Direct Kotlin clients still have access to the compatibility
  API through the reference distribution. No new template was added.
- A workflow failure flag applies to the whole workflow. It cannot limit
  rollback to a particular failed step or carry a notification recipient.
  Use an explicit attempt and a bound action for that. The clause reader
  covers bounded timing expressions. It can ask for confirmation of a
  shared qualifier and cannot interpret arbitrary coordination.
- Named declarations use one unconfigured system type per action and
  accept at most twelve clauses. Mixed named, placed and portable forms
  require separate review. An optional output cannot feed a required input.
- Portable and unbound steps still use standard capabilities. Module
  meanings require an exact action, a qualified identifier and the installed
  contract. Descriptors reuse existing data types and effect categories.
  A legacy list of effect labels cannot prove any resource address.
  An input-only binding does not establish an output allocation, domain,
  retry or recovery policy. Dynamic key and scope components require exact evidence.
  The text-only v7 format cannot distinguish identical repeated selectors.
  Use occurrence review for those. The v11 merge language is limited to
  explicit Boolean pairs. It still checks local assignments rendered by
  the canonical planner.
- Source polarity has legacy concept aliases, including recovery and
  approval. The special backup check handles assertions as well as work.
  General denials require a complete canonical clause. A denial qualified
  by a different resource can require human review.
- Named implementations in concrete adapters, the reference distribution,
  legacy type aliases and historical migration evidence still exist. Exact
  feature negotiation can downgrade an installation that relied on prefix
  matching. Declare each supported feature in that target's inventory.
  A compatibility result alone never permits native execution.
- A plan alone cannot prove that every unused output or descriptive
  field stayed identical across installations. Full declaration comparison
  uses the retained host snapshot and an explicit root.
- A contract can only be checked for the effects its owner declares.
  Independent runtime certification, held-out comparison, promotion and
  recovery closure remain outstanding.
