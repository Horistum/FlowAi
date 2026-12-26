# Grounding a draft in the capability catalog

## Choosing a local model

We ran six identical requests through the installed chat on three GGUF models, using the same operations profile. The reviewer checked the requested outcome, the relevant resource values and the required order. A second parameter naming the same resource did not invalidate an otherwise correct backup. These six selected inputs exercise common user-facing failures and do not estimate a general success rate.

| Request | Qwen2.5-1.5B | Qwen3.5-2B | Qwen3.5-4B |
| --- | --- | --- | --- |
| AKS pipeline with Terraform | Image build | Provision operation | Provision, build, test, deploy and verify operations |
| Backup followed by a health check | Omitted health check | Omitted destination and prerequisite | Met all named requirements |
| Rotate a named secret | Asked back for the supplied name | Correct rotation | Correct rotation |
| Ask for backup storage and use the answer | Produced checkout | Produced provisioning | Correct backup after the answer |
| Copy data and validate the copy against schema v4 | Produced checkout | Missing prerequisite | Wrong schema value |
| Return a live memory reading without access | Proposed a plan | Asked again about access | Asked for a monitoring tool |

The 4B model met three outcomes. The 2B model met one and the 1.5B model met none. The AKS requests produced portable drafts without a pipeline file. Median first-turn wall times were **62.0 s**, **28.8 s** and **25.4 s**, respectively, on the test CPU. Each call included startup and inference. Local tests shared the machine. The quickstart uses 4B for its better results on the two backup tasks. Select 2B for a smaller download and a shorter wait on this setup.

[Exact prompts, outputs, weight hashes and timings](../.flow-agent/reports/local-operations-qwen35.json) · [Run a chat and check its operations](GOAL_AUTHORING.md)

## Staged multi-step trials

Three fresh requests used the installed author and Qwen3.5-2B Q4_K_M with the `staged` provider at `ca8e7182`. Each request went to the model without an answer key. The reviewer assessed the compiled graph independently.

| Request | Expected behavior | Observed graph |
| --- | --- | --- |
| Jenkins recovery rehearsal | Back up to the named vault, obtain human approval, restore the backup produced in this run and verify readability | Generated 16 operations, omitted the manual trigger and did not pass the backup identity to the restore. |
| Czech Helm regression | Check out the release branch, render the chart, test its manifests and notify the maintainer on failure | Generated 21 operations repeating `CALL_API`, `RESTORE` and `NOTIFY`. The graph omitted checkout, render and test. |
| Italian service policy check | Check the named policy, then notify one channel on success | Generated five operations. The subject and channel were present, but the policy check was absent and a second recipient field was populated. |

The compiler accepted all three as portable drafts. Each failed the behavioral review. A Qwen3.5-4B run on the recovery request reached its 900-second provider timeout before it returned a candidate. The test machine shared CPU capacity between local jobs. The [scenario portfolio and review commands](GOAL_AUTHORING.md) cover checking the proposed work and requesting a revision.

## Earlier Qwen2.5 trials

The measurements below describe the operations profile at commit `10e8ff19`. Use that revision to reproduce its prompts.

