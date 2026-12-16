// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.generators.manifest

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue
import org.flowlang.effects.CanonicalIntentEffectAuthority.PlanOperands
import org.flowlang.effects.RecoveryEndpoint
import org.flowlang.effects.RecoveryEndpointKind
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.FlowIntentExpressionParser
import org.flowlang.intent.*
import org.flowlang.modules.FlowModule
import org.flowlang.modules.ModuleActionContract
import org.flowlang.modules.ModuleCatalogIndex
import org.flowlang.modules.SystemTypeContract
import org.flowlang.planner.FlowPlanner
import org.flowlang.planner.TaskNode

class AuthoredRecoveryOperandTests {
    @Test fun materializationChecksAuthoredEffectAndConcreteParameterIndependently() {
        val expression = "slot  ==   \"-archive\""
        val backup = IntentStep("backup", StandardCapability.BACKUP, params = mapOf(
            "subject" to IntentString("state"), "destination" to IntentExpression(expression)))
        val intent = IntentDocument(name = "recovery", inputs = listOf(IntentInput("slot")), workflows = listOf(
            IntentWorkflow("main", IntentWorkflowKind.BACKUP, steps = listOf(backup))))
        val standard = FlowModule("standard", "1.0",
            systemTypes = mapOf("standard" to SystemTypeContract("standard")),
            actions = mapOf("execute" to ModuleActionContract("execute", targetTypes = setOf("standard"),
                additionalParams = true)))
        val modules = ModuleCatalogIndex.fromModules(listOf(standard))
        val plan = FlowPlanner(modules).plan(FrontendCompilerComposition.intentPlanner(modules).plan(intent))
        val task = plan.tasks.single()
        val operands = PlanOperands(intent, FlowIntentExpressionParser)
        val recovery = requireNotNull(task.effectModel.single { it.recovery != null }.recovery)
        assertEquals("expr:$expression", recovery.target?.identity)
        assertEquals("slot == \"-archive\"", task.params["destination"])
        ExecutionPlanMaterializationValidator.requireValid(plan, modules, operands)

        fun rejected(changed: TaskNode) {
            val invalid = assertFailsWith<InvalidPlanningEvidenceException> {
                ExecutionPlanMaterializationValidator.requireValid(plan.copy(nodes = listOf(changed)), modules, operands)
            }
            assertTrue(invalid.issues.any { it.code == "planning.effect.evidence.invalid" })
        }

        rejected(task.copy(params = task.params + ("destination" to "\"different\"")))
        rejected(task.copy(effectModel = task.effectModel.map { effect ->
            if (effect.recovery == null) effect else effect.copy(recovery = recovery.copy(
                target = RecoveryEndpoint(RecoveryEndpointKind.BACKUP_DESTINATION, "expr:slot == \"-archive\"")))
        }))
    }
}
