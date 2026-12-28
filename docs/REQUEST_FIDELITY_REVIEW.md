# Independent request-fidelity review

`flow-core proposal` can evaluate a proposed Intent against a separate, reviewed requirements document. This is a bounded check of explicit requirements over compiler-authorized meaning. It does not measure comprehension of all natural-language intent or authenticate a reviewer.

```sh
flow-core proposal examples/proposals/faithful.json \
  --requirements examples/proposals/reviewed-requirements.json --out review-001
```

The two [complete examples](../examples/proposals) are packaged with the installed CLI contracts. Use a new output directory for each revision. Add an explicit `--target` and `--render` only when target materialization is wanted; a fidelity pass does not grant target support.

## Requirements input

Version 1 remains unchanged. [Version 2](../schemas/request-requirements-v2.schema.json)
adds exact string-literal semantic parameter filters to selectors, permits zero-count
resource exclusions and adds `value-from` producer/consumer checks. See the
[migration and bounded semantics](migrations/request-requirements-v2.md) and
[system lifecycle examples](../examples/system-automation/README.md).

The [version 1 schema](../schemas/request-requirements.schema.json) describes a separate JSON document. It repeats the complete typed original `request` (text, context and mode), names the expectation `origin`, records `confirmation` and a caller-declared `reviewerId`, and contains 1–256 requirements. The reader rejects unknown fields, duplicate keys, malformed/null values, scalar coercion, unsupported versions and input-budget violations using the existing bounded I/O policy.

Each requirement has a unique lowercase identifier, an exact nonblank `sourceQuote` from `request.userText`, and one typed `check`. Matching quotes demonstrate traceability, not that the check completely or correctly interprets that quote. The reviewer must inspect the mapping. The original request must equal the proposal's complete typed request; a changed answer, context or mode requires a freshly reviewed requirements document. The captured requirement bytes are immutable for the evaluation and identified by SHA-256.

`REVIEWER_AUTHORED` denotes independently written expectations. `MODEL_EXTRACTED` denotes an AI host's extracted list. Either can be `PROVISIONAL`; a pass requires `CONFIRMED` and a nonblank reviewer identity. These are caller declarations. The host must obtain and retain the user's actual confirmation and keep this file outside the candidate model's write authority. A local file is not a signed human approval, and the CLI cannot distinguish a person from an agent supplying it. The candidate envelope itself has no requirements/confirmation field and rejects attempts to embed one.

## Check semantics

Checks use the accepted canonical graph and existing capability/effect contracts, without scenario matching or target-specific interpretation.

| Kind | Bounded meaning |
| --- | --- |
| `capability-count` | Minimum and optional maximum occurrences; optional exact workflow name narrows selection |
| `forbid-capability` | No node anywhere in the graph has the named capability |
| `forbid-effect` | No declared effect matches domain/operation and optional exact resource; unknown effects require review |
| `require-effect` | Every selected node has the declared effect; an empty selection violates the requirement |
| `literal-parameter` | Every selected node has exactly the expected string literal in a canonical parameter; references and expressions require review even with a matching default |
| `before` | Every selected after-node has all matching before-nodes in its own workflow as transitive resolved ordering predecessors; empty or unrelated approval is insufficient |
| `value-from` (v2) | Each selected consumer uses an output of the uniquely selected producer through a resolved VALUE edge; optional object-field paths select a direct reference inside a literal object |
| `value-from.producerPath` (v8) | Exact field sequence within the selected producer's result. The consumer must directly read that field through a resolved VALUE edge from that producer in the same workflow. |
| `trigger-kinds` (v8) | Exact multiset of trigger kinds routed to each selected workflow. An optional `workflow` selects one named workflow, which must exist. The default checks every workflow. |
| `clarification` | A visible unresolved question; always requires review |
| `unsupported` | An explicit unrepresented requirement; always blocks a fidelity pass |

A reviewer can require an explicit manual start with `{"kind":"trigger-kinds","kinds":["MANUAL"]}` in [requirements v8](../schemas/request-requirements-v8.schema.json). This rejects a missing trigger, a second manual trigger, and any additional automatic trigger. An empty list requires no declared trigger routes. Schedule expressions, event filters and target-side job configuration are outside this check.

For a Helm regression, `{"kind":"value-from","producer":{"capability":"TRANSFORM"},"consumer":{"capability":"TEST"},"parameter":"target","producerPath":["text"],"evaluationScope":"SELECTED_OPERATIONS"}` checks that the regression consumes the rendered manifest text. The producer may have any step name. Reading its Boolean `ok` field, reading a different render's text, or using a filename literal violates the requirement. A computed expression or safe-navigation lookup requires review. The optional `path` selects a location within the consumer argument. The independent `producerPath` selects one to eight field names within the producer's result. Omitting `producerPath` preserves the existing whole-output check in every version.

Presence, required effects, literals and ordering are evaluated as satisfied only in flat workflows without structural controls or failure handlers. This avoids treating conditional or failure-path presence as guaranteed behavior. Capability/effect prohibitions inspect all graph nodes, including nested ones. Declared effects are not observations of a real external runtime. Checks do not prove successful execution, transactional behavior or live trust status.

