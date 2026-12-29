# Attempt-aware run and recovery evidence (AI-A3-S2.4)

Outcome contracts **version 2** connect authenticated invocation history to the
accepted canonical graph, per-attempt resource results and post-recovery state.
The `outcomes` command assesses captured work. It does not dispatch operations,
schedule retries, choose recovery actions or authorize continuation.

## Version selection

Use `formatVersion: 2` consistently for requirements, bundles, trust and observation
payloads. Existing version 1 schemas, signing bytes and operation-local historical
assessment remain supported. Version 1 does not accept version 2 extension fields,
even when empty or null. Intent 3.1, request requirements 4, the authoring prompt,
AST and execution plan versions do not change in this slice.

The published version 2 schemas are:

- [Outcome requirements](../schemas/operation-outcome-requirements-v2.schema.json)
- [Observation bundle](../schemas/operation-observation-bundle-v2.schema.json)
- [Caller-owned trust](../schemas/operation-observation-trust-v2.schema.json)
- [Resource observation](../schemas/operation-observation-v2.schema.json)
- [Run observation](../schemas/operation-run-observation-v2.schema.json)
- [Outcome review](../schemas/operation-outcome-review-v2.schema.json)

The existing CLI is unchanged:

```sh
flow-core outcomes proposal.json --source-kind proposal \
  --requirements outcomes-v2.json --observations observations-v2.json \
  --trust trust-v2.json --out review
```

Missing evidence exits 3 (`UNRESOLVED`), a demonstrated requirement violation exits
4 (`VIOLATED`), satisfied declared expectations exit 0, and invalid inputs exit 2.
A demonstrated violation takes precedence over unresolved evidence. The report
retains both. A satisfied expectation can explicitly describe a failed operation or
a propagated failure: inspect `observedStatus`, the execution status and recovery
path rather than treating exit 0 as workflow success.

## Independent requirements

Version 2 retains exact scoped resource identities, semantic operation selectors,
resource operand mapping, ownership/creation obligations and scalar postconditions.
Every operation additionally declares an `evidence` policy:

| Field | Values and meaning |
| --- | --- |
| `status` | `SUCCEEDED`, `FAILED`, or `COMPLETED` (either known terminal result) for the last invocation |
| `presence` | `REQUIRED` by default; `WHEN_REACHED` admits absence only after a closed, valid history proves the operation was not reached |
| `postconditions` | May be empty when only the recorded result is required; nonempty facts require an authenticated final state capture |

A retry retains **every** invocation and its failed or successful result. The last
invocation is selected only after checking the whole bounded history; no arbitrary
newest-record selection occurs. Every task in the graph must be covered by at least
one resource declaration. This does not independently establish complete operand
coverage of a task that changes several resources. Approval events are recorded but
do not authenticate a human approval or grant execution permission.

`execution` declares one workflow, its expected terminal `status` (`SUCCEEDED`, `FAILED`, or `COMPLETED` for either known result), and optional
`recoveries`. Each recovery uses independently authored ordered `protected` and
`handler` semantic selectors, `disposition`, `expected` path and
`verificationOperations` (outcome requirement IDs). The existing failure-region
fidelity authority checks exact canonical region membership and disposition.

| Expected path | Required evidence |
| --- | --- |
| `NOT_NEEDED` | Protected work succeeded and the handler was not invoked |
| `PROPAGATED` | Protected work failed, the handler completed, and the original correlated error remained the run failure |
| `RECOVERED` | Protected work failed, the handler completed, and required read-only handler verification has matching independently declared postconditions |
| `RECOVER_IF_NEEDED` | Either normal success without a handler, or the same verified recovery obligation as `RECOVERED` |
| `PROPAGATE_IF_NEEDED` | Either normal success without a handler, or handling followed by propagation of the original error |

`RECOVERED` and `RECOVER_IF_NEEDED` require at least one verification operation with
expected success and nonempty postconditions. For one contract covering both healthy
and recovered runs, use `COMPLETED` for protected operation status and `WHEN_REACHED`
for handler operations; recovery verification is mandatory whenever the handler runs.
An unreached handler is reported as not needed, never as successful recovery. Verification must occur after changing handler
work. Merely entering the handler, returning zero or reporting that a restore command
finished does not establish recovery. A handler failure is reported as `FAILED`, with
both the original triggering error and the handler error retained.

