# Module-defined operations

A module can introduce a new operation in its action descriptor. The author supplies the meaning and the data contract. The compiler checks the binding, preserves the identity and effects in a plan, and requires independent target evidence. No enum member, scenario template, verb list or provider prompt is needed for an explicit call.

Use `implements` for an implementation of a standard meaning. Use `operation` for a meaning owned by the module. They are mutually exclusive. A qualified meaning such as `survey:CAPTURE` is distinct from every portable capability and from `atlas:CAPTURE`.

## Try an independent installation

Start in a checkout with the installed `flow-core` on PATH. The following commands create a separate, complete contract root and add a file that was absent at build time. They generate a plan without contacting a device.

```bash
export CONTRACT_ROOT="$(mktemp -d)"
while IFS= read -r path; do
  mkdir -p "$CONTRACT_ROOT/$(dirname "$path")"
  cp "$path" "$CONTRACT_ROOT/$path"
done < gradle/reference-contract-resources.txt

cat > "$CONTRACT_ROOT/modules/survey.yml" <<'YAML'
kind: FlowModule
name: survey
version: "1.0"
description: Observation contracts
systemTypes:
  instrument: {input: {}}
actions:
  sample:
    kind: action
    operation: {name: CAPTURE, description: Acquire one measurement}
    targetTypes: [instrument]
    input: {}
    output:
      reading: {type: number, required: true}
    effects: {reads: [instrument.sample]}
    safety: {destructive: false}
  record:
    kind: action
    operation: {name: ARCHIVE, description: Retain a selected measurement}
    targetTypes: [instrument]
    input:
      value: {type: number, required: true}
      label: {type: text, required: true}
    output: {}
    effects: {creates: [collection.entry]}
    safety: {destructive: false}
YAML

goal='Use survey.sample survey:CAPTURE, then Use survey.sample survey:CAPTURE, then Use survey.record survey:ARCHIVE value=@1.reading label=North.'
flow-core modules --bindings --contracts "$CONTRACT_ROOT"
flow-core normalize --contracts "$CONTRACT_ROOT" --lower --out "$CONTRACT_ROOT/plan" "$goal"
```

The third step consumes the first reading even though the second sample also produces a number. Inspect `normalized-intent.json` for the reference, `intent-capability-validation-report.json` for the binding and `execution-plan.json` for the required features, effects and data edges. Replace `@1.reading` with `@3.reading` or change the output guarantee to `required: false` and use a fresh output directory. Neither variation may supply the mandatory input.

An external root must still contain the release inventory. Only direct `.yaml` and `.yml` module files can extend it. File names use the existing bounded resource path grammar. The snapshot records the origin, path, byte count and hash of the additional files. The packaged defaults stay isolated from the working directory.

## Declaration and validation rules

- Give the action a unique local operation name matching `[A-Z][A-Z0-9_]{0,63}` and a nonblank description. The module supplies the namespace. The exact action is still selected with `uses: survey.sample`. Changing an input cannot select a different operation.
- Supply a closed input schema, output schema, target system types, effects and safety declarations. The field `system` selects the declared system. Portable metadata aliases such as `tool` and `engine` may be ordinary arguments of a module operation. Each declared deletion needs destructive classification and safety controls.
- The inventory-independent intent retains the qualified identity and arguments. Only the exact installed binding supplies the description and effects. The compiler records them as `operationDescription` and `operationEffects` under the binding with effect policy `MODULE_DECLARED`. Review the contract itself when judging whether its claims are correct.
- Public automatic composition requires a unique system type without required configuration or implicit defaults. It withholds actions requiring secrets, hidden inputs, destructive work or approval. A required input needs a compatible guaranteed public output. An arbitrary operation name cannot act as an approval gate.
- The target feature for the example is `operation.survey:CAPTURE` or `operation.survey:ARCHIVE`. Generic task support and similar names cannot grant that feature. A target still needs actual projection, control and transport support before it can produce a deliverable.

## Provider and replay

Set `compiler.contracts` in the [authoring configuration](GOAL_AUTHORING.md) to the same absolute root. The host derives new choices from `modules --bindings`. The portable `catalog` stays independent of the installation. The compiler checks captured source occurrences even when a provider produced the proposal.

