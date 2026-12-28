// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import org.flowlang.ai.normalization.*
import org.flowlang.intent.*
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.standard.FlowStandardVersions
import org.flowlang.standard.StandardIntentCatalog


object DeploymentScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "deployment",
        title = "Deployment Scenario Pack",
        category = "delivery",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Build, deploy, verify and optionally roll back an application across targets.",
        triggers = listOf("deploy", "deployment"),
        capabilities = listOf(StandardCapability.CHECKOUT, StandardCapability.TEST, StandardCapability.BUILD_IMAGE, StandardCapability.APPROVE, StandardCapability.DEPLOY, StandardCapability.VERIFY, StandardCapability.ROLLBACK, StandardCapability.NOTIFY),
        requiredEntities = listOf("application"),
        optionalEntities = listOf("repository", "environment", "target", "notification channel"),
        risks = listOf("production deployment", "missing approval", "rollback strategy"),
        exampleRequests = listOf("Deploy application billing-api to Kubernetes. Require approval in production. Verify health after deploy and rollback on failure.")
    )

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult =
        normalize(request, match, StandardEnvironmentSafetyPolicyNotes.policy())

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch, environmentPolicy: EnvironmentSafetyPolicy): ScenarioNormalizationResult {
        val text = request.userText
        val source = Evidence(text)
        val app = applicationEntity(source, request.context)
        val destination = environment(source, request.context, environmentPolicy)
        val environment = destination.value
        val prod = destination.sensitive
        val approvalDenied = approvalExplicitlyDenied(text)
        val wantsApproval = explicitApprovalRequested(text)
        val requiresApprovalPolicy = prod && !wantsApproval
        val wantsRollback = rollbackRequested(text)
        val wantsNotify = notificationRequested(text)
        val name = app ?: "deployment"
        val questions = mutableListOf<ClarificationQuestion>()
        if (destination.conflicting) questions += requiredQuestion("conflicting-deployment-environment", "safety.environment", "Which of the conflicting deployment environments is intended?")
        if (destination.unresolved) questions += requiredQuestion("unclassified-deployment-environment", "safety.environment", "Which environment and sensitivity apply to this deployment?")
        if (app.isNullOrBlank()) questions += requiredQuestion("missing-application-name", "entities.application.name", "What is the application or service name?")
        if (app != null && environment == null && !wantsApproval && requestsHealthCheck(source)) {
            questions += requiredQuestion("missing-deployment-environment", "entities.environment", "Which environment should receive the deployment?")
        }
        if (wantsApproval && dependsOnApproval(source) && approvalOwnerEntity(source) == null) {
            questions += requiredQuestion("missing-approval-owner", "approval.owner", "Who owns or grants the approval?")
        }
        val risks = mutableListOf<IntentRisk>()
        if (requiresApprovalPolicy) {
            risks += highRisk(
                "prod-deploy-without-approval",
                if (approvalDenied) "Production deployment explicitly requested without approval." else "Production deployment detected without explicit approval.",
                "Require an approval step before production deployment."
            )
        }
        if (prod && wantsApproval) risks += mediumRisk("production-deployment", "Production deployment detected.", "Explicit approval policy was requested.", mitigated = true)
        val systems = commonSystems(text, request.context, includeSource = true, notify = wantsNotify).toMutableList()
        val modules = StandardIntentCatalog.byCapability.getValue(StandardCapability.DEPLOY).typicalModules
        val hints = source.operands(setOf("using", "use", "via", "through"), modules)
        if (hints.isNotEmpty()) {
            // A proposed system is visible in the draft. Only an explicit action and
            // reviewed configuration can bind it to a deployment.
            hints.singleOrNull()?.takeIf { it in modules }?.let {
                systems += IntentSystem("controller", it, "requested deployment controller")
            }
            questions += requiredQuestion("unresolved-deployment-binding", "steps.deploy.uses",
                "Which installed action and configured system should perform this deployment?")
        }
        val targets = source.operands(setOf("to", "on"), modules).filter { it in modules }
        if (targets.size > 1) questions += requiredQuestion("conflicting-deployment-targets", "steps.deploy.target",
            "Which of the named destinations should receive this deployment?")
        systems += IntentSystem("standard", "standard", "semantic deployment operations")
        val steps = sourceAcquisition(text).toMutableList()
        steps += IntentStep("test", StandardCapability.TEST, requires = steps.map { it.id })
        steps += IntentStep("build-image", StandardCapability.BUILD_IMAGE, requires = listOf("test"), params = mapOf("image" to IntentString("${sanitize(name)}:\${version}")))
        if (wantsApproval) steps += IntentStep("approve-prod", StandardCapability.APPROVE, requires = listOf("build-image"), params = mapOf("message" to IntentString("Approve deployment of ${app ?: name}")))
        val dep = if (wantsApproval) "approve-prod" else "build-image"
        val deployParams = buildMap<String, IntentValue> {
            app?.let { put("subject", IntentString(it)) }
            targets.singleOrNull()?.let { put("target", IntentString(it)) }
            environment?.let { put("environment", IntentString(it)) }
        }
        steps += IntentStep("deploy", StandardCapability.DEPLOY, requires = listOf(dep), params = deployParams)
        steps += IntentStep("verify", StandardCapability.VERIFY, requires = listOf("deploy"),
            params = mapOfNotNullValue("resource" to app?.let(::IntentString)))
        if (wantsRollback) steps += IntentStep("rollback", StandardCapability.ROLLBACK, requires = listOf("verify"), params = mapOf("reason" to IntentString("onFailure")))
        if (wantsNotify) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf(if (wantsRollback) "rollback" else "verify"), params = mapOf("subject" to IntentString("Deployment status: ${app ?: name}")))
        val policies = buildList {
            if (wantsApproval) add(IntentPolicy("production-approval", IntentPolicyType.APPROVAL, "true", "Approval required before deployment."))
            if (requiresApprovalPolicy) add(IntentPolicy("production-approval-required", IntentPolicyType.SAFETY, "requiresApproval", "Production deployment requires explicit approval; the normalizer must not synthesize one."))
        }
        return packResult(
            request,
            match,
            name,
            text,
            environmentInputs(prod || wantsApproval || destination.unresolved || destination.conflicting, destination.inputContext(request.context)) + IntentInput("version", "text", required = true),
            systems,
            steps,
            policies,
            IntentFailurePolicy(notify = wantsNotify, rollback = wantsRollback),
            mapOfNotNull("application" to app, "environment" to environment,
                "implementation" to hints.singleOrNull(), "scenario" to "deployment"),
            assumptionsForMissingRepo(text, request.context),
            questions,
            risks,
            listOf("Deployment scenario synthesized build/test/image/deploy/verify flow without auto-approving production risk.")
        )
    }

    /** Keep unfamiliar operands for clarification. Catalog membership only suggests a spelling. */
    private fun Evidence.operands(introducers: Set<String>, modules: List<String>): Set<String> {
        val joins = setOf("and", "or")
        return buildSet {
            for (words in clauses) {
                var deployment = false
                for (i in words.indices) {
                    if (words[i] in definition.triggers) deployment = true
                    if (words[i] in joins) deployment = false
                    if (words[i] !in introducers || !deployment && i != 0) continue
                    if (words.getOrNull(i - 1) in applicationLabels) continue
                    var index = i + 1
                    while (index < words.size) {
                        val first = words[index] ?: break
                        var spelling = first
                        var end = index + 1
                        while (end < words.size && words[end] != null && words[end] !in joins &&
                            modules.any { it.startsWith(spelling + words[end]) }) {
                            spelling += words[end++]
                        }
                        val operand = spelling.takeIf { it in modules } ?: first
                        if (words[index - 1] == "and" && operand !in modules) break
                        add(operand)
                        if (first in modules) add(first)
                        index = end
                        if (words.getOrNull(index) !in joins) break
                        index++
                    }
                }
            }
        }
    }

    private fun requestsHealthCheck(source: Evidence): Boolean {
        val checks = setOf("verification", "validation", "check", "checks", "verify", "validate")
        val modifiers = articles + applicationLabels
        return source.any { words, i ->
            if (words[i] != "health") return@any false
            var verb = i - 1
            if (words.getOrNull(verb) in modifiers) verb--
            if (words.getOrNull(verb) in articles) verb--
            words.getOrNull(verb) in checks || words.getOrNull(i + 1) in checks
        }
    }

    private fun dependsOnApproval(source: Evidence): Boolean {
        val temporal = setOf("after", "following", "once")
        val qualifiers = setOf("manual", "human", "explicit")
        val decisions = setOf("approval", "approved")
        return source.any { words, i ->
            if (words[i] !in temporal) return@any false
            var decision = i + 1
            if (words.getOrNull(decision) in articles) decision++
            if (words.getOrNull(decision) in qualifiers) decision++
            words.getOrNull(decision) in decisions
        }
    }
}

object RollbackScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "rollback",
        title = "Rollback Scenario Pack",
        category = "delivery",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Rollback an application or deployment and verify the result without synthesizing a new deployment.",
        triggers = listOf("rollback", "roll back", "previous version"),
        capabilities = listOf(StandardCapability.ROLLBACK, StandardCapability.VERIFY, StandardCapability.NOTIFY),
        requiredEntities = emptyList(),
        optionalEntities = listOf("application", "rollback target", "notification channel"),
        risks = listOf("service instability", "unknown rollback target"),
        exampleRequests = listOf("Rollback application checkout-api to the previous version and verify health afterwards.")
    )

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult {
        val text = request.userText
        val source = Evidence(text)
        val app = applicationEntity(source, request.context)
        val rollbackTarget = rollbackTargetEntity(source)
        val wantsNotify = notificationRequested(text)
        val systems = commonSystems(text, request.context, notify = wantsNotify) + IntentSystem("standard", "standard", "semantic rollback operations")
        val target = rollbackTarget ?: "previous-version"
        val displayName = app ?: target
        val steps = mutableListOf<IntentStep>()
        steps += IntentStep(
            "rollback",
            StandardCapability.ROLLBACK,
            params = mapOfNotNullValue(
                "application" to app?.let { IntentString(it) },
                "target" to IntentString(target),
                "reason" to IntentString("rollback-request")
            )
        )
        steps += IntentStep(
            "verify",
            StandardCapability.VERIFY,
            requires = listOf("rollback"),
            params = mapOf("resource" to IntentString(displayName))
        )
        if (wantsNotify) steps += IntentStep("notify", StandardCapability.NOTIFY, requires = listOf("verify"), params = mapOf("subject" to IntentString("Rollback status: $displayName")))
        val questions = if (app == null) {
            listOf(recommendedQuestion("rollback-application-review", "entities.application.name", "Which application should be associated with this rollback before production execution?"))
        } else {
            emptyList()
        }
        return packResult(
            request,
            match,
            "rollback-${sanitize(displayName)}",
            text,
            emptyList(),
            systems,
            steps,
            failure = IntentFailurePolicy(notify = wantsNotify),
            entities = mapOfNotNull("application" to app, "target" to target, "scenario" to "rollback"),
            questions = questions,
            risks = listOf(mediumRisk("rollback-impact", "Rollback may affect currently running traffic.", "Verify health after rollback.", mitigated = true)),
            explanation = listOf("Rollback scenario selected; no new deployment was synthesized; missing application context remains a review question, not a lowering blocker.")
        )
    }

    private fun rollbackTargetEntity(source: Evidence): String? {
        val relations = setOf("last", "previous")
        val artifacts = setOf("release", "version", "deployment")
        return source.first { words, i ->
            val artifact = words[i]
            if (artifact !in artifacts) return@first null
            val qualifier = words.getOrNull(i - 1)
            if (qualifier in relations) return@first "$qualifier-$artifact"
            var verb = i - 2
            if (words.getOrNull(verb) in articles) verb--
            if (words.getOrNull(verb) == "rollback" ||
                (words.getOrNull(verb) == "back" && words.getOrNull(verb - 1) == "roll")
            ) cleanEntityCandidate(qualifier) else null
        } ?: source.entity(artifacts)
    }
}

