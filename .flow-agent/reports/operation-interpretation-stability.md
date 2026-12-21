# AI-A3-S4.12 · Operation interpretation stability

The baseline is merge 0a049a6e of PR #299. On the baseline a free step could
hide either a reversed source dependency or a cycle. A repair could also swap
the protected operation and its failure handler without changing the set of
capabilities. Each defect can survive a positive whole-request model review.

The candidate keeps precedence and handler constraints in the external provider.
The public Intent, compiler, adapter and authorization contracts are unchanged.
AI-A3, AR-06, AR-07, F-16 and F-20 remain open. EF-09 stays paused.

## Changes and remaining boundaries

| Input | Shared evidence | Remaining specialized responsibility |
| --- | --- | --- |
| Simple commands and an occurrence inventory | Catalog call, source clause and any proven precedence | Resolve imperative wording and distinguish a repeated command from a reference |
| Ordered procedures and record templates | Call and control tree, expanded positions and source-bound fields | Discover service routes, read the table and validate row membership |
| Corrected portable sketches | Rebuild the same operation tree after removing duplicates | Require separate evidence for deletion, retain explicit data dependencies |
| Typed guarded declarations | Existing structured operation tree and compiler review | Read declared Boolean inputs and bindings |

The shared operation model now retains complete source outlines across all four
free-text entry paths. The structural check compares occurrence identity and
control regions before matching fields to local literals or produced values.
A producer's identity and output survive identifier allocation. One visible
result cannot silently replace a different result of the same type. An
independent operation can move to another legal position with its source
object and its data edges intact. The original
clause key identifies a disputed result after temporal wording is removed.
Reconciled sketches retain the reviewed retry and failure policy. Verifying a
partial handler phrase must preserve additional reviewed fields. This
does not establish that the initial interpretation was correct. A free sketch
can still lack complete source evidence.

The [evaluation protocol](../../docs/GOAL_AUTHORING_GROUNDING.md#paired-provider-measurement)
compares both provider trees on identical public input with private criteria.
The historical cohort and fresh measurement have separate outcomes. No original
held-out request or expected answer was used to develop the provider.

## Deterministic evidence

The checked-in [order tests](../../tools/tests/test_partial_operation_order.py)
compare 2,880 permutations and projections against independently enumerated legal
orders. They include incomplete anchors, cycles and connectors in four languages.
The [repair tests](../../tools/tests/test_operation_repair_identity.py) cover
three entry paths for inverted handlers and 24 generated catalogs with 96 changes
to data edges. Valid ID reallocations must preserve the same result.

Additional development probes used synthetic inputs fixed before the implementation.
The figures below count correct decisions by the provider's ordering checks.
They are separate from live inference and from the checked-in suite.

| Probe | Merged baseline | Candidate |
| --- | ---: | ---: |
| 22 variations of four commands, four languages, two directions and 24 permutations | 2,832 / 4,224 | 4,224 / 4,224 |
| Exhaustively classified graphs of two to six commands | 1,139 / 1,200 | 1,200 / 1,200 |
| Projected orders with one or more missing anchors | 562 / 1,200 | 1,200 / 1,200 |

The first probe kept all 2,648 admissible or inconclusive controls on both
revisions. The baseline missed 1,392 of the 1,576 required rejections. The
second probe exposed 61 undetected cycles. The third probe retained all 562
valid projections and rejected 451 inversions and 187 cycles on the candidate.

The paired evaluator tests mutate the public request, provider and compiler
identity, selected rows, archive and measurement completeness. The batch replay
test requires identical bytes and rejects digest drift before dispatch.
The local tooling run had the same 12 observer failures as the clean baseline.
This environment denies Unix socket creation. Check hosted results on the PR
for the exact revision and merge candidate. The [merged #299 report](merged-architecture-remediation.md)
records the earlier push separately. A failed or unavailable paired comparison
keeps promotion blocked. New joins remain deferred.

The local offline Gradle build ran 2,678 JVM tests across 436 suites with no
failures or skips. The installed distribution passed all 326 conformance checks.
Of 898 Python tooling tests, 883 passed, three were skipped and the same 12
observer tests failed on this host. All 130 planning worker tests passed.
Agent validation, context generation and workflow matrix checks passed.
A separate deterministic process test exercised the installed host ledger for
refusal, ambiguity and budget exhaustion using synthetic responses.
These checks do not replace the live comparison.