```bash
flow-author plan "$goal" --config "$CONFIG" --out "$RUN"
flow-author check --run "$RUN" --contracts "$CONTRACT_ROOT" --json
```

Use a new session directory for `RUN`. Only the first command calls the configured provider. The second uses the current compiler and caller-selected root. Moving an unchanged installation is allowed. Editing the recorded module set, including just an effect, requires a fresh session. The override applies to operation review. It grants no export authority. Supply independent occurrence requirements using versions 9 through 11 when reviewing other proposals.

## Binding effects to resource addresses

A resource type alone cannot distinguish reading one record from modifying another record of the same type. Each entry below gives the effect a type and the exact action input that supplies its address.

```yaml
input:
  origin: {type: map, required: true}
  partition: {type: text, required: true}
  slot: {type: text, required: true}
effects:
  reads: [{resource: record, parameter: origin}]
  writes: [{resource: record, parameter: slot, scopeParameter: partition}]
```

| Declaration | Supplied values | Resolved address | Independent review parameter |
| --- | --- | --- | --- |
| `parameter: origin` | `origin: {scope: north, type: record, key: item}` | `(north, record, item)` | `origin` |
| `parameter: slot, scopeParameter: partition` | `slot: item`, `partition: south` | `(south, record, item)` | `slot` |

The first form requires a map with exactly three fields. Its type must match the declaration. The second requires two distinct text inputs. The declaration supplies the type. Both forms use exact values, including case. Keys and scopes have 1–1000 characters and cannot be blank. Do not send secrets as address data.

- Apply one representation per input. Multiple effects may share an input when the resource type and scope binding agree. Distinct keys can share a scope input. A scope input cannot double as an address key.
- Use required, public, explicitly supplied inputs. Defaults, optional fields, system configuration fields and sensitive or secret parameters cannot serve as address components. Use the same identifier grammar as a resource requirement parameter.
- When an address comes from another step, its projected field must be public, required and of the appropriate type. The compiler traces assignments and checks every incoming branch of a merge. A map input must provide the whole address. A secret, an optional output or an arbitrary expression cannot supply the missing guarantee.
- Give every effect a binding or keep the entire action in the legacy label format. Only an action declaring `operation` can use bindings. Duplicate roles within one bucket are invalid. Destructive operations need safety controls and cannot claim only reads.
- The eight buckets retain their meanings. `reads` is read-only. `writes` and `filesystem` map to upsert. `creates`, `updates`, `deletes`, `executes` and `network` map to create, update, delete, execute and emit. All except read block a shared-resource claim. No resource name establishes a domain or grants retry safety.
- The installed inventory exposes `resourceEffects`. Each plan effect carries `resourceBinding`. The graph digest covers the input roles even when the argument values coincide. A changed role requires new review. Legacy effects omit the binding.

### Check a mixed operation locally

Start with a fresh contract root created by the copy loop above. Install the [example module](../examples/module-resources/relay.yml) and compile the [manual proposal](../examples/module-resources/transfer.proposal.json). The [independent requirements](../examples/module-resources/preconditions.json) pin two existing instances. The commands fill the example graph digest and the reviewed node ID. A real reviewer must check the graph before pinning it, supply fresh time and challenge values, and obtain signed observations under independent trust.

```bash
demo=examples/module-resources
cp "$demo/relay.yml" "$CONTRACT_ROOT/modules/"
flow-core proposal "$demo/transfer.proposal.json" --contracts "$CONTRACT_ROOT" --out "$CONTRACT_ROOT/plan"
python3 - "$CONTRACT_ROOT" "$demo" <<'PY'
import json, sys
from pathlib import Path
root, demo = map(Path, sys.argv[1:])
plan = json.loads((root / "plan/proposal-review.json").read_text())
criteria = json.loads((demo / "preconditions.json").read_text())
criteria["graphDigest"] = plan["graphDigest"]
target, = plan["resourceTargets"]
for operation in criteria["operations"]:
    assert operation["selector"]["capability"] == target["capability"]
    assert operation["parameter"] in target["parameters"]
    operation["selector"]["nodeId"] = target["nodeId"]
(root / "review.json").write_text(json.dumps(criteria))
PY
flow-core preconditions "$demo/transfer.proposal.json" --source-kind proposal \
  --contracts "$CONTRACT_ROOT" --requirements "$CONTRACT_ROOT/review.json" \
  --evaluated-at 2026-12-01T10:00:30Z --out "$CONTRACT_ROOT/preflight"
```