Evaluation is bounded to 2,000 graph nodes, 10,000 edges and 256 combined ordering endpoints. Exceeding a bound yields review, never a pass. The compiler's independent validation and safety policy still apply. The evaluator rechecks graph authorization and the captured proposal snapshot before and after evaluation.

## Evidence and compatibility

Without `--requirements`, `proposal-review.json` retains [version 1](../schemas/proposal-review.schema.json) and `requestFidelity: unassessed`. Supplying the option selects [version 2](../schemas/proposal-review-v2.schema.json) and, after compilation is attempted, adds [request-fidelity-review.json](../schemas/request-fidelity-review.schema.json) atomically with the other artifacts. Interactive output includes the same fidelity evidence. Input/target-selection failures happen before fidelity evaluation and publish only the proposal review where publication is possible.

The fidelity report binds the requirements digest, compilation source and accepted graph digest. Each result points to its requirement by identifier and JSON location with a stable code. It does not copy user text, source quotes, question text or expected secret values into diagnostics. Plans still contain operational values.

| Fidelity state | Process behavior |
| --- | --- |
| `requirements-satisfied` | Only the confirmed listed requirements passed; continue to provider review and existing target gates |
| `violated` | Exit 4; retain planning evidence and withhold target artifacts |
| `review-required` | Exit 3; provisional expectations, ambiguity, dynamic values or uncheckable graph require review |
| `unsupported` | Exit 4; retain the unrepresented requirement and withhold target artifacts |
| `not-evaluated` | Compiler rejection; exit 4 with per-requirement non-evaluation and no graph/plan |
| `unassessed` | Requirements absent, or input/selection rejected before evaluation |

The standalone report uses uppercase enum names; `proposal-review.json` uses the wire strings above. Violations take precedence over unsupported requirements, which take precedence over required review. Thus adding a forbidden build to an already unsupported request still exposes the violation. Every report keeps `scope: confirmed-requirements-only` and `naturalLanguageCompleteness: unassessed`. A pass means nothing about unlisted constraints.

## Corpus and next step

The [12-case corpus](../conformance/authoring/README.md) has independent expectations, six development cases and six cases reserved from future model prompting/tuning. It covers deployment, backup/restore and certificate maintenance, including ambiguous and unsupported requests. Deterministic conformance validates inventory, exact expectation hashes, outcomes, structural diversity against scenario examples and controlled mutations.

The original production-deployment request requires failure-only notification. Its candidate intentionally contains an unconditional notification; the independently recorded `OPERATION_FAILURE_SCOPE` blocker prevents a pass. Existing Intent cannot express this operation-specific failure predicate. External atomicity and live trust verification are also explicitly unsupported. Resolving these requires separate semantic or host evidence work, not a convenient adapter workaround.

AI-A3 will add a configured external model host, actual confirmation handling and captured bounded repair attempts. No model calls or model-quality measurements are part of this implementation.

## Effective inputs and direct references

For the closed source selectors in versions 6 and 7, review includes the
compiled task input names. An installed action cannot silently add a default
or inherit an extra system value. Generated metadata belongs only to the
portable lowering that introduced it. The original source slots and their
case-sensitive values remain authoritative.

Versions 9 through 11 check direct projections against the compiler's
captured public signatures. A required receiver needs a guaranteed output.
Sensitive, secret or untyped outputs cannot prove a reference. A direct
read and explicit ordering may connect the same pair of tasks. Each
requires its own evidence. Two fields read from one result share a root
dependency but must each name the correct field. Missing, duplicate,
unresolved and unexpected edges fail the review. Only version 11 can
establish a projection through a pair of local assignments and a merge.

## Ordered occurrences

[Requirements v9](../schemas/request-requirements-v9.schema.json) identifies each occurrence by its one-based position in a closed linear workflow. Earlier versions retain their existing selectors and meanings. A sequence may contain identical operations. Each operation after the first needs its direct predecessor in the compiled ordering dependencies. A separate `valueFrom` entry names an earlier position and output for a particular input. The reviewer never needs a provider-generated node ID.

There are two origins. The bounded reader reconstructs `SOURCE_DECLARED` requirements by parsing the original request. A reviewer can independently supply `REVIEWER_AUTHORED` requirements for text in any language. That document needs a reviewer ID, a confirmed decision, an exact request copy and a concrete action per occurrence. Its quotes must concatenate to the original text, including punctuation and whitespace. This enforces complete textual coverage. The reviewer remains responsible for the meaning of each quoted instruction. The compiler does not authenticate the reviewer or claim general language understanding.

For example, save the following independent review as `review.json`. The two requests are deliberately indistinguishable by capability and input values.

```json
{
  "formatVersion": 9,
  "origin": "REVIEWER_AUTHORED",
  "confirmation": "CONFIRMED",
  "reviewerId": "operator",
  "request": {"userText": "Read the meter. Read it again.", "context": {}, "mode": "DRAFT"},
  "requirements": [
    {"id": "first", "sourceQuote": "Read the meter. ",
     "check": {"kind": "operation-at", "position": 1, "implementation": "meter", "action": "sample",
               "capability": "VERIFY", "inputs": {"station": "Lake-4", "record": true}}},
    {"id": "second", "sourceQuote": "Read it again.",
     "check": {"kind": "operation-at", "position": 2, "implementation": "meter", "action": "sample",
               "capability": "VERIFY", "inputs": {"station": "Lake-4", "record": true}}}
  ]
}
```

