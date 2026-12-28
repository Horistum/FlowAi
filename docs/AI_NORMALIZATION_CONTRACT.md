# AI Normalization Contract: "AI proposes, the standard decides"

Flow's normalization layer turns free or AI-authored text into the Standard Intent Model
(`IntentDocument`). A provider proposes meaning; the standard independently decides whether that
proposal may cross the compiler boundary.

## Provider-neutral seam

```text
free text
  │
  ▼
AiIntentProvider.normalize(AiIntentRequest)
  │
  ├── normalizedIntent : IntentDocument
  └── report           : NormalizationReport (advisory)
  │
  ▼
ReviewedAiProposalFrontend
  │ deterministic source envelope: provider + exact request + complete response
  ▼
FlowCompilationService
  │
  ├── independent proposal review
  ├── shared Intent validation and lowering
  ├── shared Flow validation and planning
  ├── CanonicalExecutionGraph construction and validation
  └── source- and graph-digest-bound authorization
  │
  ▼
CompilationUnit
```

`AiIntentProvider` is the provider-neutral seam. The shipped
`ScenarioPackIntentNormalizer` is deterministic and offline, so the full boundary remains
reproducible without network access or vendor-specific model behavior. A model-backed provider is
another implementation of the same interface; Flow core does not call a particular LLM service.

## Declared operations and optional compatibility templates

The installed `normalize` command accepts a complete [source declaration](GOAL_AUTHORING.md)
without enabling a scenario provider. Try these two requests.

```bash
flow-core normalize --lower \
  'Verify resource cleanup, then back up Basin-8 to Vault-9, then verify resource Basin-8. Never deploy.'
flow-core normalize --lower \
  'VERIFY resource=Delta, then validate operation=North, then verify resource=Quay. Never notify.'
```

The first draft inspects a resource named `cleanup`. The second preserves
`North` as a value of `operation` on a `VALIDATE` step. Its required feature
is `standard.validate`. Neither request selects a scenario. The CLI checks
the compiled graph against the captured declaration before target projection.
The source is evidence for review and grants no permission to run a task.

Use canonical capability names with underscores or spaces. Names are
case-insensitive, while parameter keys and values preserve their spelling.
A portable clause accepts 1–16 distinct named text fields from the standard
catalog and must include its required fields. Text can include letters and
combining marks. Omit binding metadata. Numeric and Boolean values, secrets,
references and switches such as `dryRun` require a different contract.
The existing repository and image operand checks still apply. An unsupported
qualifier, overlapping portable selectors or an unknown argument stops
the declaration. A final `Never <capability>` or `Do not <capability>` clause
is a prohibition. The reviewed compiler also applies complete prohibitions
from the retained request to externally proposed steps and failure actions.

### Named actions without placement

An explicit call uses `Use MODULE.ACTION CAPABILITY` followed by zero to
sixteen named arguments. Use the exact installed module and action spelling.
The capability independently states what the implementation must do. This
also distinguishes actions with the same signature in the same module.
Arguments keep the spelling of text, signed integers and Boolean literals.
For example, the following command plans two calls without contacting a service.

```bash
flow-core normalize --lower \
  'Use rest.call CALL_API method=GET path=/healthz, then Use rest.call CALL_API method=POST path=/audit body=@1.json.'
```

Here the second argument `body` accepts a JSON value, and it is optional.
The reader records `@1.json` as a reference to the first occurrence. A
nonadjacent producer needs its own value edge even when a different step
immediately precedes the consumer. These calls use the existing v9
occurrence contract. Keep placed, portable and named calls in separate
automatic declarations. The bounded reader accepts up to twelve clauses.
Keep target selection explicit if a deliverable is requested. Use a reviewed
proposal for more complex control or mixed forms.

The capability slot can also hold a [qualified module operation](MODULE_OPERATIONS.md). Use its exact namespace and name together with the corresponding installed action.

### Compatibility previews

`normalize --scenario-pack` preserves the old suggestion surface. It uses
declaration composition first. A partial declaration yields a clarification.
An unrecognized owner, runner, destination or managed environment cannot
silently become a supported provisioning hint.

When `--lower`, `--pipeline` or `--render` is requested, the CLI always
uses the declaration reader and checks source fidelity before publishing a
plan. The compatibility flag cannot authorize an inferred sequence. Unstructured
requests that used to lower solely from a trigger match now require an explicit
declaration or a reviewed proposal through `flow-author plan`. This change
leaves the external provider and independent proposal review routes available.

An ordinary notification and a notification on failure have different
owners. A workflow failure flag runs on any workflow error. The compatibility
provider keeps failure-only work out of ordinary steps. It asks for a decision
if it cannot place a shared qualifier. An ordinary notification can use
`--channel`. An absent channel stays unspecified. To address a failure
message to a particular channel or limit recovery to one operation, declare
an explicit handler with an installed action. Standalone rollback remains
an ordinary operation.