All nonempty operation postconditions in version 2 require a STATE observation **at
or after run completion**. Earlier state, including an earlier successful attempt,
cannot prove the state after recovery or later mutations. This conservative boundary
avoids implicit compensation inference; it requires a fresh final capture even when
a producer believes later work was unrelated. Multiple final captures still do not
form an atomic external snapshot and do not exclude changes after capture.

## Observer protocol

The bundle contains resource `observations` and an optional signed `execution`
envelope. An absent execution record is unresolved. Envelopes retain the existing
`keyId`, `payload`, `signature`, `source` base64 contract. Captures contain response or
log bytes; the signed payload binds their SHA-256 and exact size. No raw captures or
secret values are copied into the review.

Resource payloads add `invocationId`; the claim slot is now kind, node, resource,
binding/path and invocation. A RESULT must match the signed run invocation's node,
terminal status and completion time. Every attempt needs its own RESULT, including
failed attempts. Changing invocations require matching ownership no later than their
start. Creation is still an explicit claim, may accompany a failed command, and must
belong to the selected actual creator invocation. A failed command never implies that
nothing changed. An unknown result remains unresolved and cannot trigger inferred
recovery or safe cleanup.

A run payload records:

- Exact requirements digest, graph digest, run ID, challenge and workflow.
- Caller-established start time, completion time, explicit `complete`, status and
  optional terminal `errorId`.
