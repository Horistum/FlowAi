# AI-A3-S4.14 · Independent operation evidence

The [candidate](../work-packages/independent-operation-evidence.yaml) starts
from main `6128671b` after PRs 301 and 303. It follows the
[adapter and source audit](adapter-authoring-boundary.md). A source declaration
can already name a pair of fields. Before this change the external operator
scope checked the pair, while a separate reviewer could only check direct
reads in a structured occurrence inventory.

## Decisions and counterexamples

| Priority | Decision | Falsifying control |
| --- | --- | --- |
| P0 | A confirmed [v11 review](../../docs/REQUEST_FIDELITY_REVIEW.md#independent-review-of-joined-fields) names the producer and field in each arm. Walk the authorized plan and index the compiler's merges by binding. Check each local assignment, its parent, both edge kinds and the exact receiving input. | Change a field while preserving its type, redirect a read between identical calls or retain only ordering. |
| P1 | The frontend projects admitted calls into one operation record. Keep the version, original rule, provenance, source position and typed literals together. The original occurrence carries the references and regions. | Repeat an identical quote containing a surrogate pair, change an integer into text or truncate the source. |
| P2 | Retain a per-source directive snapshot. Normalize and review the same spelling with the same evidence. The proposal review takes both the submitted description and the captured request. | Omit a denied backup from the description or replace the source on a copied request. Quoted and assigned data remain opaque. |
| P3 | [Declared operations](../../docs/AI_NORMALIZATION_CONTRACT.md#declared-operations-in-the-optional-normalizer) precede ranking in the optional normalizer. Preserve order separately from input references. Bind scoped calls only to a unique installed signature. | Give a resource a template name, reverse the module action order, add an ambiguous action or append an unknown clause. |
| P4 | Seed six generated water-sampling catalogs. Vary text, Boolean and numeric results, repeated operations, field names, targets and provider order. Remove the selected provider. | Identical canonical meaning survives substitution. A diagnostic provider cannot grant native output. Changing one requested data edge must fail independently. |

The reusable ordering function also constructs the existing deployment and
build/test fragments. No scenario, adapter, public Intent type or execution
facility was added. Reading the request again with a second grammar in the
contradiction checker would duplicate the authority over polarity. Reusing the
operator's generation layout as the independent oracle would let the same
field selection error pass both checks.

## Follow-up review

The [production path audit](operation-generality.md) records the further
counterexamples, fixes and compatibility boundaries found after `5eb7c496`.
The original verification below describes the earlier revision.

## Verification

The public [proposal](../../conformance/operation-regions/joined.proposal.json)
compiled and its [review](../../conformance/operation-regions/joined.requirements.json)
satisfied all three requirements with the installed CLI. In a separate
unfamiliar module, a same-type field substitution and a different producer
both compiled and failed at request fidelity. Removing the provider preserved
the graph and stopped materialization. The generated test exercised 30
compilations and 90 review verdicts across three provider configurations.
Six request and description controls exercised the backup veto and input
boundary. All of these are deterministic checks.

Two counterexamples survived the first implementation. A reviewer and a
candidate could agree on an undeclared output or mix JSON and numbers.
Review now checks the compiled signatures even for reads hidden behind
local assignments. A third regression covers a valid pair delivered to an
incompatible receiver. An unsupported tail could also obscure a recognized
operation and trigger a template. The tests now vary seven openings and
three continuations and check four explicit placements. All 14 focused
JVM test methods passed in a direct JDK run. The architecture catalog tracks
the new callers. The installed-provider test uses bundled policy resources
so it also runs without development files.

The first PR run exposed a distinction between an opening declaration and
an embedded phrase in otherwise unstructured prose. Both veto a lossy pack.
Only the former can establish a partial source declaration on its own.
The three CLI regressions, architecture recovery inventory, compiler routing
and its bypass mutation passed on the corrected sources in a direct JDK run.
The mutation still requires one live call site and a failed convergence check.

The five focused Python groups passed 167 tests. The broader local run
before the three new host tests had 1,188 passes, 3 skips and 12 failures in
the deployed observer suite. This environment rejects creation of an
`AF_UNIX` socket with `EPERM` before binding. Those tests are unchanged.
All three new host tests passed separately. GitHub Actions on `a6e44cc9`
ran all 1,206 Python tests with 3 skips and zero failures. The archive preparation step
pins the updated host reader digest. The mutation that changes a pinned
file still fails preflight. There is no change to dispatch, budgets or cohorts.

Reproduce from the checkout with JDK 25 and Python 3.12.

```sh
python3 -B tools/flow_dev.py check architecture adapters semantics authoring evaluation
python3 -B -m unittest discover -s tools/tests -p 'test_*.py'
python3 -B tools/flow_agent_validate.py
./gradlew --no-daemon test installDist :flow-cli:installDist
./build/install/flow-core/bin/flow-core conformance
python3 -B tools/verify_product_isolation.py --offline
```

Consult the PR checks for the final head and merge candidate. The historical
measurement recorded on S4.13 cannot establish performance or model quality
for this change. AI-A3, the independent render gate and recovery remain open.

## Compatibility and limits

Earlier requirements stay readable. Use v9 or v10 for direct-only criteria.
Kotlin consumers that iterate `OperationOccurrence.valueFrom` must distinguish
`OccurrenceOutput` and `JoinedOutput`. Protected template helpers now receive
the request, and source mention records include source offsets and a role.
Out-of-tree subclasses and code constructing these records may need updates.
Persisted Intent and proposal envelopes are unchanged.

The optional normalizer still ranks templates for unstructured legacy requests.
The grammar and the negative directive scope are finite. A denial concerning
another resource can require clarification. A fresh input rebuilds its source
evidence. The new review is limited to explicit Boolean pairs with direct
producers, with no inference across retries, handlers or arbitrary expressions.
A review verdict is independent of native transport or executable readiness.
