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

## Compatibility and limits

Standard enum values and their wire spellings are unchanged. Kotlin consumers of `IntentStep.capability` and related records must recompile against `OperationCapability`. Match `StandardCapability` for portable meanings and `ModuleCapability` for installed ones. Serialized operation identifiers remain strings. A bare unknown identifier, owner mismatch or unbound module operation fails validation.

For independent review use the retained source or an occurrence requirements file (v9–11). Inline `--expect` and `--forbid` selectors describe portable operations. A module argument named `backup`, `dryRun` or `changeTicket` remains data. It cannot satisfy a control obligation.

The explicit grammar has bounded clauses and inputs. It does not infer a new operation from arbitrary prose. A declaration cannot install executable code, introduce new control primitives or add a runtime adapter. The current schema uses the existing value types and effect categories. Retried operations still require a separately established read-only contract. Resource precondition review needs an effect tied to a specific operand. Module effect labels alone cannot prove that relationship, so the review returns `PRECONDITION_UNKNOWN_EFFECTS`.