The optional `operations` profile of `flow-author chat` lets a local GGUF model ask for a missing decision or propose a graph of unbound operations. It constrains which operations, fields and literal values the model can submit. On three fresh goals, both tested models asked for the missing inventory name, but neither produced a fully correct plan on any of the goals. Keep the result in review before selecting a target. [Getting started](GOAL_AUTHORING.md#first-conversation)

## What changed for authors

On the previous release, the authoring host received an empty parameter list even for `DATA_SYNC`, where the compiler requires both `source` and `destination`. The public catalog now supplies the parameter lists used by the compiler and marks fields that require an explicit module action. The executable contract snapshots for all 31 capabilities matched before and after the change. JSON and Markdown catalog output and the authoring host read the same definitions.

The profile constructs a decoding grammar from the installed catalog for each dispatch. String arguments must be copied from the original goal, submitted answers or caller context. JSON pointers preserve the types of structured context values. The model chooses the operation, argument roles and explicit prerequisite edges. A missing argument can become a question without sending a partial plan to the compiler. A copied word can still be the wrong value for a field. The existing full profile remains the default for requests involving conditions, middle-step values, failure handling, scheduling or explicit module bindings.

## Fresh acceptance goals

The implementation was fixed at `738eb8718d0ada59f4d376f1e8fd53f3df94a92f` before these three goals were run. The answer and expected operations were written before inference. The provider saw only the answer after asking a relevant question. It never received the expected graph. Each goal started in a new session. We used one model dispatch for complete inputs and allowed one further dispatch after the missing-name question. No repairs, target rendering or execution were requested. [Original inputs, answers and expected graphs](../examples/goal-authoring/grounding-acceptance.json)

| Request | Qwen2.5 1.5B | Qwen2.5 3B |
| --- | --- | --- |
| Renew only certificate `cedar-web` for `ticket-hub` | Selected the correct certificate and service, then added `target: service`. | Selected the certificate and service, added `provider: service` and proposed an extra notification. |
| Back up to `archive-5`, first asking which inventory | Asked for the name. After receiving `stock-north`, asked for it again. | Asked for the name. After the answer, proposed two backups and put `archive-5` in `target` on both. |
| Validate `shift-table` against `shift-v2`, then back it up to `night-vault` | Asked for the schema already supplied. | In an isolated replay, selected both operations, put the schema in `operation`, and left the backup independent of validation. The original provider process ended with signal 9 before replying. |
| Complete goals meeting all criteria | **0/3** | **0/3** |

For an exact pass, we compared the authored parameter maps, compiler-projected operations, expected literal values, step count and direct dependency edges against the expectation. We also ran the installed `flow-core proposal` with independently supplied requirements. The scopes differ. A certificate review can report `requirements-satisfied` for the specified name and service while an extra field or notification still fails the exact check. In the inventory case, success also required asking the right first question and using the answer. The original dialogue ran without these requirements or expected graphs. [Per-dispatch evidence and independent compiler decisions](../.flow-agent/reports/goal-authoring-capability-grounding.json)

### Earlier trials

The previous full-profile 1.5B adapter at `741729d693686bc8f11226cb8208b9e46ffe9745` refused all three development goals. Those goals were subsequently used to develop the grammar. They cover manifest validation, a backup with a missing destination and a dataset copy followed by validation. [Development goals](../examples/goal-authoring/grounding-goals.json)

An earlier version at `3b4901f9de3ad30f48973895d6db5d1e7f4ef8d7` was tested on a separate set. The 1.5B model succeeded on a policy check and on rotation after asking for the secret name. It omitted the health check after a backup (**2/3**). The 3B model requested supplied policy details, failed to finish rotation after receiving the name and chose `TEST` for the health check (**0/3**). On a separate development conversation that version also introduced two image pushes unrelated to a backup. The shipped version keeps format illustrations in the system instructions and uses placeholders outside the executable vocabulary. Only genuine questions and answers appear as dialogue turns. Replaying that same backup on the final 3B profile removed the image pushes but added an unrelated checkout. Changing the illustration did not solve unrequested work. [First evaluation goals](../examples/goal-authoring/grounding-evaluation.json)

## Reproduce the acceptance run

Build the CLI and install the optional Python backend as described in the first-run guide. The trials used llama-cpp-python 0.3.38, Qwen2.5-Instruct GGUF Q4_K_M, CPU inference with up to four threads, a 16,384-token context, 2,048 output tokens, temperature zero and seed 42. The evidence file includes the exact weight and input file hashes. CPU and runtime differences can affect decoding. [1.5B weights](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) · [3B weights](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/tree/7dabda4d13d513e3e842b20f0d435c732f172cbe)

Run from the checkout and use a fresh directory per model. The command below selects the measured 1.5B model. To repeat with 3B, pass its downloaded GGUF filename in place of `--download-example`. For a complete goal, the following example starts the installed chat, preserves the first response and extracts the independent requirements for separate review.

```sh
mkdir trial
.venv-author/bin/python examples/goal-authoring/local_gguf.py configure --download-example \
  --profile operations --out trial/provider.json
jq '.budget.maxCalls = 1 | .budget.maxRepairs = 0' trial/provider.json > trial/one-turn.json
cases=examples/goal-authoring/grounding-acceptance.json
goal=$(jq -r '.[] | select(.id == "certificate") | .goal' "$cases")
flow-author chat "$goal" --config trial/one-turn.json --out trial/certificate </dev/null
jq '.requirements.certificate' .flow-agent/reports/goal-authoring-capability-grounding.json > trial/criteria.json
```

A reviewable draft and a pending question both exit with status 3. If there is a proposal, review the actual file from that attempt:

```sh
flow-core proposal trial/certificate/attempt-000/proposal.json \
  --requirements trial/criteria.json --out trial/review
```

Repeat with `validate-backup` in a fresh session. For `inventory-name`, set `maxCalls` to 2 and leave repairs at zero. Inspect the pending question first, then reopen the session with `flow-author chat --run trial/inventory-name` and enter the predefined answer only if the question requests the omitted name. Compare the exact proposed steps and canonical graph with the case file, including extra parameters and steps. No model call is needed for compiler review.

The [saved-plan review and export](GOAL_AUTHORING.md#check-the-complete-operation-list) checks independently listed operations, literal argument roles and ordering before producing a target file. These measurements establish a failure mode for two local models. General-purpose authoring and held-out target rendering remain open.

### Saved-plan review on a new goal

A fresh Qwen3.5-4B operations session received “Synchronize data from incoming-ledger to retained-ledger. After synchronization, verify the health of retained-ledger.” Before inference, the reviewer specified `DATA_SYNC source=incoming-ledger destination=retained-ledger` followed by `VERIFY resource=retained-ledger`, with no additional operation. One provider call produced a compilable draft using `SYNC` followed by `VERIFY subject=retained-ledger target=retained-ledger`. The installed complete-list check returned 4. It exposed the unexpected operation and printed the proposed verification arguments. This single trial measures detection on that draft.


### Staged control preservation

A staged sentence marked as context cannot also introduce a new operation.
The layout must retain selected retry, branch and failure controls. For one ordinary operation with a retry and exhaustion handler, the provider
can select the attempt limit, delay and disposition. The host places the retry
inside the failure region. The explicit layout can place a retry on one operation
and a handler on another. Intent 3.1 rejects failure handlers inside a retry. Optional operation inputs may be omitted rather than guessed. These
checks preserve the model's selected structure, but do not validate its
interpretation of the original request. Independent request review is still
needed before export.

Fresh Qwen3.5-2B sessions at `cc94ce5a` completed none of four requests under independent review. The Czech Helm draft contained seven API calls and seven rollbacks. The recovery request exhausted the completion-token budget, the two-repository request asked for a Docker push setting, and the Italian policy request stopped on an ungrounded argument. A separate Qwen2.5-7B recovery run labeled two sentences both context and action. The provider declined to produce a plan. The staged decoding grammar now restricts `@context` to a decision by itself and permits repeated actions for distinct requested resources.

## Composing operations

The composed provider uses the same operation tree for source-aligned sequences and declarative sketches.
A call carries clause evidence or typed arguments. A region can repeat a group and protect its failure
boundary. A Boolean branch references a visible, guaranteed result. A finite source table supplies cells
to a procedure through typed column references. The compiler allocates IDs, checks visibility, validates
public system settings and materializes prerequisite edges in one traversal of the ordered outline.

The source decoder asks for ordered occurrences and their supporting clauses. Consecutive operations
with the same policy form one retry group. Each explicit policy must cover one contiguous group and
retain its bounds. A failure handler runs outside that retry. The same decoder can combine ordinary
steps, retry groups, failure handling and per-record work. The previous dedicated retry and record
procedure generators have been removed. The HTTP reader still interprets service declarations and the
quantity reader recognizes explicit retry totals. Both supply evidence to the shared decoder.
The decoder can request just the missing facts, such as the order of row operations or the clauses
attached to a known retry policy. These answers pass through the same block validation and lowering.
Retry and record boundaries stay fixed through argument repairs. Explicit temporal constraints
apply inside protected work and handlers. A handler cannot trade places with ordinary work.
The order check allows only precedence relations supported by the source and control paths.

A general sketch can express additional structures, including Boolean branches. Both paths use the
same control and input checks before independent source review. Approval wording does not implicitly
consume an earlier result. A confirmed single-command instruction with a direct identifier can supply
the catalog's canonical input even when the first proposal omitted it. Conflicting bindings require repair.
A null extraction can still be resolved against the same occurrence. The provider checks
required fields after local recovery and preserves compatible visible results. An unresolved
field still blocks that outline. When a review disputes a new argument, a correction must
use evidence from that clause or a visible result. A review identifying an extra argument
can justify its removal. A clause verdict alone cannot identify a particular field.
The provider checks the corrected plan again. Earlier verified inputs remain fixed.

Both anchored extraction and explicit omissions in an operation sketch use
[one typed inventory](../examples/goal-authoring/input_evidence.py). This
includes a missing required field when an optional argument is already bound.
One bounded review maps unused local identifiers and compatible visible outputs
to missing fields. A complete extraction skips that review. An augmenting path
check first rules out inventories that cannot cover all required fields. Only
explicit decisions can bind a field. The review cannot assign an occupied field,
borrow another clause's identifier or use a result local to another arm. This fallback
is limited to a separately identified instruction without context or submitted
answers. It requires at most eight candidate values. When the evidence does not
resolve every required field, the outline remains incomplete.

A dispute can indicate that the right input was omitted. When a single disputed
occurrence retains its original assignments and adds a field, the provider
requests an independent inventory of the entire call without showing either
proposal. Every canonical input, producer and output must agree. Adding an
argument cannot resolve an exclusion, altered display text or extra argument.
The whole plan still needs a fresh review. Correcting a result description
preserves the other inputs and prerequisite edges of each affected consumer.

For a selected operation, a proposed clarification requires a matching finding of missing
essential information. A limitation requires a finding of unsupported work. Conflicts return
to the existing bounded drafting loop. A failed model call or invalid inference receipt
invalidates the dispatch.

The [catalog inference loop](../examples/goal-authoring/catalog_inference.py)
charges each internal completion to the same output budget. A structured
response that stops at its phase cap can be restarted once per dispatch,
provided more output tokens remain than the original cap. This repeats the
same decision with a fresh grammar and at most twice its earlier allowance.
No partial text enters the retry. A short context cutoff or another length
stop ends that decision. The optional interpretation leaves the minimum
decoding allowance for the next draft, review and any pending scope selection.
The three workflow drafts share that same dispatch budget. If an earlier
draft hit its own cap, the last attempt can use up to twice its usual allowance.
Only surplus beyond the normal source review allowance can fund the increase.
A later context cutoff cancels the increase. An interpretation cutoff or a
semantic failure alone cannot activate it. Every completed draft still needs
all applicable operand, control and source checks.
A test observer can record phase names, allowances and counts in memory. It
does not change the provider response or expose prompts and completions.

Before narrowing the catalog, an incomplete inventory of short, independent commands can be checked
one clause at a time. Every clause must identify a distinct installed operation and all original
selections must survive. Order is determined before generation. When the initial ordering answer is
inconclusive, independently recognized commands retain their source positions, including standalone
approvals. A relative prerequisite or a compound clause leaves the ordinary outline path in charge.
A manual start requires evidence about launching the workflow, including when no approval gate was requested.
For compound instructions with a shared named object and multiple descriptions of returned values,
the provider can request field and producer pairs from the visible output inventory. Only compatible
earlier results are eligible. Separate approval steps remain ordering prerequisites. If the source
does not establish the shared form, ordinary argument binding and whole-request review still apply.
A repaired sketch that leaves result descriptions as literal inputs to several consumers of one
named object must resolve those descriptions before acceptance. The provider also counts complete
identifier mentions before reusing a name in an extra optional role. A later operation may own the
name even if the draft omitted a dependency. Identifier fragments in URLs and longer dotted names
cannot justify another use. An explicit field in the source or a matching field and value in an
answer or context can support a second assignment. Unrelated answers leave this check in force.

## Record membership and ownership

A unique complete context table is authoritative. Otherwise the provider extracts and reviews the
table from the original text. The table and the selected route order are fixed before accepting a
proposal or repair. The validator joins by structural attempt position and checks consecutive groups
in flat procedures. Each group must cover every selected route once, in order, within the intended
control scope. It compares all columns together, retaining multiplicity. Whole records may move together.
A projected field may repeat across otherwise distinct records. Typed portable expressions are checked
against the same row, including failure recipients and message content.

The compact record form supports one batch of two to sixteen distinct tuples, one invocation per selected
route per row and at most one occurrence of each portable operation per arm. Explicit retry policies
support up to eight policies per outline. Unsupported shapes go through the checked sketch path or require
clarification. An ambiguous context table cannot establish membership. Enumerated opaque identifiers
provide an extra omission check for a single column. Free prose can still be misunderstood by both the
extractor and the reviewer. Structural agreement alone cannot establish natural-language accuracy.

When repeated calls may represent copies of the same retry, the source must
first confirm a single declaration. Explicit order constraints eliminate
infeasible placements before the provider checks for a unique result. A retry
bound attached to a direct command cannot migrate to a different source
occurrence. Quoted data cannot declare a retry policy. Each candidate retry
region needs a matching active policy when explicit policies are present.
An established record layout can repeat its verified policy for each row.

## Development tests and live evaluation

Run the deterministic checks from the repository root.

```sh
PYTHONPATH=tools/tests python3 -m unittest test_operation_properties test_record_integrity test_heldout_separation
```

The development suite generates 100 batches and ten mutations per batch, including exchanges of failure
handlers, changes to retry bounds and reversed operation order. It also exercises all six permutations
of three dynamically named operations in four languages. For each permutation, the suite changes each
object and moves each operation in turn, adding 144 negative checks. These tests inject model decisions and evaluate
the resulting plans. They measure compilation and validation. The live workflow measures model decisions.

The public instruction-order suite preserves four earlier failures as permanent regressions.
The separate evaluator checks fresh inputs for collisions with public portfolios. Providers
receive the request and public contracts. Independent criteria remain in the evaluator.

## Paired provider measurement

On a labeled PR the [live workflow](../.github/workflows/live-goal-authoring.yml) checks out
the event base and head. A manual dispatch uses the default branch as its reference.
[The comparison](../tools/compare_authoring_providers.py) runs each provider in turn on
the same runner with the candidate host, compiler, model, profile, limits and evaluator.
Only the path to the provider changes in the configuration. The first dispatch must match
byte for byte after canonicalization and removal of the per-call ID. Subsequent repair
feedback depends on the proposal. This isolates provider changes. It does not compare
different compilers or measure the behavior of deployed systems.

The fresh job scores every trial. The run ID selects the batch after checkout. The aggregate
records its digest, both commit and provider tree IDs, model and settings digests, dispatch and
repair counts, paired gains, losses and the full transition counts. Each trial has one outcome.

The aggregate separates three questions.

- `passed / planned` measures success across all selected requests, including refusals.
- `passed / assessedPlans` measures correctness among plans reaching independent assessment.
  No rate is defined when the denominator is zero.
- `variantRobustness` counts scenarios with multiple formulations. A complete group can
  pass every formulation, pass some or pass none. A partial or unselected group counts as
  incomplete. Single-formulation scenarios provide no evidence of robustness to paraphrase.

The evaluator compares every attempted repair with the last proposal and
the host's public compiler feedback. All other request data must remain stable.
It validates reported usage against the retained responses and host ledger.
For both passes and misses, it re-evaluates the saved independent receipt,
operation counts, parameter checks and any deterministic plan simulation.
A terminal success cannot coexist with an outstanding question.

Each side's `diagnosticsByOutcome` groups measurements by the outcomes below.
The totals include host dispatches, repairs, reserved tokens, reported input and
output tokens, dispatches at the output cap, and host-measured provider process
time in milliseconds. One dispatch can contain multiple model turns. Reservation
is an upper bound. Process time includes model startup and depends on the runner.
`terminalStages` locates the last decision in the provider, host, compiler,
independent assessment or simulation. `limitSignals` distinguishes a phase cap,
insufficient remaining output, provider exhaustion, and host call, reservation
or repair limits. `providerSignals` maps known refusal messages to fixed groups.
Unknown wording stays unclassified. Message groups describe reported symptoms
and cannot prove a root cause. No raw text or case ID appears in these fields.

| Outcome | Meaning |
| --- | --- |
| `correct` | All requested plan checks passed, including a simulation if specified |
| `incorrectPlan` | The plan failed independent checks or an explicit plan violation was reported |
| `ambiguity` | The host requested clarification or the evaluator recognized ambiguous evidence |
| `budgetExhausted` | A repair, token or call limit was reached |
| `refusal` | Another refusal or unsupported request |

These categories describe observed outcomes. The provider can return free-form reasons.
A pending decision stays an ambiguity even when a provisional graph is available.
The evaluator checks the host status before assessing a plan. The separate negative
scenarios still require their exact compiler block and a matching question.
Only recognized ambiguity and budget messages refine a refusal. Unknown statuses, incomplete
sessions, changed inputs and infrastructure errors invalidate the comparison. A refused
reservation before the first dispatch provides no comparable input. An actual overrun
violates the measurement contract. Both invalidate the comparison. The log identifies
unavailable measurements with a fixed reason code. A provider process timeout is an
incomplete comparison and cannot be scored as an ordinary refusal. A gain cannot
offset a regression.

### Evidence and promotion

In paired local-model runs, `turnDiagnosticsByOutcome` separates host dispatches
from model turns by phase. It includes cap stops, early stops, structured
restarts, enlarged final drafts and fixed input and retry decision counts.
The second frame version distinguishes uncertainty about the number of
declarations, a conflicting count, and several feasible retry placements.
The older combined `retryAmbiguous` signal cannot establish which occurred.
Version 3 also records disputed conditional outcomes, missing citations,
qualified recovery and whether an independent activation review succeeded,
lacked a binding or remained uncertain. Each version has a fixed counter
layout. Older versions carry no evidence about the new decisions.
A bounded 4 KiB frame is tied to one dispatch and its response digest. Both
token totals must match the host ledger. Missing instrumentation counts as
`unobservedDispatches`, including for older providers. Never treat missing
counters as zero model activity or use these observations to determine a score.

Each worker writes a receipt. A completed evaluation may return 0 (pass) or
4 (measured miss). The [checks](../tools/authoring_checks.py) require a report
consistent with that exit code, the selected trials and their intended checks.
A native probe must distinguish observed incorrect behavior from missing runtime
evidence. Operational failures and invalid results cannot supply a score.

- **Measurement coverage** requires every planned cohort, matching run and
  commit identities, distinct portfolios and common paired conditions.
  An unavailable archive leaves a visible gap outside the score denominator.
- **Measurement quality** requires every measured candidate trial to pass,
  including trials also missed by the reference provider. Both public and
  independent measurements must be present. Both checks must pass for promotion.

Independent jobs publish only `comparison.json` and a bounded receipt for
30 days. No requests, checks, provider responses or sessions are uploaded.
Batch reproducibility is a procedural separation from development. Anyone
with the generator and run ID could regenerate a batch. Keep those inputs
out of provider development and public discussion.

### Registering and replaying evidence

The [registry](../.flow-agent/evidence/authoring-replays.json) supplies required
pins even on manual runs. The PR body may add pins before triggering a run.
A matching registry entry is counted once. Duplicate lines and conflicts fail
selection. The combined limit is 16 references including at most six archives.
Use decimal IDs and 64 lowercase hexadecimal digits, one pin per line.

- `Replay-Batch: <run ID> sha256:<portfolio digest>` checks the entire regenerated
  batch. The runtime family, generator digest and resulting bytes must match.
- `Replay-Archive: <artifact ID> sha256:<artifact digest>` selects every recorded
  failure in the original `live-heldout-1` archive. The workflow checks origin,
  size and digest. The [reader](../tools/compare_archived_authoring.py) verifies
  the report and initial public inputs. It never runs archived code or
  configuration. Excluded historical successes cannot be assessed for regressions.

To register a reviewed fresh measurement in an isolated evaluation checkout,
use the run ID and portfolio digest from the job summary. Commit only the
registry change after verifying it.

```sh
python3.12 tools/authoring_replays.py register --run-id "$RUN_ID" --sha256 "$PORTFOLIO_SHA256"
```

Registration verifies byte equality before replacing the registry. Retain the
pinned generator until all registered batches can be reproduced under a new
version. Each comparison starts new authoring sessions for both revisions.
The evaluator's `--sessions` option only reassesses old proposals. An expired
archive, HTTP 404 or mismatched digest leaves that cohort unverified. Only the
original bytes can restore a non-reproducible archive. A new random sample
cannot clear an earlier failure.

### Recovering a missing original

The normal source is the GitHub Actions artifact. Only its absence or
verified expiry can activate recovery. An origin, download, size or digest
failure blocks the worker. The registry remains authoritative for all six
required archives. The [origin manifest](../.flow-agent/evidence/archive-origins.json)
adds the originating run and exact size. A PR description cannot supply new
recovery identities.

Custodians can prepare a complete export in an isolated evaluation checkout
with Python 3.12 and `cryptography==50.0.0`. Use a new random 256-bit key
from an approved secret store as 64 hex digits in `FLOW_AUTHORING_REPLAY_KEY`.
Use the following command only in the custody environment.

```sh
python3 -I tools/authoring_vault.py seal "$CUSTODY_EXPORT"
```

This checks the outer manifest and the complete original byte streams without
opening any inner ZIP. It writes one Base64-encoded AES-256-GCM envelope per
artifact under `.flow-agent/evidence/sealed/`. Each has a fresh 12-byte nonce.
Authentication binds the format, purpose, repository, archive ID, run, byte
count and SHA-256. A partial set cannot be installed. Keep all original ZIPs,
plaintext, and key material outside the repository. Distributing even sealed
material and configuring a repository secret require the custodian's consent.

The archive worker copies the metadata reader, its exact dependencies and
the two manifests to a fresh directory. It verifies all four code digests
before executing the reader with site packages and Python environment
overrides disabled. Check the original run ID and byte count even for an
expired artifact. The restore step checks its own digest before receiving
the secret. Changes to these files need reviewed pin updates in the live
workflow.

The workflow supplies the key only to the isolated restore step on the same
repository. Anyone able to change a trusted workflow can potentially use
repository secrets. Restrict write access accordingly. The compiler and model
receive no key. The temporary input exists on the same runner during
installation and evaluation. Only enable the label on trusted branches.
The evaluator checks the archive digest and recorded provider inputs
independently and the workflow removes the temporary ZIP. The same
aggregate evidence rules and both acceptance checks apply after recovery.
If the envelope or key is absent the original missing status remains visible.
An invalid envelope fails the worker.

### Retrying work and repairing a draft

A retry bound controls execution count. Each independent instruction still
requires its own occurrence. In a mixed sequence the provider distinguishes
an exhaustion handler from a handler covering any failure. A prior or later
single action stays outside an exhaustion-only handler. Ambiguous declarations
require independent source evidence. A narrower grammar retains a confirmed
portable layout during operand repairs. A provisional layout keeps an unresolved
outcome open until the control review checks it. When a single bounded
procedure has an ambiguous disposition, the provider can independently
classify the handler trigger and the other source clauses. A fresh decision
may resolve a trigger mistaken for a second condition. A genuine condition
on continuation prevents an unconditional draft, even if a later review
would omit it. Recovering a failure requires explicit permission outside
parameter values. Final validation still checks all source bindings,
control regions, and compiler semantics.
