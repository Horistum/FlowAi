// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.standard

data class StandardDiagnosticCode(
    val code: String,
    val area: String,
    val severity: String,
    val stability: String = "stable",
    val usedBy: List<String>,
    val description: String
)

data class StandardDiagnosticCatalogReport(
    val standardVersion: String = FlowStandardVersions.FLOW_STANDARD_VERSION,
    val diagnosticCatalogVersion: String = "1.0",
    val codes: List<StandardDiagnosticCode>
)

/** Stable diagnostic code catalog for Flow public reports. */
object StandardDiagnosticCatalog {
    val codes: List<StandardDiagnosticCode> = listOf(
        code("INVALID_SEMANTIC_ID", "intent", "error", "intent-capability-validation-report.json", "An authored identity is blank or contains malformed Unicode."),
        code("DUPLICATE_INTENT_INPUT", "intent", "error", "intent-capability-validation-report.json", "Intent declares an input identity more than once."),
        code("DUPLICATE_INTENT_SYSTEM", "intent", "error", "intent-capability-validation-report.json", "Intent declares a system identity more than once."),
        code("DUPLICATE_INTENT_TRIGGER", "intent", "error", "intent-capability-validation-report.json", "Intent declares a trigger identity more than once."),
        code("DUPLICATE_INTENT_POLICY", "intent", "error", "intent-capability-validation-report.json", "Intent declares a policy identity more than once."),
        code("INTENT_SYMBOL_COLLISION", "intent", "error", "intent-capability-validation-report.json", "Distinct declarations map to the same Flow binding in one workflow."),
        code("INTENT_SYSTEM_COLLISION", "intent", "error", "intent-capability-validation-report.json", "An authored system conflicts with a required semantic system."),
        code("INTENT_NAME_EMPTY", "intent", "error", "intent-capability-validation-report.json", "Intent document has an empty name."),
        code("UNKNOWN_INTENT_FIELD", "intent-source", "error", "intent-source-diagnostic.json", "Intent source contains a field outside the declared source contract."),
        code("UNSUPPORTED_INTENT_KIND", "intent-source", "error", "intent-source-diagnostic.json", "Intent source declares an unsupported document kind."),
        code("UNSUPPORTED_INTENT_VERSION", "intent-source", "error", "intent-source-diagnostic.json", "Intent source declares an unsupported intent contract version."),
        code("MISSING_REQUIRED_INTENT_FIELD", "intent-source", "error", "intent-source-diagnostic.json", "Intent source is missing a required field."),
        code("NON_STRING_OBJECT_KEY", "intent-source", "error", "intent-source-diagnostic.json", "Intent source object contains a non-string key."),
        code("INTENT_NUMBER_PRECISION_LOSS", "intent-source", "error", "intent-source-diagnostic.json", "The authored numeric literal cannot be represented without changing its value."),
        code("UNSUPPORTED_INTENT_VALUE_TYPE", "intent-source", "error", "intent-source-diagnostic.json", "Intent source contains a value type outside the normalized value model."),
        code("UNKNOWN_TRIGGER_TYPE", "intent-source", "error", "intent-source-diagnostic.json", "Intent source trigger type is unknown."),
        code("UNKNOWN_SCHEDULE_KIND", "intent-source", "error", "intent-source-diagnostic.json", "Intent source schedule kind is unknown."),
        code("UNKNOWN_WORKFLOW_KIND", "intent-source", "error", "intent-source-diagnostic.json", "Intent source workflow kind is unknown."),
        code("REMOVED_SCHEDULE_CAPABILITY", "intent-source", "error", "intent-source-diagnostic.json", "Intent source uses the removed schedule step capability instead of a top-level trigger."),
        code("UNKNOWN_STANDARD_CAPABILITY", "intent-source", "error", "intent-source-diagnostic.json", "Intent source step capability is unknown."),
        code("INTENT_FIELD_TYPE_MISMATCH", "intent-source", "error", "intent-source-diagnostic.json", "Intent source field has the wrong structural type."),
        code("INTENT_LIST_ITEM_TYPE_MISMATCH", "intent-source", "error", "intent-source-diagnostic.json", "Intent source list contains an item with the wrong type."),
        code("INVALID_INTENT_BOOLEAN", "intent-source", "error", "intent-source-diagnostic.json", "Intent source boolean is not true or false."),
        code("UNKNOWN_POLICY_TYPE", "intent-source", "error", "intent-source-diagnostic.json", "Intent source policy type is unknown."),
        code("DUPLICATE_SYSTEM_CONFIG_SOURCE", "intent-source", "error", "intent-source-diagnostic.json", "Intent system config declares one key through conflicting source forms."),
        code("EMPTY_SECRET_REFERENCE", "intent-source", "error", "intent-source-diagnostic.json", "Intent secret reference is empty."),
        code("EMPTY_INTENT_REFERENCE", "intent-source", "error", "intent-source-diagnostic.json", "Intent value reference is empty."),
        code("EMPTY_INTENT_EXPRESSION", "intent-source", "error", "intent-source-diagnostic.json", "Intent expression is empty."),
        code("INVALID_INTENT_REFERENCE", "intent-source", "error", "intent-source-diagnostic.json", "Intent reference contains an invalid path."),
        code("MULTIPLE_WORKFLOWS_LOWERING_UNSUPPORTED", "intent", "error", "intent-capability-validation-report.json", "Legacy diagnostic retained for report compatibility; AR-02C supports independent workflow lowering."),
        code("EMPTY_INTENT_WORKFLOW_NAME", "intent", "error", "intent-capability-validation-report.json", "Intent workflow name is empty."),
        code("DUPLICATE_INTENT_WORKFLOW", "intent", "error", "intent-capability-validation-report.json", "Intent declares one workflow name more than once."),
        code("EMPTY_TRIGGER_WORKFLOW_ROUTE", "intent", "error", "intent-capability-validation-report.json", "Intent trigger has no valid workflow route."),
        code("DUPLICATE_TRIGGER_WORKFLOW_ROUTE", "intent", "error", "intent-capability-validation-report.json", "Intent trigger repeats one workflow route."),
        code("CROSS_WORKFLOW_STEP_DEPENDENCY", "intent", "error", "intent-capability-validation-report.json", "Intent step dependency crosses workflow ownership without an explicit contract."),
        code("STOP_ON_ERROR_FALSE_UNSUPPORTED", "intent", "error", "intent-capability-validation-report.json", "The current canonical failure contract cannot represent continue-on-error semantics."),
        code("UNSUPPORTED_INTENT_POLICY_LOWERING", "intent", "error", "intent-capability-validation-report.json", "Intent policy type has no canonical lowering contract."),
        code("EMPTY_STEP_OUTPUT", "intent", "error", "intent-capability-validation-report.json", "Intent step declares an empty output name."),
        code("DUPLICATE_STEP_OUTPUT", "intent", "error", "intent-capability-validation-report.json", "Intent step declares one output more than once."),
        code("DUPLICATE_INTENT_STEP", "intent", "error", "intent-capability-validation-report.json", "Intent contains duplicate step identifiers."),
        code("UNKNOWN_STEP_DEPENDENCY", "intent", "error", "intent-capability-validation-report.json", "Intent step depends on an unknown step id."),
        code("CYCLIC_STEP_DEPENDENCY", "intent", "error", "intent-capability-validation-report.json", "Intent step dependencies contain a cycle."),
        code("UNKNOWN_SYSTEM_TYPE", "intent", "warning", "intent-capability-validation-report.json", "Intent references a system type outside the loaded module contracts."),
        code("MISSING_REQUIRED_STEP_PARAM", "intent", "error", "intent-capability-validation-report.json", "Intent step misses a parameter required by its standard capability contract."),
        code("UNKNOWN_STEP_PARAM", "intent", "error", "intent-capability-validation-report.json", "Intent step declares a parameter outside its capability contract."),
        code("UNKNOWN_INTENT_SYSTEM", "intent", "error", "intent-capability-validation-report.json", "Intent step references an undeclared system."),
        code("INTENT_SYSTEM_TYPE_MISMATCH", "intent", "error", "intent-capability-validation-report.json", "Intent step references a system whose type does not satisfy the capability requirement."),
        code("MISSING_REQUIRED_SYSTEM", "intent", "error", "intent-capability-validation-report.json", "Intent requires a system that is not declared."),
        code("MISSING_SYSTEM_CONFIG", "intent", "error", "intent-capability-validation-report.json", "A declared system misses required configuration."),
        code("UNKNOWN_SYSTEM_CONFIG", "intent", "warning", "intent-capability-validation-report.json", "A declared system contains configuration not defined by its module contract."),
        code("SECRET_CONFIG_NOT_SECRET_REF", "intent", "error", "intent-capability-validation-report.json", "Sensitive system configuration must be represented as a secret reference."),
        code("SYSTEM_CONFIG_TYPE_MISMATCH", "intent", "error", "intent-capability-validation-report.json", "System configuration value does not match the required schema type."),
        code("TARGET_NOT_FOUND", "flow-validation", "error", "validation-report.json", "Flow AST action targets an unknown system."),
        code("TARGET_TYPE_INVALID", "flow-validation", "error", "validation-report.json", "Flow AST action targets a system type not accepted by the module action."),
        code("MISSING_PARAM", "flow-validation", "error", "validation-report.json", "Flow AST action misses a required module parameter."),
        code("SAFETY_REQUIRED", "flow-validation", "error", "validation-report.json", "Destructive Flow AST action lacks a safety rule."),
        code("APPROVAL_REQUIRED", "flow-validation", "error", "validation-report.json", "An action contract requires unconditional approval before planning."),
        code("ROLLBACK_APPROVAL_REQUIRED", "flow-validation", "error", "validation-report.json", "Rollback-sensitive work outside an error handler requires unconditional approval."),
        code("FLOW_ERROR_HANDLER_EMPTY", "flow-validation", "error", "validation-report.json", "Workflow-level error handler must contain at least one statement."),
        code("ENVIRONMENT_APPROVAL_REQUIRED", "flow-validation", "error", "validation-report.json", "A policy-classified sensitive environment requires unconditional approval."),
        code("ENVIRONMENT_CLASSIFICATION_UNKNOWN", "flow-validation", "error", "validation-report.json", "Environment evidence is dynamic or unclassified and cannot proceed to planning."),
        code("SAFETY_REQUIRES_CLARIFICATION", "safety", "error", "intent-decision-report.json", "Safety policy requires clarification before lowering."),
        code("SAFETY_UNMITIGATED_HIGH_RISK", "safety", "error", "intent-decision-report.json", "Intent contains an unmitigated high risk."),
        code("SAFETY_REQUIRES_APPROVAL", "safety", "error", "intent-capability-validation-report.json", "Safety policy requires approval."),
        code("SAFETY_REQUIRES_DRY_RUN", "safety", "error", "intent-capability-validation-report.json", "Safety policy requires dry-run confirmation."),
        code("SAFETY_REQUIRES_BACKUP", "safety", "error", "intent-capability-validation-report.json", "Safety policy requires a backup."),
        code("SAFETY_REQUIRES_ROLLBACK_PLAN", "safety", "error", "intent-capability-validation-report.json", "Safety policy requires a rollback plan."),
        code("SAFETY_REQUIRES_CHANGE_TICKET", "safety", "error", "intent-capability-validation-report.json", "Safety policy requires a change ticket."),
        code("SAFETY_DESTRUCTIVE_OPERATION", "safety", "error", "intent-capability-validation-report.json", "Destructive operation lacks sufficient safety mitigation."),
        code("SAFETY_EXTERNAL_SIDE_EFFECT", "safety", "error", "intent-capability-validation-report.json", "External side effect lacks approval or notification guardrail."),
        code("SAFETY_CLEANUP_REQUIRES_RETENTION", "safety", "error", "intent-capability-validation-report.json", "Cleanup operation requires explicit retention or safety rule."),
        code("CONTROL_EVIDENCE_DYNAMIC", "safety", "warning", "intent-capability-validation-report.json", "Control evidence is dynamic and requires explicit materialization enforcement capabilities."),
        code("SAFETY_POLICY_EVIDENCE_UNKNOWN", "safety", "error", "intent-capability-validation-report.json", "Control policy evidence is missing or cannot be evaluated safely."),
        code("TARGET_UNSUPPORTED_FEATURE", "target", "error", "execution-readiness-report.json", "Target cannot represent a required feature."),
        code("TARGET_STRICT_PARTIAL_FEATURE", "target", "error", "execution-readiness-report.json", "Strict mode treats partial target support as blocking."),
        code("TARGET_PARTIAL_FEATURE", "target", "warning", "execution-readiness-report.json", "Target can represent a feature only partially."),
        code("TARGET_UNSUPPORTED_CAPABILITY", "target", "error", "execution-readiness-report.json", "Target does not support a required capability."),
        code("TARGET_REQUIRES_RUNTIME", "target", "warning", "execution-readiness-report.json", "Target requires an external target-side runtime or adapter capability; Flow Core does not provide one."),
        code("TARGET_PARTIAL_CAPABILITY", "target", "warning", "execution-readiness-report.json", "Target only partially supports a required capability."),
        code("TARGET_NOTES_PROJECTED", "target", "info", "execution-readiness-report.json", "Target projection preserved explicit notes as review evidence without treating them as executable payload."),
        code("TARGET_TARGET_BINDING_UNRESOLVED", "target", "warning", "execution-readiness-report.json", "Target projection contains an unresolved target-owned binding and therefore cannot claim executable readiness."),
        code("UNKNOWN_TARGET", "target", "error", "execution-readiness-report.json", "Requested target is not present in the target registry."),
        code("CLI_TARGET_REQUIRED_FOR_RENDER", "cli", "error", "cli-target-outcome.json", "CLI rejected target rendering because no explicit target selection evidence was supplied."),
        code("CLI_UNKNOWN_COMMAND", "cli", "error", "cli-target-outcome.json", "CLI rejected an unknown command without delegating to a legacy fallback."),
        code("CLI_INVALID_INPUT", "cli", "error", "cli-target-outcome.json", "CLI rejected invalid user input with structured diagnostics."),
        code("PROPOSAL_INVALID_INPUT", "ai-proposal", "error", "proposal-review.json", "Supply one strict UTF-8 JSON document matching the proposal schema."),
        code("FIDELITY_SATISFIED", "request-fidelity", "info", "request-fidelity-review.json", "The listed requirement is satisfied within the bounded canonical checks."),
        code("FIDELITY_VIOLATED", "request-fidelity", "error", "request-fidelity-review.json", "Revise the candidate to preserve the independently reviewed requirement."),
        code("FIDELITY_UNCHECKABLE_GRAPH", "request-fidelity", "warning", "request-fidelity-review.json", "This requirement needs review because its values or control context exceed the bounded evaluator."),
        code("FIDELITY_CLARIFICATION_REQUIRED", "request-fidelity", "warning", "request-fidelity-review.json", "Resolve the cited requirement question and review a new complete requirements document."),
        code("FIDELITY_REVIEW_LIMIT", "request-fidelity", "warning", "request-fidelity-review.json", "The graph exceeds the bounded fidelity review budget."),
        code("FIDELITY_COMPILER_REJECTED", "request-fidelity", "error", "request-fidelity-review.json", "The compiler rejected the candidate; this requirement was not evaluated."),
        code("FIDELITY_OPERATION_FAILURE_SCOPE", "request-fidelity", "error", "request-fidelity-review.json", "Operation-specific failure notification is not representable by the current Intent contract."),
        code("FIDELITY_EXTERNAL_ATOMICITY", "request-fidelity", "error", "request-fidelity-review.json", "The represented graph cannot establish atomic external effects across resources."),
        code("FIDELITY_EXTERNAL_TRUST_EVIDENCE", "request-fidelity", "error", "request-fidelity-review.json", "The represented graph does not establish live external trust evidence."),
        code("FIDELITY_UNREPRESENTED_PREDICATE", "request-fidelity", "error", "request-fidelity-review.json", "The reviewed predicate has no supported bounded fidelity check."),
        code("FIDELITY_INVALID_REQUIREMENTS", "request-fidelity", "error", "proposal-review.json", "Supply a strict independent requirements document with valid source citations and confirmation metadata."),
        code("FIDELITY_REQUEST_MISMATCH", "request-fidelity", "error", "proposal-review.json", "The independent requirements must describe the exact original request, including its context and mode."),
        code("PROPOSAL_VERSION_UNSUPPORTED", "ai-proposal", "error", "proposal-review.json", "Use proposal formatVersion 1."),
        code("PROPOSAL_REQUIRED_FIELD", "ai-proposal", "error", "proposal-review.json", "Supply a nonblank string for this required field."),
        code("PROPOSAL_SOURCE_CLAUSE_UNREVIEWED", "ai-proposal", "error", "proposal-review.json", "Executable export was withheld because source instructions remain unresolved. Inspect the request with goal-contract --explain."),
        code("PROPOSAL_TARGET_CONFLICT", "ai-proposal", "error", "proposal-review.json", "The CLI target must match the target in the supplied request."),
        code("PROPOSAL_TARGET_UNKNOWN", "ai-proposal", "error", "proposal-review.json", "Select a target present in the explicit contract registry."),
        code("PROPOSAL_TARGET_PROJECTION_UNAVAILABLE", "ai-proposal", "error", "proposal-review.json", "The selected target has a declared profile but no installed projection provider; the complete canonical plan remains available."),
        code("PROPOSAL_MULTI_WORKFLOW_TARGET_UNSUPPORTED", "ai-proposal", "error", "proposal-review.json", "Current target contracts cannot materialize multiple workflows; the complete plan remains available."),
        code("CLI_INTEGRITY_BLOCKED", "cli", "error", "cli-target-outcome.json", "CLI rejected a command because an integrity authority blocked the requested operation."),
        code("CLI_LIMIT_EXCEEDED", "cli", "error", "cli-target-outcome.json", "A product input or output exceeded its bounded I/O budget; no output batch was started."),
        code("CLI_INTERNAL_ERROR", "cli", "error", "cli-target-outcome.json", "CLI reported an unexpected internal failure without exposing a stack trace as user output."),
        code("CLI_TARGET_DIAGNOSTIC_FALLBACK", "cli", "warning", "cli-target-outcome.json", "CLI generated diagnostic manifest evidence after expected target materialization was blocked."),
        code("CLI_RENDER_NOT_AUTHORIZED", "cli", "error", "cli-target-outcome.json", "CLI did not emit target syntax because concrete evidence did not authorize rendering."),
        code("ADAPTER_MUST_NOT_READ_INTENT", "adapter", "invariant", "target-adapter-contract.json", "Adapter must not consume or reinterpret human/AI intent artifacts."),
        code("ADAPTER_MUST_PRESERVE_PLAN_NODE_IDS", "adapter", "invariant", "target-adapter-contract.json", "Adapter output must preserve ExecutionPlan node identity."),
        code("ADAPTER_MUST_RESPECT_READINESS", "adapter", "invariant", "target-adapter-contract.json", "Adapter must not generate when readiness blocks generation."),
        code("ADAPTER_SHOULD_EMIT_DIAGNOSTICS", "adapter", "invariant", "target-adapter-contract.json", "Adapter should emit diagnostics for generated, degraded and blocked conversions."),
        code("ADAPTER_CONTRACT_READY", "adapter", "info", "adapter-diagnostics.json", "Adapter contract permits target manifest generation."),
        code("ADAPTER_CONTRACT_DEGRADED", "adapter", "warning", "adapter-diagnostics.json", "Adapter may generate only with documented target limitations."),
        code("ADAPTER_CONTRACT_BLOCKED", "adapter", "error", "adapter-diagnostics.json", "Adapter must not generate target manifest while readiness is blocked."),
        code("ACTION_TARGET_TYPES_MISSING", "module", "warning", "capability-module-contract-report.json", "Module action should declare targetTypes."),
        code("ARTIFACT_REQUIRED_MISSING", "artifact-integrity", "error", "artifact-integrity-report.json", "A required public artifact is missing from the artifact set."),
        code("ARTIFACT_SCHEMA_MISSING", "artifact-integrity", "warning", "artifact-integrity-report.json", "A public JSON artifact is missing an explicit schema declaration."),
        code("ARTIFACT_STANDARD_VERSION_MISMATCH", "artifact-integrity", "error", "artifact-integrity-report.json", "A public artifact declares a different Flow standard version."),
        code("ARTIFACT_DIAGNOSTIC_COVERAGE_FAILED", "artifact-integrity", "error", "artifact-integrity-report.json", "Diagnostic coverage failed for the artifact set."),
        code("DIAGNOSTIC_CODE_UNKNOWN", "diagnostic-coverage", "error", "diagnostic-coverage-report.json", "A public diagnostic report emitted a code outside the standard diagnostic catalog."),
        code("SCHEMA_PUBLIC_OUTPUT_INVALID", "schema", "error", "conformance-manifest.json", "A public output does not satisfy its JSON schema."),
        code("ARCHITECTURE_GOVERNANCE_FILE_MISSING", "architecture", "error", "conformance-manifest.json", "A required architecture governance file is missing."),
        code("ARCHITECTURE_GOVERNANCE_TERM_MISSING", "architecture", "error", "conformance-manifest.json", "A required architecture governance term is missing."),
        code("ARCHITECTURE_FORBIDDEN_DIRECTION_MISSING", "architecture", "error", "conformance-manifest.json", "A forbidden architecture direction is not documented."),
        code("ARCHITECTURE_RUNTIME_PACKAGE_FORBIDDEN", "architecture", "error", "conformance-manifest.json", "Active source exposes a runtime package, which is outside the Flow standard boundary."),
        code("ARCHITECTURE_FORBIDDEN_TERM_IN_SOURCE", "architecture", "error", "conformance-manifest.json", "Legacy term-scanner diagnostic retained for report compatibility; the current structural scanner emits ARCHITECTURE_FORBIDDEN_SYMBOL_IN_SOURCE."),
        code("ARCHITECTURE_FORBIDDEN_SYMBOL_IN_SOURCE", "architecture", "error", "conformance-manifest.json", "Active Kotlin source contains a forbidden structural architecture symbol; comments and literal diagnostic text do not establish this violation."),
        code("CONFORMANCE_CHECK_FAILED", "conformance", "error", "conformance-manifest.json", "A required conformance check failed.")
    ).sortedBy { it.code }

    fun report(): StandardDiagnosticCatalogReport = StandardDiagnosticCatalogReport(codes = codes)

    fun markdown(): String = buildString {
        appendLine("# Flow Standard Diagnostic Codes")
        codes.groupBy { it.area }.toSortedMap().forEach { (area, areaCodes) ->
            appendLine()
            appendLine("## $area")
            areaCodes.forEach { code ->
                appendLine("- `${code.code}` (${code.severity}): ${code.description}")
            }
        }
    }

    private fun code(
        code: String,
        area: String,
        severity: String,
        usedBy: String,
        description: String
    ): StandardDiagnosticCode =
        StandardDiagnosticCode(code, area, severity, usedBy = listOf(usedBy), description = description)
}