object BuildTestScenarioPack : BaseScenarioPack() {
    override val definition = ScenarioPackDefinition(
        id = "build-test",
        title = "Build and Test Scenario Pack",
        category = "ci",
        maturity = FlowStandardVersions.FLOW_STANDARD_VERSION,
        description = "Checkout, build and test source code without deployment.",
        triggers = listOf("build", "test", "ci", "compile"),
        capabilities = listOf(StandardCapability.CHECKOUT, StandardCapability.BUILD, StandardCapability.TEST),
        optionalEntities = listOf("repository", "build command", "test command"),
        exampleRequests = listOf("Build and test the repo.")
    )

    override fun match(text: String, context: AiIntentContext): ScenarioPackMatch {
        if (Evidence(text).has("deploy", "deployment")) {
            return ScenarioPackMatch(definition.id, 0.0, emptyList())
        }
        return super.match(text, context)
    }

    override fun normalize(request: AiIntentRequest, match: ScenarioPackMatch): ScenarioNormalizationResult {
        val text = request.userText
        val systems = commonSystems(text, request.context, includeSource = true)
        val source = sourceAcquisition(text)
        val steps = source + listOf(
            IntentStep("build", StandardCapability.BUILD, requires = source.map { it.id }),
            IntentStep("test", StandardCapability.TEST, requires = listOf("build"))
        )
        return packResult(request, match, "build-test", text, emptyList(), systems, steps, assumptions = assumptionsForMissingRepo(text, request.context), entities = mapOf("scenario" to "build-test"), explanation = listOf("Build/test scenario selected; no deployment was synthesized."))
    }
}

