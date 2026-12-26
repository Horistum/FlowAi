# AI-A3-S4.12 · Operation interpretation stability

The baseline is merge 0a049a6e of PR #299. On the baseline a free step could
hide either a reversed source dependency or a cycle. A repair could also swap
the protected operation and its failure handler without changing the set of
capabilities. Each defect can survive a positive whole-request model review.

The candidate keeps precedence and handler constraints in the external provider.
The public Intent, compiler, adapter and authorization contracts are unchanged.
AI-A3, AR-06, AR-07, F-16 and F-20 remain open. EF-09 stays paused.

## Follow-up after de4b7c7f

[Independent measurement and source decisions](authoring-replay-and-decisions.md)
records the P0–P4 design, the five missing archives, the five measured misses
and the scope of local regression evidence. Neither gate may be waived.

## Review after 0d7e1665

[Matched measurement](https://github.com/Horistum/FlowAi/actions/runs/51807523106)
found no gain or regression against main on the 19 measured pairs. Both
providers passed the same 15 trials. All 15 assessed plans passed on each
side. Five historical archives were unavailable before inference. Neither
the four misses nor the unavailable inputs count as passes.

| Cohort | Main | 0d7e1665 | Signal on both providers |
| --- | ---: | ---: | --- |
| [Fresh](https://github.com/Horistum/FlowAi/actions/runs/51807523106/job/160164754651) | 5/6 | 5/6 | Unclassified refusal |
| [Repeat 50899283151](https://github.com/Horistum/FlowAi/actions/runs/51807523106/job/160165132698) | 5/6 | 5/6 | Retry placement ambiguity |
| [Repeat 50991435166](https://github.com/Horistum/FlowAi/actions/runs/51807523106/job/160165211762) | 5/6 | 5/6 | Workflow drafting phase limit |
| [Historical selection](https://github.com/Horistum/FlowAi/actions/runs/51807523106/job/160164874451) | 0/1 | 0/1 | Unclassified refusal |

In each complete batch two groups passed both formulations and one group
was mixed. One draft hit a phase limit after the dispatch had spent 1,517
output tokens of 4,096. None of the four misses reached the full dispatch
limit. The provider stopped before assessment in every miss. The aggregates
cannot establish why the model chose those responses.

Two independent, synthetic experiments identified concrete implementation
defects in the affected stages. Neither uses the private inputs or answers.

- A controlled character-level decoder (seed 301758) supplied generated
  operation names and long identifiers in four languages. The earlier
  provider repeated the same drafting cap three times. With a surplus
  beyond the review allowance, the last draft recovered 32 of 32 longer
  programs, up from zero. Both revisions accepted all 32 short controls
  on the first attempt and rejected all 32 oversized programs. The
  [tests](../../tools/tests/test_catalog_inference.py) also cover context
  cutoffs, short budgets and mandatory source review.
- The retry placement probe (seed 8821733) generated 72 catalog pairs in
  three languages. The earlier provider rejected all 144 uniquely ordered
  placements as ambiguous and allowed 216 malformed assignments. Applying
  source precedence before counting feasible alternatives recovered all
  144 placements. Checking scope ownership and policy coverage rejected all
  216 malformed assignments. Both revisions accepted all 72 valid controls
  and rejected all 72 genuinely ambiguous placements. The [regression
  suite](../../tools/tests/test_retry_placement_evidence.py) also checks
  quoted quantities, grouped work, record counts and retained producers.

These are controlled results. The three complete batches remain pinned for
the next comparison alongside all original archives. The paired evaluator
classifies known provider diagnostics separately from the acceptance decision.
Unknown messages remain unclassified. Neither an unavailable archive nor an
improved synthetic result can clear an independent miss.

## Review after 61a1db05

[Live measurement on 61a1db05](https://github.com/Horistum/FlowAi/actions/runs/50991435166)
passed 32 public trials across 22 scenarios. In both the fresh and repeated
batches, each provider passed the same five of six trials. One fresh trial
exhausted a budget and one repeated trial was ambiguous on both sides.
Both passed one of five measured historical failures. A further two historical
trials had no valid aggregate after three provider timeouts. Neither revision
gained a pass over the other. The 11 assessed plans passed on each side.
Six measured misses occurred before independent plan assessment.

These aggregates support investigating generation and accounting. They do
not reveal which private case encountered any particular code defect. The
following reproductions use new synthetic requests and controlled replies.

| Reproduced defect | Correction | Evidence |
| --- | --- | --- |
| An incomplete multi-input extraction discarded recoverable data. | Use the same typed input signature for full and partial omissions. Review only unassigned fields against unused local sources and visible results. | [Generated masks and negative controls](../../tools/tests/test_required_input_evidence.py) |
| Adding a missing output reference was rejected while the valid recipient stayed unchanged. | For one disputed occurrence, reconstruct its full input inventory independently of the two proposed calls and require an exact match. | [Omission and control visibility tests](../../tools/tests/test_source_omission_review.py) |
| A correction to one result description could erase another accepted parameter. | Validate every replacement against current assignments and retain unrelated inputs and prerequisites before updating consumers. | [Consumer review](../../examples/goal-authoring/source_slots.py) |
| A phase limit could trigger a full redraft or a refusal with ample remaining budget. | Restart at most one structured decision with a larger allowance within the same dispatch. Reserve decoding capacity before optional interpretation. | [Limits and receipt mutations](../../tools/tests/test_catalog_inference.py) |
| A changed repair history or a claim that a nonexistent simulation failed could be counted. | Reconstruct the public repair inputs and replay assessment decisions for both passes and misses. | [Paired measurement mutations](../../tools/tests/test_compare_authoring_providers.py) |

The extraction probe used seed 702105, generated field and operation names,
two to five required fields, four languages and every omission mask. Both
versions passed 16 complete and 16 fully empty controls. With some fields
omitted, 61a1db05 passed 0 of 208 and this change passed 208 of 208.
A second probe (seed 169744) varied operation and operand names in four
languages. When a disputed call omitted a result reference, the earlier
revision recovered 0 of 64 references and the candidate recovered 64 of 64.
Both accepted all 64 complete controls and rejected all 64 unchanged faulty
repairs. Across eleven quoting styles, a word inside a quoted operand needs
its own occurrence to support a separate assignment.

A separate test interrupts each of six structured decisions in four languages.
All 24 runs retained the intended order, inputs and prerequisite. These tests
measure handling of controlled model replies. They cannot establish live
model accuracy or infer the cause of the six earlier misses.

The [paired protocol](../../docs/GOAL_AUTHORING_GROUNDING.md#paired-provider-measurement)
now reports resource totals and fixed diagnostic groups. Both recent batches
can be pinned together with the original six archives. Missing or expired
archives still block promotion, even when every available comparison passes.
See [PR #300](https://github.com/Horistum/FlowAi/pull/300) for revision-specific
checks and remaining coverage. The model, public contracts, dispatch budget,
timeout and all-trials acceptance rule remain unchanged.

## Follow-up verification

The [previous comparison](https://github.com/Horistum/FlowAi/actions/runs/50899283151)
on 68e89012 passed the nine public shards. On the [fresh batch](https://github.com/Horistum/FlowAi/actions/runs/50899283151/job/157115371453)
both providers returned five correct plans and one ambiguous outcome. On the five
historical trials with valid initial measurements, each side passed one and missed
four. A [timeout](https://github.com/Horistum/FlowAi/actions/runs/50899283151/job/157115371115)
left two trials unmeasured on that attempt. These numbers belong to the previous
provider. The full fresh batch is pinned alongside the six archives for the next run.

### Source corrections

Synthetic counterexamples showed that the first extraction could discard an
available input, lock in a disputed literal or omit a different operation's
verified optional field. A handler and ordinary work could trade objects.
An independent step could become immovable when a handler used the same
capability. The [provider correction](https://github.com/Horistum/FlowAi/commit/452a6ebae489bb27dbc6c61eb27a3443206069da)
retains the selector and ordinal of each occurrence. New assignments require
a complete review before they can constrain later proposals. A disputed
assignment must change, with evidence local to the same clause or a visible
result. A direct unambiguous object and previously verified inputs stay fixed.
Clause-level verdicts do not localize a mistake to a specific field.

The order check follows possible normal and exceptional paths. A failure can
follow any prefix of a protected sequence. An inner handler that propagates
can constrain its enclosing handler without constraining a subsequent success
step. Repeated literal anchors alone cannot establish a unique source mapping.

### Independent measurement

The [paired evaluator](https://github.com/Horistum/FlowAi/commit/c4af30001f3be19bb2465f1b996ce77e653dab30)
checks the retained provider and compiler evidence for each dispatch. The
positive verdict also needs the same independent criteria and successful plan
review. Missing counters, contradictory review states and infrastructure errors
invalidate a comparison. The report separates all selected requests, assessed
plans and [robustness across equivalent formulations](../../docs/GOAL_AUTHORING_GROUNDING.md#paired-provider-measurement).
The all-trials acceptance rule is unchanged.

### Follow-up tests

The probes below used new synthetic data. They isolate one behavior at a time.
None estimates live model accuracy.

| Experiment | 68e89012 | Updated provider |
| --- | ---: | ---: |
| Generated nested control trees, seed 235653 | 773 / 2,500 | 2,500 / 2,500 |
| Three commands in four languages, complete extraction | 24 / 24 | 24 / 24 |
| Same construction with at least one required input omitted | 0 / 168 | 168 / 168 |

The first experiment independently enumerated success and failure traces inside
a single top-level region. The previous checker accepted all 1,727 inversions.
The second and third used scripted model replies with generated operation,
argument and resource names. A missing input previously led to a question.
The checked-in [control tests](../../tools/tests/test_scoped_operation_order.py)
and [generated input tests](../../tools/tests/test_operation_properties.py)
cover these behaviors. The earlier order probes also passed all 4,224, 1,200
and 1,200 decisions on the updated provider.

Local verification on provider tree `43cf0ddf20285c74d0e622ec999ad838cac57a93`
passed 2,678 JVM tests across 436 suites, all 326 installed conformance checks
and 130 planning worker tests. Python tooling passed 912 of 927 tests. Three
were skipped. The 12 failures match the clean baseline observer suite because
this host denies Unix socket creation. Agent validation and context generation
passed. Six additional synthetic sessions with the installed compiler exercised
first-pass success, a repaired plan, a repeated proposal, repair exhaustion,
clarification and a call limit. These fixtures skipped the live-provider identity
requirement for the local probe only. No live result is claimed here.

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

## Initial deterministic evidence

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
Of 901 Python tooling tests, 886 passed, three were skipped and the same 12
observer tests failed on this host. All 130 planning worker tests passed.
Agent validation, context generation and workflow matrix checks passed.
A separate deterministic process test exercised the installed host ledger for
refusal, ambiguity and budget exhaustion using synthetic responses.
An additional synthetic trial through the installed compiler returned exit 3
and an admitted graph with an unanswered required question. The scenario
evaluator kept the pending decision and the paired evaluator classified it
as ambiguous. These checks do not replace the live comparison.

## Live evidence before the evaluator correction

On [ae37a0ac](https://github.com/Horistum/FlowAi/commit/ae37a0ac78904b12fce9584aec78293d98149375),
[Flow CI](https://github.com/Horistum/FlowAi/actions/runs/50860159747) and
[adapter certification](https://github.com/Horistum/FlowAi/actions/runs/50860160042)
passed. The [live workflow](https://github.com/Horistum/FlowAi/actions/runs/50860159771)
ran all 32 public scenarios successfully. Both providers passed the
[six fresh independent trials](https://github.com/Horistum/FlowAi/actions/runs/50860159771/job/156979841378)
without repairs. The previously failed cases were measured separately.

The [final retry](https://github.com/Horistum/FlowAi/actions/runs/50860159771/job/157073150227)
completed the comparison across all six archives. Each side ran the same
seven previously unsuccessful trials.

| Provider | Correct | Incorrect plan | Refusal | Ambiguity | Exhausted budget |
| --- | ---: | ---: | ---: | ---: | ---: |
| Merged base | 2 | 0 | 2 | 3 | 0 |
| Candidate | 2 | 0 | 3 | 2 | 0 |

Both sides passed the same two trials. Two refusals and two ambiguous outcomes
remained unchanged. One ambiguity became a refusal. The seven cases were
selected for earlier failures, so these counts cannot estimate the success
rate on all earlier inputs. No gain or pass-to-fail regression was observed.
The five common misses block promotion.

Two previous attempts on one archive produced no valid aggregate. The old diagnostic
did not distinguish a provider error from an integrity failure. The evaluator
now reports fixed non-content labels. A separate synthetic test found a pending
decision could be overwritten by a second review. The information available
from those runs does not establish that this caused either interruption.

The evaluator correction at 68e89012 left provider tree `0f3deaca88e23e84cd96894565b8345dcb4b507d`
unchanged. See [PR #300](https://github.com/Horistum/FlowAi/pull/300) for
the results by revision. A valid comparison requires all selected trials.