- Ordered `invocations`: unique ID, canonical node ID, retry `attempt` (including the
  initial attempt), start/end times, status, failed invocation `errorId`, and handler
  `causedBy` pointing to the actual final triggering invocation. A successful
  choice also records `branchIndex`. A terminal failure may record
  `cancelledNodeIds` under the [fork rules](#parallel-calls).

Error IDs are opaque observer correlations. They do not prove native exception object
identity, stack preservation or exact error-text equivalence. Failed invocation IDs
and error IDs must be unique. Retry-body operations share the iteration number and
the entire body restarts after failure. The original triggering invocation stays the
cause for every handler invocation, including attempts within a handler retry.

Each sequential path must respect invocation order. Sibling arms may overlap.
All events must be within the run interval and at or before evaluation.
Fixed minimum retry delays are checked. No extra events may follow a terminal failure
or successful completion. Incomplete, truncated, conflicting or unknown histories
remain unresolved. A complete assertion comes from the trusted observer; signing
does not establish completeness or truth independently of that observer.

For resource observations sign:

1. UTF-8 `Horistum operation observation`, NUL, `v2`, NUL.
2. Four-byte unsigned big-endian length of the ASCII key ID.
3. Key ID bytes, then exact original strict-UTF-8 payload bytes.

For run observations replace the domain text with `Horistum operation run observation`.
The JVM helpers are `OperationObservationAuthentication.signingBytes(key, bytes, 2)`
and `runSigningBytes(key, bytes)`. Separate domains prevent signature substitution.
The caller supplies Ed25519 public keys independently. Run signing requires a grant
with the exact workflow in `workflows` and scope/type coverage for every declared
resource. Ordinary resource grants do not implicitly authorize run attestations.

The pending review publishes digest-bound `execution.invocationTargets` for correlating
actual canonical task and approval IDs. This list is correlation metadata, not a second
execution graph, executable plan or authorization. Resource results also retain the
selected canonical IDs. Producers must bind their captured events to this reviewed
compilation, never infer node IDs from command names.

## Resource continuity

### Addresses and value sources

A declaration may bind the whole address or a key with a separate scope.
For a map, keep the declared type literal. A dynamic key and scope may each
use a different public text field. Each field needs an authenticated
`BINDING` observation. Include `component` equal to `KEY` or `SCOPE`, its
exact `binding` and `path`, and the complete address in `resource`. The
indicated coordinate is the observed scalar. It must agree across all
claims for that slot. Each distinct address using the slot needs evidence.
A whole-map binding has no component. The two forms are not interchangeable.

A producer claim identifies its successful invocation at completion. Version
2 can also use a public scalar workflow input through a local alias or directly. Omit `nodeId`, use the consuming
`invocationId`, an empty path and a sampled time at or before the call starts.
The compiler lists eligible slots in `invocationTargets[].componentInputs`.
An input cannot shadow a local producer. Version 3 additionally requires
[allocation provenance](RUNTIME_RESOURCE_IDENTITIES.md#module-declared-allocations-and-generations).

A [preserving output](MODULE_OPERATIONS.md#returning-the-same-identity)
requires its own whole-address binding after every successful invocation.
Each consumer reports its immediate producer in `resourceLineage`. The
creator and instance still identify the original generation. A fresh
allocation, another output path and an equal address from another producer
cannot stand in for that proof.

### Local values and decisions

A pure `SET` is part of the graph. It produces no invocation or signed result.
Replay follows resolved value edges through scalar aliases, exact address
maps, task handles and explicit merges. Each merge selects the one input
published on the verified path. Two equal keys do not make the other arm's
producer interchangeable. A failed attempt, a sibling arm and a failed
protected region cannot supply values to the next attempt, the join or the
handler. The pending list includes all eligible public component inputs.
Only the input actually read supplies evidence for the consuming call.

For an `if` or `match` target the compiler publishes `branchCount`. Record a
decision invocation even for an empty arm. A successful decision must carry
a zero-based `branchIndex`. The two `if` indices mean then and otherwise.
Match cases follow declaration order with the default last. No task,
approval or failed decision may carry this field. Replay rejects an
out-of-range selection, an impossible Boolean literal, a contradiction
with a known local Boolean in an `if`, and calls from an unselected arm.
Match fields belong to the matched value. Dynamic predicate results remain
assertions of the authorized observer. Replay does not execute expressions.

### Parallel calls

For a supported fork the pending review includes a `parallelPath` object on
each enclosed invocation target. Each key is a canonical fork ID and the
value is its zero-based branch index. The reviewer reconstructs membership
from the authorized graph. Include every reached invocation in local
order with its actual attempt. A nested fork inherits the enclosing path. The join waits for the latest branch completion. An output produced
inside one arm stays local to that arm.

Two calls on different branches of a common fork are unordered, even if a
particular schedule happened to serialize them. The reviewer resolves
aliases and checks all such pairs before committing any transition.
Multiple reads may share an address. Any other effect needs exclusive access.
A collision yields `OUTCOME_RESOURCE_PARALLEL_CONFLICT`.

A target's `failFastForks` lists the enclosing forks that stop sibling
work on failure. A terminal failed invocation can attest a nonempty
`cancelledNodeIds` array of up to 256 distinct targets. List every
never-started call or decision on the interrupted path. If a decision never
started, omit its children. The cause must be terminal after retries and
handling and must belong to a different arm of a common fail-fast fork.
A handled failure or successful retry cannot justify missing work.
Already running siblings must finish. No sibling may start new work after
the failure becomes terminal. A waiting fork still needs every branch.
An interrupted suffix cannot resume at the next call.

Operations absent from the trace still need valid declared roles and an
explicit `WHEN_REACHED` policy. A failed write still needs independent
restoration evidence. An absent event alone, cancellation of a started
call, multiple terminal failures without unique propagation, or an
incomplete run leaves the review unresolved.

### Compensation

Declare optional `execution.compensations` in outcome requirements v2 or v3.
References are operation requirement IDs on one logical resource. For example,
the following item links a change and its inverse in a recovery region.

```json
{
  "id": "restore",
  "kind": "RESTORE",
  "baseline": "readBefore",
  "change": "edit",
  "undo": "undoEdit",
  "verification": "readAfter",
  "facts": ["version", "locked"],
  "recovery": "handler"
}
```

1. The baseline is a successful read without final postconditions. Capture a
   signed `STATE` with `presence: PRESENT` after that read completes and no
   later than the start of the change.
2. Both the change and its inverse must update or upsert the same instance.
   The inverse must succeed. A failed change or a handler undo needs the exact
   `recovery` ID. The change belongs to its protected work. The undo and final
   read must occur in the corresponding handler. A successful unconditional
   cleanup can omit the region.
3. The final read must succeed. After run closure, capture a second signed
   `STATE` with `presence: PRESENT`. Compare each requested scalar with the
   baseline, preserving its type. Missing facts leave the proof unresolved.
   A mismatch violates the obligation. Ordinary final postconditions still apply.

To remove a newly created resource, use
`{"id":"release","kind":"REMOVE_CREATED","change":"issue","undo":"remove"}`.
The actual creator must have succeeded with creation evidence. The inverse
must delete that instance and provide a signed `STATE` with
`presence: ABSENT` at or after run closure. A success flag alone cannot
establish absence. Omit baseline, verification and facts for this form.

Each referenced step must have one observed invocation. The steps must be
causally ordered. The same mutation cannot serve two obligations. Any other
change to that address from the baseline or creation through closure invalidates
the proof, even if the final values match. At most 32 obligations and 32 named
facts per restoration are supported. Each result in `execution.compensations`
lists the invocation and observation IDs checked. A successful restoration
keeps the original failed event in the trace and establishes only the selected
facts. This check neither runs a rollback nor proves transactional isolation.

## Admission limits

The reviewer checks one workflow with tasks, approvals, supported local
values and decisions, parallel arms, a single level of try and bounded
read-only retries. A fork may contain another fork, retry or try.
An explicit recovery obligation still describes a sequential body and
handler, optionally with local values and read retries. A try inside a
decision or fork requires a verified visit to that region. An unselected
region provides no proof of recovery.

Loops, nested tries, nested retries, forks or tries inside retries, match
error arms, arbitrary local transformations, workflow failure handlers and
multiple workflows remain unresolved in signed replay. Structural depth
is limited to eight. The compiler can analyze more cases than a trace can prove.

Version 2 admits literal exact resource addresses and canonical task-output handles
with [producer-invocation lineage](RESOURCE_INVOCATION_LINEAGE.md). Each reached
consumer is bound to the actual available successful producer and its exact output path;
node-only version 1 evidence cannot be reused across attempts. Identities must still
be independently declared before capture. Whole-address workflow inputs remain unresolved in version 2. The public limit remains 64
resources, 64 outcome operations, 256 resource claims and 64 KiB per signed payload
and source. A run contains at most 256 invocations; at most 32 recovery obligations
are admitted. Graph, selector, structure and fidelity work have bounded budgets.

`executionAuthorized` remains false and `workflowExecutionCorrectness` remains
`unassessed`. The separate `execution` result covers the admitted observer trace and
declared recovery postconditions, not global workflow correctness, external atomicity,
complete ownership, trustworthy human approval, universal rollback or cloud support.
Key distribution, challenge uniqueness, observer correctness, revocation, crash-safe
capture and durable run storage belong to the external host.

## Verification and next boundary

```sh
./gradlew :flow-cli:installDist
python3 tools/verify_run_evidence.py --cli flow-cli/build/install/flow-core/bin/flow-core
```

The [independent portfolio](../conformance/run-evidence/corpus.json) uses the same
production evaluator for actual isolated local operations:

1. Failed HTTP readiness probes, starting a loopback service, and fresh readiness checks.
2. Failed SQLite state checks, copying an independent baseline into a database, and
   fresh queries checking the recovered data.
3. Failed HMAC authentication, replacing a local test credential, and fresh authentication.

Only the test harness performs these operations. It captures actual results, uses an
ephemeral observer key and mutates evidence to test omitted attempts, incomplete runs,
wrong failure causes, pre-completion state, invalid signatures and false postconditions.
These tests establish local runtime-to-observer-to-review integration; they do not
certify an Azure/Jenkins provider, production recovery, a live model or an external
observer deployment. The fixture approval explicitly claims no human approval.

[S2.5 durable external observation](DURABLE_RUN_OBSERVER.md) now provides transactional
capture, process-restart reconciliation and signed checkpoint export through this same
evaluator. [S2.6 resource lineage](RESOURCE_INVOCATION_LINEAGE.md) adds exact producer
and creator invocation correlation. Production deployment and independent external monitoring remain separate concerns. AI-A3,
AR-06/AR-07, F-16/F-20 and live/render gates
remain open; EF-09 remains paused.

For addresses allocated only during creation, see [runtime resource identities](RUNTIME_RESOURCE_IDENTITIES.md).
Outcome version 3 and observer event version 2 are explicit opt-ins; the historical contracts above retain their semantics.
