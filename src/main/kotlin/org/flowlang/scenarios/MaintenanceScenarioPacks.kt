// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import org.flowlang.ai.normalization.*
import org.flowlang.frontend.ai.InfrastructureGoal
import org.flowlang.frontend.ai.InfrastructureGoalReader
import org.flowlang.intent.*
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.standard.FlowStandardVersions


object KubernetesMaintenanceScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "kubernetes-maintenance",
        title = "Kubernetes Maintenance Scenario Pack",
        category = "operations",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Run Kubernetes maintenance with scope, dry-run, approval and verification guardrails.",
        triggers = listOf("kubernetes maintenance", "k8s maintenance", "cluster maintenance", "cordon", "drain", "rollout restart", "restart pods"),
        capabilities = listOf(StandardCapability.CLUSTER_MAINTENANCE, StandardCapability.APPROVE, StandardCapability.VALIDATE, StandardCapability.NOTIFY),
        requiredEntities = listOf("scope"),
        optionalEntities = listOf("operation", "namespace", "environment", "dry run", "notification channel"),
        risks = listOf("production workload disruption", "resource deletion", "cluster availability"),
        exampleRequests = listOf("Run Kubernetes maintenance in namespace payments, drain nodes with approval, dry-run first and verify pods are healthy.")
    )

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult =
        normalize(request, match, StandardEnvironmentSafetyPolicyNotes.policy())

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch, environmentPolicy: EnvironmentSafetyPolicy): ScenarioNormalizationResult {
        val text = request.userText
        val source = Evidence(request)
        val scope = kubernetesScopeEntity(source, request.context)
        // This template has one operation slot. Neither priority nor input order
        // can justify dropping one of several requested operations.
        val operations = source.clauses.flatten().filterNotNull().filter { it in maintenanceOperations }
        val operation = if (operations.isEmpty()) "maintenance" else operations.singleOrNull()
        val destination = environment(source, request.context, environmentPolicy)
        val prod = destination.sensitive
        val unresolvedEnvironment = destination.unresolved
        val destructive = operations.any { maintenanceOperations.getValue(it) }
        val wantsApproval = explicitApprovalRequested(request)
        val dryRun = dryRunControl(source)
        val wantsDryRun = dryRun == true
        val window = maintenanceWindowEntity(source)
        val notices = request.sourceDirectives().notifications
        val questions = mutableListOf<ClarificationQuestion>()
        if (operation == null) questions += requiredQuestion("multiple-maintenance-operations", "steps.maintenance.operation",
            "Which single operation should this template describe? Use explicit steps for multiple operations.")
        if (scope == null) questions += requiredQuestion("missing-kubernetes-scope", "entities.kubernetes.scope", "Which cluster, namespace or resource scope is affected?")
        if (destination.conflicting) questions += requiredQuestion("conflicting-maintenance-environment", "safety.environment", "Which of the conflicting maintenance environments is intended?")
        if (unresolvedEnvironment) questions += requiredQuestion("unclassified-maintenance-environment", "safety.environment", "Which environment and sensitivity apply to this maintenance?")
        if (dryRun == null) questions += requiredQuestion("unresolved-dry-run", "safety.dryRun", "Should dry-run be enabled or disabled? Resolve the conflicting or invalid control.")
        if (prod && window == null) questions += requiredQuestion("missing-maintenance-window", "safety.maintenance.window", "Which maintenance window authorizes this production maintenance?")
        if (!wantsDryRun && destructive) questions += recommendedQuestion("maintenance-dry-run", "safety.dryRun", "Should this maintenance run in dry-run mode before applying changes?")
        val systems = commonSystems(request, notify = notices.ordinary) + IntentSystem("standard", "standard", "semantic Kubernetes maintenance operations")
        val steps = mutableListOf<IntentStep>()
        if (wantsApproval) steps += IntentStep("approve-maintenance", StandardCapability.APPROVE, params = mapOf("message" to IntentString("Approve Kubernetes maintenance")))
        steps += IntentStep(
            "kubernetes-maintenance",
            StandardCapability.CLUSTER_MAINTENANCE,
            requires = if (wantsApproval) listOf("approve-maintenance") else emptyList(),
            params = mapOfNotNullValue(
                "scope" to scope?.let { IntentString(it) },
                "operation" to operation?.let { IntentString(it) },
                "dryRun" to IntentString(wantsDryRun.toString()),
                "window" to window?.let { IntentString(it) }
            )
        )
        steps += IntentStep("verify-maintenance", StandardCapability.VALIDATE, requires = listOf("kubernetes-maintenance"), params = mapOf("operation" to IntentString("verify-kubernetes-health")))
        if (notices.ordinary) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf("verify-maintenance"), params = mapOf("subject" to IntentString("Kubernetes maintenance status")))
        val policies = buildList {
            if (wantsApproval) add(IntentPolicy("kubernetes-maintenance-approval", IntentPolicyType.APPROVAL, if (prod) "environment == 'prod'" else "true", "Approval required before Kubernetes maintenance."))
            if (prod || destructive) add(IntentPolicy("kubernetes-maintenance-dry-run", IntentPolicyType.SAFETY, "requiresDryRun", "Production or disruptive maintenance must run dry-run first."))
        }
        val risks = listOf(mediumRisk("kubernetes-disruption", "Kubernetes maintenance can disrupt running workloads.", "Use explicit scope, dry-run and health verification.", mitigated = operation != null && dryRun != null && !unresolvedEnvironment && !destination.conflicting && ((!prod && !destructive) || wantsDryRun)))
        return packResult(request, match, "kubernetes-maintenance-${scope ?: "unknown"}", text, environmentInputs(prod || unresolvedEnvironment || destination.conflicting, destination.inputContext(request.context)), systems, steps, policies, IntentFailurePolicy(notify = notices.onFailure), mapOfNotNull("scope" to scope, "operation" to operation, "window" to window, "scenario" to "kubernetes-maintenance"), questions = questions, risks = risks, explanation = listOf("Kubernetes maintenance scenario selected; environment classification uses the standard safety policy and never a substring production guess."))
    }

    private val maintenanceOperations = mapOf("drain" to true, "cordon" to false, "restart" to true, "delete" to true)

    private fun dryRunControl(source: Evidence): Boolean? {
        val assigned = source.bindings(setOf("dry-run", "dryrun")).associateBy { it.position }
        val controls = mutableSetOf<Boolean>()
        for (binding in assigned.values) {
            if (binding.denied) return null
            controls += binding.value?.toBooleanStrictOrNull() ?: return null
        }
        for (flag in Regex("""(?i)dry-run(?=[\s,;!?]|[.](?:\s|$)|$)""").findAll(source.text)) {
            val position = flag.range.first
            if (position in assigned) continue
            if (position in source.positions) controls += true
            if (position in source.negated) controls += false
        }
        if (source.any { words, i -> words[i] == "dry" && words.getOrNull(i + 1) == "run" }) controls += true
        return if (controls.isEmpty()) false else controls.singleOrNull()
    }
}

