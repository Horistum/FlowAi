# AI-A3-S4.13 · Adapter and source authoring review

The [correction](../work-packages/adapter-authoring-boundary.yaml) follows
the [source language review](source-language-boundaries.md). The comparison
point for this audit is f36513db on PR 301. The earlier assessment called a
checkout-specific lookup an inventory. It was a second source of target
identity with no connection to the deployed provider set.

## Findings and changes

| Priority | Observed behavior | New boundary and verification |
| --- | --- | --- |
| P0 · Source identity | The checkout resource admitted three labels for two adapters. A different renderer could be present and still have no name in this reader. The linked test selected one of two expected IDs with a fallback branch. | Remove that resource and its build inputs. Compose IDs from target contracts and artifact names from the corresponding installed providers. Exercise the real distribution, alternate catalogs in one process, colliding labels and generated names. |
| P0 · Replay | A configured host could read a different contract root during inspection, inventory lookup and proposal verification. Reassigning an artifact after capture could change a source-only render. | Pass the same contract root throughout. Capture the source target separately from the operation checks, compare it again on render and export, and preserve the original selection authority. A missing provider or changed association cannot establish the previous selection. |
| P1 · Projection | The distribution ran a chain of concrete capability refinements for every target. Every rule had to reject unrelated targets itself. | Register a generator, renderer factory and ordered trusted rules together. Resolve only the selected entry against its active provider, require compilation integrity and check identity after each rule. Eleven additional registrations exercise order, absence, duplicates and deliberate relabeling. |
| P2 · Operation evidence | Raw word matching could expose a module because its name occurred inside a resource. The ordinary and conditional readers treated explicit action operands differently. | Read complete installed signatures, check required fields, literal types and unique ownership. Keep quotes intact across clause and argument boundaries. Check the same source occurrences, order, control scope and model review during repair. |
| P3 · Operator choices | Interactive fallback IDs, a filename suffix rule and an overloaded no-target answer were independent of the installed inventory. | Resolve exact IDs first, allow normalized answers only for one owner and supply a distinct no-target answer. Replay historical spellings only in saved packets. When an early capture has no list, recover only the recorded choice. |
| P4 · Packaged examples | Shared commands, prompts and the product isolation script knew the name, target and files of one release example. | Review an explicit package declaration. Bind the target, description and member digests on selection. Require exact agreement with the build manifest. Verify different kits sharing a target and reject renamed, linked, oversized, unlisted or changed members. |

## Where to extend the system

1. **Target identity.** Supply target descriptors to the selected contract root.
   The frontend receives an immutable `SourceTargetCatalog` and cannot load
   concrete adapters. An empty catalog still admits portable operations.
   Library callers supply the catalog explicitly for named requests and
   again when reading source requirements. A verbatim ID in a list heading
   requires no translated platform name. A collision in prose requires review.
2. **Execution support.** Register trusted implementations in the distribution.
   The current reference distribution has six descriptors and three providers.
   Each provider contributes its own output filename. A registration also
   identifies the exact pairs created by its factory. Reusing the same ID,
   generator or renderer in a different registration cannot inherit the
   original plan refinements. Plan restrictions,
   retry evidence, native materialization and execution remain separately
   checked. Only the concrete distribution knows which modules it ships.
   Provider discovery never imports executable code from a goal or from YAML.
3. **Operation support.** Define the installed action, inputs, outputs and
   capability binding. The composed profile can use an explicit qualified
   action with assignments, including repeated calls. A viable unique producer
   with the same input shape and a guaranteed public result can also be offered
   without a name match. Being offered cannot establish a requested action.
   Ambiguous or sensitive results do not qualify for that inference. The
   assignment reader preserves a trailing current or parent directory
   component. Quote operands with ambiguous terminal punctuation.