Expect exit 3 and two `PRECONDITION_OBSERVATION_MISSING` results in `preflight/operation-precondition-review.json`. Both operations select the same task and resolve different addresses. Removing the destination requirement leaves an uncovered effect. Changing the destination to the same address as the source would require a single consistent ownership policy. A shared read cannot authorize a write through an alias.

[Preconditions](OPERATION_PRECONDITIONS.md) require literal addresses. [Outcomes](OPERATION_OUTCOMES.md) can also follow a reference to a complete address with a unique signed binding and appropriate source evidence. Each dynamic key or scope needs [its own signed source](RUN_EVIDENCE.md#resource-continuity). An input binding cannot prove a new output allocation. An installed declaration is a statement about intended effects. Independent evidence is still required to establish actual behavior.

### Reviewing repeated calls

If two calls share their operation, scope and literal arguments, a semantic selector alone is ambiguous. Open the independently reviewed canonical plan, pin that graph digest and use the exact canonical node ID in each resource selector. For example, the following selector identifies the operation in the example plan.

```json
{"capability": "relay:FORWARD", "workflow": "route", "nodeId": "source:4:move"}
```

Find the task in `canonical-execution-plan.json`. Match its `id` and workflow to `resourceTargets[].planNodeId` and `workflow` in `proposal-review.json`. Use the corresponding `nodeId` for the selector. The compatibility plan ID and the graph ID can differ. Supply a separate requirement for every relevant pair of node and operand. The node ID narrows the existing filters. A mismatching workflow, capability or literal still fails. A signed observation for a different occurrence cannot satisfy the requirement. Source fidelity checks remain independent of generated node IDs.

## Resource lifecycle

The compiler and outcome reviewer share one transition rule. An address consists of the exact scope, type and key. Several input roles can denote one address. They contribute one **unordered** set of effects per invocation, regardless of descriptor order. Different scopes or types remain independent. Names of actions, modules and providers do not participate in this decision.

| Declared operation | Required state | State after success |
| --- | --- | --- |
| CREATE | Absent | Present, new generation |
| READ, EXECUTE, EMIT | Present | Present |
| UPDATE | Present | Present, same generation |
| DELETE | Present | Absent, generation closed |
| UPSERT | Either | Present, with a new generation if previously absent |

The first access starts a local generation count at one. A known absence rules out a read, update or second removal. A known presence rules out another create. Incompatible requirements or final states on aliases are contradictions. For example, an unordered create and delete cannot establish which happened first. Use separate calls for ordered effects. The lifecycle of a bound role describes the intended transition of the addressed resource. It provides no ownership, authorization or retry grant.

### Address returned by the creator

A creator can request a new address from a provider. The module defines the relationship between the request input and the returned field.

```yaml
input:
  request: {type: map, required: true}
output:
  address: {type: map, required: true}
effects:
  creates:
    - {resource: folio, parameter: request, output: address}
```

Supply exactly `{scope: gallery, type: folio}` as the request. The provider assigns the key. An allocation requires a public, required map field on both sides, an unambiguous output and a declared result. Only a create can declare an allocation with `output`. A second allocation in the same call needs its own request and output. A generated address and a split key with `scopeParameter` cannot share a role.

A later call can use `ref:issued.address` in structured intent when the creator has result `issued`. Its own declaration might use `reads: [{resource: folio, parameter: locator}]`. The compiler checks the producer type even when two fields both have map signatures. Choosing the wrong sibling field cannot satisfy an independently pinned output slot. Use structured input for the request map. The scalar text assignment grammar cannot express this object.

### Returning the same identity

A transformation can change the representation of a record and still return the address of the original instance. Declare that relationship on its exact role. For example, an action may read one resource and return its address alongside an unrelated map.

```yaml
input:
  locator: {type: map, required: true}
output:
  carried: {type: map, required: true}
  summary: {type: map, required: true}
effects:
  reads:
    - {resource: folio, parameter: locator, preservesAs: carried}
```

With a result named `view`, the next call can consume `ref:view.carried`. A `preservesAs` declaration is valid for reads, updates and writes. The input and output are required public maps. A split key, an allocating role or a deletion cannot make this promise. Two inputs cannot own the same output field. Every effect on the input must agree on its mapping.

Compilation can follow the known address through this field, local assignments and equal incoming components. Changing the field changes graph identity. At review time each successful preserving invocation needs its own signed binding, including the last invocation if its result is unused. A sibling field or an arbitrary transformation cannot establish continuity of an allocated instance. See [the evidence contract](RUN_EVIDENCE.md#resource-continuity).

### Reviewing a native Flow file

Compile with `flow-core flow source.flow --contracts ROOT`. For a bound module
the `RESOURCE REVIEW TARGETS` section prints the graph digest and the parameter
names for each task. Pin that digest and select the corresponding canonical
node IDs in the independent requirements. Use the reported canonical workflow
name for `execution.workflow`. It can differ from the Flow document name. Use `--source-kind flow` with
`preconditions` or `outcomes`, passing the same source and contract root.
This also exposes native parallel branches to outcome review.

### What can be established

- **Compilation** follows known literal addresses, local assignments and equal components from explicit merges. Alternative paths retain common facts. Unknown keys invalidate only overlapping facts for a known scope. Parallel arms inherit entry facts. Sharing an identifiable address needs all arms to read it. Independent changes survive the join. Possible aliases invalidate overlapping facts. Loops can execute zero times. It can reject a contradiction without knowing the initial contents of an external system.
- **Preconditions** concern existing instances. A future allocation requires run evidence.
- **Outcome review** follows the authenticated invocation trace. [Local assignments and decisions](RUN_EVIDENCE.md#local-values-and-decisions) preserve the actual producer selected for each call. Module and portable operands share the same role check across preconditions, outcomes, recovery and lifecycle review. See [runtime identities](RUNTIME_RESOURCE_IDENTITIES.md#module-declared-allocations-and-generations) for instance and slot checks. A successful declaration alone cannot establish that an operation happened.

[Signed regression examples](../flow-frontends/src/test/kotlin/org/flowlang/frontend/outcomes/ModuleResourceLifecycleTests.kt) cover creation, access, mutation, removal and reuse across two independent modules. Run them with the planning and transition checks from the repository root.

```bash
./gradlew :flow-semantic-kernel:test --tests '*ResourceLifecycleTests' \
  :flow-frontends:test --tests '*ModuleResourcePlanningTests' --tests '*ModuleResourceLifecycleTests' \
  --tests '*ModuleResourceParallelTests' --tests '*ResourceComponentTests'
```

## Compatibility and limits

Standard enum values and their wire spellings are unchanged. Kotlin consumers of `IntentStep.capability`, `RequirementSelector.capability` and related records must recompile against `OperationCapability`. Match `StandardCapability` for portable meanings and `ModuleCapability` for installed ones. Serialized operation identifiers remain strings. A bare unknown identifier, owner mismatch or unbound module operation fails validation.

For independent review use the retained source or an occurrence requirements file (v9–11). Inline `--expect` and `--forbid` selectors describe portable operations. A module argument named `backup`, `dryRun` or `changeTicket` remains data. It cannot satisfy a control obligation.

The explicit grammar has bounded clauses and inputs. It does not infer a new operation from arbitrary prose. A declaration cannot install executable code, introduce new control primitives or add a runtime adapter. The current schema uses the existing value types and effect categories. Retried operations still require a separately established read-only contract. Resource precondition review needs an effect tied to a specific operand. Module effect labels alone cannot prove that relationship, so the review returns `PRECONDITION_UNKNOWN_EFFECTS`.