The example requires a matching installed module and a proposal for that request. Run `flow-author check --run SESSION --requirements review.json --json` or `flow-core proposal proposal.json --requirements review.json --out review`. A third operation consuming a Boolean result could specify `"valueFrom": {"record": {"step": 2, "output": "ok"}}` alongside its other inputs, leaving `record` out of `inputs`. The comparison checks the actual result owner, output name and resolved edge. Changing the reference to step 1 fails even if the operations share every other property.

The check accepts literal strings, booleans and signed 32-bit integers. It rejects implicit arguments, extra inputs or operations, unreviewed system configuration, hidden control nodes and automatic triggers. A confirmed review cannot waive unresolved source clauses or make an unsupported adapter executable. For branch, retry and failure-region checks use the existing independent requirements contracts.

## Operations in control regions

[Requirements v10](../schemas/request-requirements-v10.schema.json) is a confirmed, reviewer-authored inventory of one structured workflow. It extends the occurrence vocabulary with the [control paths](GOAL_AUTHORING.md#declaring-control-regions) used in scope declarations. Use v9 for a linear inventory. The v10 reader requires at least one control, an exact action for every operation, a reviewer ID and contiguous quotes covering the complete original request. The reviewer owns interpretation in any language. These private criteria are separate from the public operator scope and are withheld from the model.

Run the paired [proposal](../conformance/operation-regions/observations.proposal.json) and [review](../conformance/operation-regions/observations.requirements.json) from a checkout.

```sh
flow-core proposal conformance/operation-regions/observations.proposal.json \
  --requirements conformance/operation-regions/observations.requirements.json --out observation-review
```

The example requires one retry inside a conditional arm and a handler that propagates the original failure. A recovered failure changes the result of the entire enclosing attempt. Merely moving the retry around both arms changes which work may be repeated. Either change violates the review, even when the action list and every literal stay identical.

The evaluator walks the compiler's canonical plan and checks exact control membership, required Boolean input names, the absence of defaults, task identity, literal types, dependencies and resolved output fields. Review is structural and bounded by 256 requirements and the existing Intent limits. It does not enumerate runtime paths or establish that a target can execute them. Direct references across joins, computed predicates, parallel generation, unbound approvals and global failure handlers are outside v10. A successful assessment cannot override a partial automatic source reading or replace placement and target checks.

## Independent review of joined fields

Use [requirements v11](../schemas/request-requirements-v11.schema.json) when a
structured workflow consumes a field selected by a completed Boolean decision.
Keep the independent requirements out of the model input. The reviewer writes
one ordered row per operation, including the exact action and literal arguments.
The quotes together must reproduce every character of the request. The input
below belongs to the third row of the [sample review](../conformance/operation-regions/joined.requirements.json).

```json
{
  "valueFrom": {
    "body": {
      "join": {
        "then": {"step": 1, "output": "json"},
        "otherwise": {"step": 2, "output": "json"}
      }
    }
  }
}
```

Positions count calls from one in source order. The first call of this pair
must be directly inside the true arm, the second directly inside the false arm
of the same condition. Both need the same parent path. Consume the result after
the condition, in the same parent or in a later sibling's descendant. A result
cannot escape its enclosing attempt, handler or retry through this mechanism.

Run the [proposal](../conformance/operation-regions/joined.proposal.json) in a
fresh directory with the installed command.

```sh
flow-core proposal conformance/operation-regions/joined.proposal.json \
  --requirements conformance/operation-regions/joined.requirements.json --out ledger-review
```

The example requires two local projections, one sibling merge and five
resolved data links with corresponding ordering evidence. The compiler's merge
records identify the aliases. Their assignments establish the actual fields.
The evaluator checks each receiving argument, even when two reads share a
channel. Use a single merge for a repeated pair. Renaming local identifiers
consistently preserves the result. Changing both projections to `ok` still
compiles in this example and fails the independent check. A graph-wide join
mismatch reports `FIDELITY_OPERATION_JOIN` across the closed inventory.

The compiler snapshots the input and output declarations for each bound
action. V11 checks every direct and joined read against those declarations.
The source fields must exist and have one common concrete type. The receiving
input must declare that type or accept any value. Required inputs need
guaranteed outputs. Sensitive fields, secret values and untyped producers
cannot establish this evidence. Even if the reviewer and proposal agree on
an undeclared name, the review fails. This check concerns the declared
interface. Actual service responses remain outside the compiler.

A v11 inventory requires at least one join. Other arguments can use the
ordinary direct reference shape. Versions 9 and 10 continue to accept only
direct references. A partial pair, mixed reference shapes, a direct reference
crossing arms, extra local statements and non-confirmed criteria cannot pass.
Neither the reviewer nor a successful comparison grants execution authority.
