# AI-A3-S4.11 control paths and occurrence review

This [work package](../work-packages/path-sensitive-operation-review.yaml) starts from merged PR #290 at `1918ae659aa4c11ee151a5ac594b50b82ee138a7`.

## Reproduction and correction

A module with a public text output and an equally typed input was enough to reproduce the bug. One operation wrote its result under `then` and an operation under `otherwise` referenced it. The previous host returned `scope-ready` because the producer appeared first in the inventory. These operations cannot execute together.

The host now checks operation order, enclosing control identity and arm ancestry before dispatch and again when inspecting the compiled plan. An earlier position only supplies a direct value in the same arm or a descendant. This conservative rule deliberately requires separate semantics for joins. Public control paths produce a structured Intent layout for binding selection with the local profile. No branch or handler gains a serial dependency on a sibling alternative.

The compiler separately checks [confirmed reviewer criteria](../../docs/REQUEST_FIDELITY_REVIEW.md#operations-in-control-regions) on the canonical plan. It compares all required Boolean inputs, task identities, arm membership, retry bounds, original failure propagation and typed input origins. Version 9 remains linear. Private criteria never supply a prompt or a layout.

## Follow-up review

The first candidate allowed a pair of argument values to move between operations, accepted a provider-added schedule, reused the normalized spelling of a Boolean input for an operation result and dispatched workflows too deep to read back. The host now retains source rows, checks trigger types and budgets the enclosing JSON before dispatch. The shared operation builder reserves identifiers and derives references and prerequisites from the same allocation. The structured profile no longer rewrites a flat workflow after assigning result IDs. Flat Intent 2.0 captures remain supported.

The composed profile can consume a bounded decision with an explicit input and complete operation arguments in English, Czech or German. A live development probe exposed a second issue. A single text parameter allowed unrelated actions to compete with a read request. Selection now requires an action name or compatible protocol signature. In a protected sequence, affirmative terminal instructions belong to their own handler. A conflicting inference must not transfer a recovery decision to a sibling handler.

A second compiler probe produced a valid 21-operation tree with a branch inside a nested failure handler. On leaving the inner handler, the compiler tried to reinstall the outer `error` binding using paths from before the split. It threw an exception before publishing a review. The availability analysis now keeps shadowed values out of the visible symbol table and carries their producer coverage through branch splits, restrictions and joins. Each local scope restores its own value on the surviving paths. Loop variables and match error cases use the same mechanism. The availability budget accounts for this hidden state.

The operation order, retry anchors and per-record procedure used to accept a model-selected outcome alongside the operation list. They now use one separate outcome review before freezing the program and expanding it over records. Explicit terminal instructions are checked against the owning handler. Other recovery decisions must select an original source clause. The general sketch review applies the same outcome rule. The generated record tests now draw their expected outcome from the source instruction independently of the model reply.

An order reversal in a public development experiment changed the outcome for one of two independent operations using the same handler action. The anchored reader now presents each procedure with its own clauses and the shared instructions. It numbers those clauses locally, so moving a procedure does not renumber the evidence seen by its reviewer. Identical reviews within the same request are reused. The test compares the actual review requests in both orders and rejects missing, unrelated and explicitly negative evidence.

Selecting a real clause was insufficient when a response cited a prohibition or a data value. The provider now checks the effect of the selected clause in isolation before accepting inferred recovery. It requires a matching phrase outside masked values. The mutation tests include forged evidence, negated commands, an extra condition, a path and a quoted message. The independent compiled-plan check remains necessary.

Two public live cases demonstrated the difference between selecting valid operations and preserving the intended failure behavior. A terminal instruction can be anchored to the handler action even without a standard failure prefix. In the remaining cases the model first classifies the effect, then identifies the source. The set of possible effects stays constant as the number of source clauses changes.

A separate experiment reversed two retry procedures and changed their resource names, recipients and outcomes. One expected state moved to a different optional input. When two occurrences of the same portable operation assign a repeated literal to competing fields, the provider can now compare their source instructions and the installed contract before the final field review. It can only reassign an existing value within the same operation. Required inputs, identities, explicit assignments and ambiguous source matches are excluded.

The live portfolio also exposed a distinction between the condition that enters a handler and an additional predicate on continuation. The parser now isolates the leading failure condition before classifying the handler's terminal instruction. A second condition still requires its own control region. The original public case passed four compiled-plan simulations after this correction.

Reversing two records exposed an order-dependent fallback and a source/destination substitution that survived an initial table review. Repeated procedures now use the common operation outline. For repeated literal operands, the reader checks a relevant directional relationship independently of the proposed value and verifies its scope over the affected records. A reviewed value is pinned only after the resulting table passes the existing identity and association checks.

## Object identity during sketch repair

On `23859e44`, replacing the second protected object's name with the first object's name passed the program check. Replacing the second handler's destination with the first destination also passed. The program had clause evidence for these calls, but only pre-bound record arguments were compared with materialized inputs.

The program check now collects source-local portable objects in traversal order after validating the control structure. Repairs must retain the previously grounded objects, including optional recipients. The installed catalog supplies spelling alternatives. A named object from another occurrence cannot establish local ownership. Context, external module arguments and record columns keep their separate binding rules.

The compact retry projection rejects overlapping groups and references to other local policies. The full sequence reader can still represent shared work. A single named operand in a competing optional role requires a separate source decision before reassignment. These controls do not establish that the initial interpretation is correct. The independent compiler review remains necessary.

## Repeated work in a proposed sketch

The earlier occurrence check returned immediately when a workflow contained a control. In a development example with one bounded sample and one failure delivery, six calls survived. An independent decision now distinguishes separate instructions from duplicated declarations of the same retried operation. For the latter, the provider considers the existing retry positions, with at most 64 combinations. A candidate must retain each consumed result, keep both sides of every surviving handler and preserve ordering dependencies. Two distinct surviving layouts require correction. The check never combines calls across a Boolean decision or edits an already confirmed procedure.

Removing copies by itself did not establish input fidelity. The provider therefore realigns a corrected portable layout with its source clauses and sends those calls through the ordinary argument binder and operation tree. A workflow with existing references, context or external bindings keeps its original data edges. An explicit source sequence now constrains subsequent repairs even on a straight path.

The public archive example exposed an ordering phrase copied into a state field. The source review now checks complete phrases. Optional condition extraction first allows an absent state, then offers a constrained source-span selection if the returned wording is absent from that instruction. The handler phrase uses the same bounded spans as ordinary arguments.

## Verification

- Run `python3 -m unittest discover -s tools/tests -p 'test_authoring_source_occurrences.py'` for 24 combinations of extra declarations, independent repetitions, blocked deletions and the search bound. The catalog completion regression forces sketch fallback and checks the final control paths and operands.

- Run `python3 -m unittest discover -s tools/tests -p 'test_authoring_source_identity.py'`. A deterministic peer exercises 18 permutations of three independent procedures across English, Czech and German with identical limits. The 108 mutations substitute, remove or redirect an object or recipient. Positive controls repeat an explicitly named object and change an allocated ID and a catalog spelling.

- Run `python3 -m unittest discover -s tools/tests -p 'test_path_sensitive_operations.py'` to exercise generated nested inventories, sorted JSON round trips, unavailable values, invalid controls and private review preflight. The 50 generated cases vary installed names, scope positions, retry policies, failure disposition and selected earlier producers.
- Another 72 recursive cases vary the control tree itself. Each comparison reconstructs the observed tree, verifies the visible producer for every data edge and attempts a forbidden cross-arm reference. The suite also checks generated ID collisions and the nesting boundary.
- Run `python3 -m unittest discover -s tools/tests -p 'test_guarded_operations.py'` for 36 unscoped instructions with varying action order, language, identifiers and policies. Inference is simulated. Mutations include changing a system, changing an operand and selecting an unrelated action with the same argument type.
- Run `python3 -m unittest discover -s tools/tests -p 'test_authoring_source_controls.py'` for independently ordered handlers, conflicting outcomes, references to another handler's instruction and unsupported continuation.
- Run `./gradlew :flow-frontends:test :flow-conformance-kit:test --tests '*RequestFidelityConformanceTests*' :flow-cli:installDist`. The [paired example](../../conformance/operation-regions/observations.requirements.json) checks the schema and native compilation. The tests rename candidate labels, substitute literal conditions, move operations, alter arguments and change retry and recovery policy.
- Run `./gradlew :flow-compiler:test --tests '*AvailabilityNeutralJoinTests*'` to check restoration across local scopes. A producer available on only three of six surviving paths must remain unsafe to read. A local error must disappear if no outer binding existed. The installed scope test also nests a recovery handler inside a propagating handler, with an independent decision between two fallback actions.
- Run `python3 tools/verify_authoring_host.py --cli flow-cli/build/install/flow-core/bin/flow-core --infrastructure-only`. A deterministic peer selects installed bindings for a fresh external module. The local profile constructs the actual structured response. A separate Czech review checks the same proposal without a public scope. A German instruction exercises the composed profile with only a binding selection supplied by the peer. The native compiler must reject all five well-formed changes to control meaning. The host must refuse a schedule, swapped argument groups and an excessive depth. No live inference or external effect is required.
- Run `python3 tools/flow_agent_validate.py` and `python3 tools/flow_agent_runner.py`. Hosted checks and exact revisions are recorded on the PR. Local Unix socket binding returned EPERM. The same 12 deployed observer tests failed on the baseline and the candidate.

## Boundary

The profile consumes explicit branch, retry and failure decisions. Parallel, loop and match paths retain their existing canonical comparison behavior. Arbitrary-language control extraction, output joins and new executable target support remain open. The public nested example and developer-generated variants measure the documented subset. Keep their results separate from blind evaluation. A fresh sample cannot clear an earlier failure on a different request.