A fragment in a later sentence can rule out a template without establishing
the meaning of the whole request. For example, an inspection qualified by
an earlier approval needs its own review. The optional normalizer asks for
clarification. An independently supplied proposal still goes through the
original review, compiler and target checks.

This path accepts draft-mode source contracts 6, 7 and 9. Use the same
explicit target for a named deliverable and omit unrelated context defaults.
For scoped calls the named installed module must have a unique matching input signature for
the declared capability and a single system type with no implicit
configuration. Supply typed arguments and use `@1.field` to read an earlier
result. A required input needs a guaranteed output. Unsupported bindings,
sensitive values, undeclared defaults and ambiguous ownership require review.
Existing safety and compilation checks still apply.

Library callers can pass an environment policy, module catalog and source target catalog to
`OperationIntentNormalizer` from `flow-frontends`. The optional `ScenarioPackIntentNormalizer`,
the deprecated `RuleBasedIntentNormalizer` and the registry now ship in
`flow-reference-distribution`. Existing Kotlin consumers using them need
that artifact as well. Their package names are unchanged. Use `draft(request)` to retain
`sourceRequirements` alongside the proposal and run
`RequestFidelityEvaluator.evaluate` on the accepted compilation unit.
Only the grammar supplies these criteria. Confirmation by a reviewer is a
separate step. Ordinary prose outside the declaration grammar still uses
ranked templates when the caller opts in. Use structured Intent for
branches, retries and failure handlers.

## Provider reports are advisory

A provider's confidence, risks, assumptions, open questions and explanation are retained as
frontend evidence, but they do not authorize lowering or materialization. A probabilistic or
adversarial provider could otherwise emit destructive intent while reporting that nothing is
risky.

`ReviewedAiProposalFrontend` captures a deterministic JSON source view containing:

- the provider identity;
- the exact typed `AiIntentRequest`;
- the complete `AiIntentResponse`, including the normalized intent and report.

The SHA-256 digest of those bytes becomes the proposal source digest bound by compilation
authorization. Property and map iteration order do not affect the encoded bytes. Provider
identity, prompts, confidence and explanations may change the source digest, but they are outside
`CanonicalExecutionGraph` identity and cannot change its semantic digest unless the normalized
intent meaning changes.

## Standard-owned review

Proposal review is owned by `FlowCompilationService`, not by a CLI command or provider. The service
uses `IntentProposalReview` to re-run the standard's `IntentCapabilityValidator` over the emitted
`IntentDocument`. It does not trust the provider's self-reported report fields.

A rejected proposal stops at `CompilationStage.PROPOSAL_REVIEW`. No AST lowering, Flow validation,
planning, canonical graph construction or materialization authorization occurs. The rejection
retains both the proposal and the independently derived review evidence so callers can explain the
failure without reconstructing it.

An accepted proposal then enters the same Intent validation, lowering, Flow validation, planning,
graph construction and authorization path used by strict Intent YAML. The service checks that the
proposal-review validation and shared Intent validation are identical. Drift between those two
standard-owned decisions fails closed.

`AiIntentResponse.assertUsableForLowering()` remains a provider-report quality check used by strict
normalization modes. It is not a security or compiler authorization boundary.

## Capability-mandated safety

Mandatory control requirements are standard semantics, not an AI-only dialect.
`IntentCapabilityValidator` delegates to `CanonicalControlRequirementAuthority`, which derives and
checks capability-owned requirements for every frontend. Examples include:

| Capability | Canonical requirement |
|------------|-----------------------|
| `DATABASE_MIGRATE` | backup or restore evidence |
| `DEPROVISION` | approval evidence |

A provider that omits a required control cannot escape it by leaving the normalization report or
intent policy silent. The same rule applies to reviewed AI proposals and hand-authored Intent YAML.
For example, a database migration without backup evidence is rejected with
`SAFETY_REQUIRES_BACKUP` before lowering.

## Authorization and materialization

An accepted reviewed proposal produces a `CompilationUnit` that retains:

- proposal provider, request and response;
- independently derived proposal-review evidence;
- shared Intent and Flow validation evidence;
- the canonical graph and semantic digest;
- `ExecutionPlan` and `CanonicalExecutionPlan` compatibility views derived from that graph;
- `CompilationAuthorization` bound to the exact proposal source digest and graph digest.

Product code may materialize a reviewed proposal only from that source-bound `CompilationUnit`.
Direct proposal-review-to-planner composition and compatibility-plan substitution are architecture
violations enforced by AR-01 conformance checks.

## Honest guarantees

This boundary guarantees that:

- a provider cannot authorize its own output by under-reporting risk;
- changing provenance or provider metadata cannot silently change canonical execution meaning;
- changing normalized semantic meaning changes the canonical graph digest;
- invalid proposals fail before lowering and planning;
- all accepted product frontends converge on one compiler and graph-authorization axis.

It does not claim that a provider inferred the user's intent correctly. Human review, clarification
policy and scenario quality remain necessary wherever the normalization report or operating policy
requires them.