object ProvisionScenarioPack : BaseScenarioPack() {
    private const val RESOURCE = "infrastructure"
    private const val ENGINE = "terraform"

    override fun accepts(request: AiIntentRequest, hint: InfrastructureGoal): Boolean =
        hint.clusterRole == "provision" && hint.cluster.equals(RESOURCE, true) && hint.implementation.equals(ENGINE, true) &&
            hint.following.isEmpty() && hint.orchestrationTarget == null && request.context.operationScope == null &&
            !InfrastructureGoalReader.hasScopeMarker(request.userText)


    override val definition = ScenarioPackDefinition(
        id = "provision",
        title = "Provisioning Scenario Pack",
        category = "infrastructure",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Provision infrastructure or platform resources with explicit safety review.",
        triggers = listOf("provision", ENGINE, RESOURCE, "create $RESOURCE"),
        capabilities = listOf(StandardCapability.PROVISION, StandardCapability.VALIDATE, StandardCapability.APPROVE, StandardCapability.NOTIFY),
        requiredEntities = listOf("resource or stack"),
        risks = listOf("infrastructure changes", "cost impact", "production blast radius"),
        exampleRequests = listOf("Provision infrastructure with terraform.")
    )
    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult {
        val text = request.userText
        val notices = request.sourceDirectives().notifications
        val terraform = request.sourceDirectives().affirmedPhrases(listOf(ENGINE)).isNotEmpty()
        val systems = commonSystems(request, includeSource = terraform, notify = notices.ordinary) + IntentSystem("standard", "standard", "semantic provisioning operations")
        val steps = mutableListOf<IntentStep>()
        steps += IntentStep("plan-provision", StandardCapability.PROVISION, params = mapOfNotNullValue("stack" to if (terraform) IntentString(ENGINE) else null, "mode" to IntentString("plan")))
        steps += IntentStep("approve-provision", StandardCapability.APPROVE, requires = listOf("plan-provision"), params = mapOf("message" to IntentString("Approve infrastructure provisioning")))
        steps += IntentStep("apply-provision", StandardCapability.PROVISION, requires = listOf("approve-provision"), params = mapOfNotNullValue("stack" to if (terraform) IntentString(ENGINE) else null, "mode" to IntentString("apply")))
        steps += IntentStep("validate", StandardCapability.VALIDATE, requires = listOf("apply-provision"), params = mapOf("operation" to IntentString("verify-provisioning")))
        if (notices.ordinary) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf("validate"), params = mapOf("subject" to IntentString("Provisioning status")))
        return packResult(request, match, "provision", text, emptyList(), systems, steps, policies = listOf(IntentPolicy("provision-approval", IntentPolicyType.APPROVAL, "true", "Approval required before provisioning changes.")), failure = IntentFailurePolicy(notify = notices.onFailure), entities = mapOf("scenario" to "provision"), risks = listOf(mediumRisk("infrastructure-impact", "Provisioning can change infrastructure and cost profile.", "Review target environment and generated plan before apply.", mitigated = true)), explanation = listOf("Provisioning scenario selected; request did not fall back to custom."))
    }
}

object CleanupScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "cleanup",
        title = "Cleanup Scenario Pack",
        category = "operations",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Clean old resources with explicit safety condition.",
        triggers = listOf("cleanup", "clean up", "delete old", "remove old", "prune"),
        capabilities = listOf(StandardCapability.CLEANUP, StandardCapability.VALIDATE, StandardCapability.NOTIFY),
        requiredEntities = listOf("cleanup resource"),
        risks = listOf("destructive cleanup", "retention policy mismatch"),
        exampleRequests = listOf("Cleanup old docker images.")
    )
    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult {
        val text = request.userText
        val source = Evidence(request)
        val (resource, retention) = cleanupSelection(source)
        val notices = request.sourceDirectives().notifications
        val systems = commonSystems(request, notify = notices.ordinary) + IntentSystem("standard", "standard", "semantic cleanup operations")
        val steps = mutableListOf<IntentStep>()
        steps += IntentStep("cleanup", StandardCapability.CLEANUP, params = mapOfNotNullValue("resource" to resource?.let { IntentString(it) }, "retention" to retention?.let { IntentString(it) }))
        steps += IntentStep("validate", StandardCapability.VALIDATE, requires = listOf("cleanup"), params = mapOf("operation" to IntentString("verify-cleanup")))
        if (notices.ordinary) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf("validate"), params = mapOf("subject" to IntentString("Cleanup status")))
        val questions = buildList {
            if (resource == null) add(requiredQuestion("missing-cleanup-resource", "entities.cleanup.resource", "Which resources should be cleaned up?"))
            if (retention == null) add(requiredQuestion("missing-cleanup-retention", "safety.cleanup.retention", "What positive age or retention limit, in hours or days, applies to this cleanup?"))
        }
        val policies = if (retention == null) {
            listOf(IntentPolicy("cleanup-retention-required", IntentPolicyType.SAFETY, "requiresClarification", "Cleanup requires an explicit positive retention limit."))
        } else {
            listOf(IntentPolicy("cleanup-retention", IntentPolicyType.SAFETY, "retention:$retention", "Cleanup limited by retention rule."))
        }
        return packResult(request, match, "cleanup", text, emptyList(), systems, steps, policies = policies, failure = IntentFailurePolicy(notify = notices.onFailure), entities = mapOfNotNull("resource" to resource, "retention" to retention, "scenario" to "cleanup"), questions = questions, risks = listOf(mediumRisk("destructive-cleanup", "Cleanup may remove resources permanently.", "Require a positive retention limit.", mitigated = retention != null)), explanation = listOf("Cleanup scenario selected; destructive cleanup is blocked until a positive retention limit is supplied."))
    }

    /** The subject and its complete age bound must form one local instruction. */
    private fun cleanupSelection(source: Evidence): Pair<String?, String?> {
        val boundaries = retentionRoles + setOf("and", "or", "with", "if", "only", "only-if", "without",
            "for", "when", "unless", "provided", "before", "after", "until", "except", "subject")
        return source.first { words, i ->
            var start = when (words[i]) {
                "cleanup", "prune" -> i + 1
                "clean" -> if (words.getOrNull(i + 1) == "up") i + 2 else return@first null
                "remove", "delete" -> if (words.getOrNull(i + 1) == "old") i + 2 else return@first null
                else -> return@first null
            }
            if (words.getOrNull(start) in articles) start++
            if (words.getOrNull(start) == "old") start++
            val subject = words.subList(start, words.size).takeWhile { it != null && it !in boundaries }
            val resource = cleanEntityPhrase(subject.joinToString(" "))
            var role = start + subject.size
            if (words.getOrNull(role) in setOf("with", "and")) role++
            val complete = source.clauses.size == 1 && (i == 0 || i == 1 && words.first() == "please")
            resource to if (complete && resource != null) retentionAt(words, role) else null
        } ?: (null to null)
    }
}

object IncidentRunbookScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "incident-runbook",
        title = "Incident Runbook Scenario Pack",
        category = "operations",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Normalize incident response and operational runbook requests.",
        triggers = listOf("incident", "runbook", "remediation", "restart", "diagnose", "outage"),
        capabilities = listOf(StandardCapability.RUNBOOK, StandardCapability.INCIDENT, StandardCapability.NOTIFY, StandardCapability.VALIDATE),
        requiredEntities = listOf("incident or runbook goal"),
        optionalEntities = listOf("affected service", "severity", "notification channel"),
        risks = listOf("operational impact", "manual decision required"),
        exampleRequests = listOf("Run incident runbook for api outage, collect diagnostics, notify the team and verify recovery.")
    )
    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult {
        val text = request.userText
        val notices = request.sourceDirectives().notifications
        val systems = commonSystems(request, notify = notices.ordinary) + IntentSystem("standard", "standard", "semantic runbook operations")
        val steps = mutableListOf(
            IntentStep("runbook", StandardCapability.RUNBOOK, params = mapOf("description" to IntentString(text))),
            IntentStep("verify", StandardCapability.VALIDATE, requires = listOf("runbook"), params = mapOf("operation" to IntentString("verify-recovery")))
        )
        if (notices.ordinary) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf("verify"), params = mapOf("subject" to IntentString("Incident runbook status")))
        return packResult(request, match, "incident-runbook", text, emptyList(), systems, steps, failure = IntentFailurePolicy(notify = notices.onFailure), entities = mapOf("scenario" to "incident-runbook"), risks = listOf(mediumRisk("human-review", "Incident runbooks may require human confirmation depending on severity.")), explanation = listOf("Incident runbook scenario synthesized runbook, verify and notification steps."))
    }
}

object CustomScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "custom",
        title = "Custom Scenario Pack",
        category = "extension",
        maturity = "draft",
        description = "Fallback pack for requests outside the current standard catalog.",
        triggers = emptyList(),
        capabilities = listOf(StandardCapability.CUSTOM),
        requiredEntities = listOf("human review"),
        exampleRequests = listOf("Perform an organization-specific automation not covered by standard packs.")
    )
    override fun match(request: AiIntentRequest): ScenarioPackMatch = ScenarioPackMatch("custom", 0.35, emptyList())
    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult = packResult(
        request, match, "custom-flow", request.userText,
        emptyList(), listOf(IntentSystem("standard", "standard", "custom semantic operation")),
        listOf(IntentStep("custom", StandardCapability.CUSTOM, description = "Custom normalized intent. Requires human review before production use.")),
        questions = listOf(recommendedQuestion("custom-needs-review", "intent.custom", "This request is not covered by a standard scenario pack. Which standard capability or module should be used?")),
        explanation = listOf("Custom scenario selected because no standard scenario pack matched strongly.")
    )
}

fun normalizeText(text: String): String = text.lowercase()

internal fun mapOfNotNull(vararg pairs: Pair<String, String?>): Map<String, String> =
    pairs.mapNotNull { (k, v) -> v?.takeIf { it.isNotBlank() }?.let { k to it } }.toMap()