4. **Other languages.** Use explicit subject, implementation and typed
   operations when the bounded reader cannot recover the request. The
   [operator guide](../../docs/GOAL_AUTHORING.md#choosing-a-target-from-the-installed-contracts)
   describes the inputs and review steps. The installed test compares a
   Japanese request with an English one against an external binding.
5. **Operator bundles.** Publish a reviewed file set and its target in the
   distribution's kit inventory and build manifest. No user prose selects a
   kit. Product isolation verifies every bundle. At selection, only the
   requested bundle contributes files or consumes its byte allowance.
   Copying a package creates no capability or adapter registration.

## Review of the three public measurement failures

The public validation run on `02b26c80` ended with a rejected literal.
The recorded result does not include intermediate model decisions. Replaying
the same well-formed control answers on three revisions exposed an earlier
regression. A disjunction between events could be mistaken for a second
condition on the outcome. The compact draft would then be discarded
before the record table was reviewed.

For a shared procedure without individual clause assignments, a coordinated
event list can now locate an action for review. Named terms must also occur
outside the list. Independent processing needs separate source support.
The second reading sees the complete clause and must cite the action.
Contradictory policies elsewhere in the procedure can veto either a direct
or a model-selected continuation. Retry and named handler ownership checks
retain their original scope. The argument validator is unchanged.

The service reader also used to find method and path pairs inside messages.
It now distinguishes standalone operands from opaque payloads at the source
position. An embedded address cannot supply a service origin or silently
redirect a request to an inherited one. Selection and record checks still
apply to every route.

A second failure showed that the subject check had lost the retry owner.
The outline now proves which attempt group a collective reference can
identify before clause IDs are renumbered. A group must have a single
protected occurrence, a matching policy and an adjacent handler. A detached
policy has to contain just the retry limit and delay. A dual reference
requires two attempts. The source prompts receive no inferred names.

The third failure reported an incompatible earlier result. Candidate
discovery had dropped the descriptions under `knownSystems`, hiding
installed producers. The reader now uses standalone inventory references
in the descriptions, with the same masking rules as the request. A
generic step under an indefinite determiner also needs to be distinguished
from a named operation. A modified or qualified step still needs explicit
ownership. With fixed simulation responses, these changes reproduce the
previously accepted output reference without guessing a field or producer.

## Second review against cc9e4baf

The original mistake was to promote a property of the sample to an
invariant of the reader. A second mistake was to treat matching an ID as
proof that two implementations had the same behavior. Both mistakes can
pass tests that vary only the text of the request.

| Counterexample | Required outcome |
| --- | --- |
| A provider keeps the ID and rebuilds the generator and renderer pair. | Inherited continuity claims, retry refinements and plan-specific rules are absent. An explicit evidence document remains authoritative, including its errors. An installation with one provider validates that provider's evidence. The portfolio check still validates every file. |
| A record field is renamed to a noun also used to express row scope. | The two operands and the quantifier occupy separate slots. Changing the count, the field or a qualification still fails. Use the assignment form for ambiguous articles. |
| An unrelated known system is added to a request with an explicit argument. | Capture and repair must still reject a rewritten argument. A later user answer has its own conversation path. |
| A citation ends before the direct object or prerequisite of a recovery verb. | Inspect the entire source complement. Do not drop a requested recovery operation or authorize continuation on a partial citation. |
| A possessive apostrophe precedes a denial. | The denial remains visible. Quoted and assigned data remain opaque. A backup locator and a positive status must both respect the source veto. |
| A cleanup guard mentions a duration in a discarded or conditional instruction. | Check the complete value. A standard retention policy must be a safety policy with a positive duration. Keep the original value and the [migration guidance](../../docs/TYPED_POLICY_STATE_LIFETIME_MIGRATION.md). Conflicting Boolean controls in the same scope block in either order. |
| An optional template receives a checkout denial, a restricted schedule or several maintenance actions. | Remove the checkout and its edges. Withhold an incomplete schedule. Require explicit steps when one operation slot cannot represent all the work. |
| A deployment omits an implementation. | Keep the semantic subject and verification resource. Invent no controller, registry, secrets, test command or pod selector. A destination cannot select a binding. A named controller in a draft requires clarification even when it is a familiar module. |

The deployment template still declares a test and an image build. Only
the explicitly selected scenario normalizer uses these conventions.
An example, a standard catalog hint and an installed implementation
have different owners. The first provides a starting shape, the second
can identify a name in a draft, and only the last can participate in
binding a concrete action. A draft can be intentionally incomplete.

## Relative references in a shared procedure

The stricter continuation check on `eb20d6ae` also rejected a genuine
reference to a different member of the same group. A short citation
cannot establish the object of that reference. Reconstruct the complement
at its original position. In a single repeated procedure, require a
separate affirmation of independent work and the same quantified member
role elsewhere in the source. Keep every modifier in that role. The
second reading can then confirm the instruction. A role match cannot
select a route, infer how many records exist, or substitute one row for
another. The source table and the per-row control review still own
those decisions.

The tests vary the noun, its modifier, the order of evidence and the
extent of the citation. A direct object, a quoted noun, a precondition
or an unrelated group cannot authorize continuation. The procedure
test changes an otherwise valid disposition after expansion and checks
that review rejects the mutated record.

## Limits and next step

The grammar for ordinary prose still has language-specific verbs, particles,
units, polarity and role rules. Its coverage is finite. The compiler has
specific readers for operations such as checkout and image construction.
The optional scenario normalizer still recognizes domain terms. These are
places to test interpretation on novel inputs. Extending an installed
target, package or fully declared action needs no new sentence pattern.
A new semantic capability or execution mechanism still needs evidence.

Three boundaries remain important during the next iterations.

1. Keep the independent joined-field review first. Reject a valid plan
   that consumes a different field even when both branches and the final
   type agree. Keep the earlier requirements versions readable.
2. Record operation identity, origin, role, polarity and owned spans in
   versioned evidence. `IntentSourceContradictionAuthority` still rereads
   the description for the backup veto. Retain the veto until replay
   proves equivalent or stronger coverage. Ambiguous words across languages
   can still force clarification, including a reflexive particle interpreted
   as a conditional. A new synonym must never be the sole proof of permission.
3. Keep `ScenarioPackRegistry.bestMatch` confined to opt-in normalization.
   The ranked templates cannot represent arbitrary compositions. Migrate
   reusable fragments to explicit operations, data edges and control
   regions with source coverage for every occurrence. Exercise an unseen
   module and provider together, turn the provider off, permute the
   data and change one dependency. The requested graph must survive a
   provider change and the altered dependency must fail review.

Requirements versions 6, 7 and 9 describe source operations. A detached
requirements file by itself cannot prove who owned a filename at an earlier
date. Retain the session or supply an explicit expected target when using
those bytes independently. For old unconfirmed target decisions without
an inventory, start a new review. A changed kit description also requires
fresh selection.

No model settings, acceptance thresholds, workflow jobs, encrypted inputs
or comparison cohorts are changed here. The PR records the checks on its
current commit. The next roadmap item remains independent reviewer criteria
for joined field projections in a new version of the requirements contract.
