// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.nio.file.Files
import kotlin.test.*
import org.flowlang.ast.*
import org.flowlang.cli.honest.executeCli
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.generators.manifest.TargetInput
import org.flowlang.targets.builtin.TargetExpressionTranslator
import org.flowlang.tests.TargetExpressionTestEvidence
import org.flowlang.parser.ExpressionParser
import org.flowlang.planner.*

class CompilerSafetyBoundaryRegressionTests {
    private val compiler = FrontendCompilerComposition.compiler()

    private fun compileFlow(steps: String, inputs: String = ""): CompilationResult {
        val file = Files.createTempFile("flow-approval-boundary", ".flow").toFile()
        return try {
            file.writeText("""
                version "1.0"
                use module "kubernetes" version "1.0"
                flow "approval boundary" {
                  $inputs
                  systems { system "cluster" { type: kubernetes } }
                  steps { $steps }
                }
            """.trimIndent())
            FlowSourceFrontend(compiler).compile(file)
        } finally {
            file.delete()
        }
    }

    private val gate = """approve manual { message: "Proceed?" }"""
    private fun deploy(target: String) = """kubernetes.deploy cluster { app: "service", namespace: $target, image: "demo:1" }"""

    @Test fun unclassifiedDeploymentTargetRequiresReachableApproval() {
        val mutation = deploy("\"prod-eu\"")
        val rejection = assertIs<CompilationResult.Rejected>(compileFlow(mutation))
        assertTrue(rejection.rejection.diagnostics.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" })
        val plan = compileFlow("$gate\n$mutation").requireAccepted().executionPlan
        assertEquals(listOf(plan.nodes.first().id), (plan.nodes.last() as TaskNode).dependsOn)
    }

    @Test fun skippedApprovalCannotAuthorizeAFixedOrIndependentTarget() {
        val inputs = """input { environment: option ["dev", "prod"] required, other: option ["dev", "prod"] required }"""
        val guarded = """if environment == "prod" { $gate }"""
        for (target in listOf("\"prod\"", "other")) {
            val result = assertIs<CompilationResult.Rejected>(compileFlow("$guarded\n${deploy(target)}", inputs))
            assertTrue(result.rejection.diagnostics.any { "ENVIRONMENT_" in it.code })
        }
        val unrelatedOnlyIf = deploy("other").replace(" }", " safety: onlyIf environment == \"dev\" }")
        val unrelated = assertIs<CompilationResult.Rejected>(compileFlow(unrelatedOnlyIf, inputs))
        assertTrue(unrelated.rejection.diagnostics.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" })
        val openDomain = """input { environment: text required }"""
        assertIs<CompilationResult.Rejected>(compileFlow("$guarded\n${deploy("environment")}", openDomain))
        val unit = compileFlow("$guarded\n${deploy("environment")}", inputs).requireAccepted()
        val conditionalGate = (unit.executionPlan.nodes.first() as ConditionNode).then.single() as ApprovalNode
        assertEquals(listOf(conditionalGate.id), (unit.executionPlan.nodes.last() as TaskNode).dependsOn)
    }

    @Test fun reachableApprovalIsAnOrderingPrerequisiteInTheAuthorizedGraph() {
        val plan = compileFlow("$gate\n${deploy("\"prod\"")}").requireAccepted().executionPlan
        val gateId = (plan.nodes.first() as ApprovalNode).id
        val task = plan.nodes.last() as TaskNode
        assertEquals(listOf(gateId), task.dependsOn)
        assertTrue(plan.dependencyRelations.any { it.sourceNodeId == gateId && it.targetNodeId == task.id && it.kind == PlanDependencyKind.ORDERING })
    }

    @Test fun unboundProductionDeploymentIsRejectedBeforeProjection() {
        val source = """
            intentVersion: "2.0"
            kind: FlowIntentDocument
            name: deploy-review
            workflows:
              - name: delivery
                kind: DEPLOY
                steps:
                  - id: publish
                    capability: DEPLOY
                    params: {environment: prod}
        """.trimIndent()
        val frontend = IntentYamlFrontend(compiler)
        val rejection = assertIs<CompilationResult.Rejected>(frontend.compileText(source))
        assertTrue(rejection.rejection.diagnostics.any { "approval" in it.code })
        frontend.compileText(source.replace("environment: prod", "environment: dev")).requireAccepted()
    }

    @Test fun renderedGuardsPreserveTheirTruthTablesAndGraphIdentity() {
        fun evaluate(node: ExpressionNode, values: Map<String, Boolean>): Boolean = when (node) {
            is ReferenceNode -> values.getValue(node.path.single())
            is UnaryExpressionNode -> !evaluate(node.operand, values)
            is LogicalExpressionNode -> if (node.operator == "and") node.operands.all { evaluate(it, values) }
                else node.operands.any { evaluate(it, values) }
            else -> error("Unexpected guard $node")
        }
        val inputs = "input { a: boolean required, b: boolean required, c: boolean required }"
        val guards = listOf("(a or b) and c", "a or (b and c)", "not (a and b)")
        val digests = guards.map { source ->
            val unit = compileFlow("if $source { $gate }", inputs).requireAccepted()
            val condition = (unit.executionPlan.nodes.single() as ConditionNode).condition
            val symbols = listOf("a", "b", "c").map { TargetInput(it, type = "boolean") }
            val expressions = listOf(
                condition,
                TargetExpressionTranslator.groovy(condition, symbols, TargetExpressionTestEvidence.declaration("jenkins"))
                    .replace("params.", ""),
                TargetExpressionTranslator.github(condition, symbols, TargetExpressionTestEvidence.declaration("github-actions"))
                    .replace("inputs.", "")
            ).map { ExpressionParser.parseSource(it.replace("&&", " and ").replace("||", " or ").replace("!", "not ")) }
            for (mask in 0..7) {
                val values = listOf("a", "b", "c").mapIndexed { i, key -> key to (mask and (1 shl i) != 0) }.toMap()
                expressions.forEach { actual ->
                    assertEquals(evaluate(ExpressionParser.parseSource(source), values), evaluate(actual, values), "$source $values")
                }
            }
            unit.graphDigest
        }
        assertEquals(guards.size, digests.distinct().size)
    }

    @Test fun conditionalCheckoutExportsAnExecutableArtifactWithItsScopedCapabilities() {
        val folder = Files.createTempDirectory("conditional-checkout").toFile()
        try {
            val source = folder.resolve("conditional.yaml")
            source.writeText("""
                intentVersion: "3.0"
                kind: FlowIntentDocument
                name: conditional-checkout
                inputs:
                  - {name: a, type: boolean, required: true}
                  - {name: b, type: boolean, required: true}
                  - {name: c, type: boolean, required: true}
                systems: [{name: source, type: git}]
                workflows:
                  - name: main
                    kind: BUILD
                    body:
                      - kind: branch
                        id: choose
                        when: "expr:(a or b) and c"
                        then:
                          - kind: operation
                            id: checkout
                            capability: CHECKOUT
                            uses: git.checkout
                            params: {system: source, url: "https://github.com/octocat/Hello-World.git", branch: main}
            """.trimIndent())
            for (target in listOf("jenkins", "github-actions")) {
                val out = folder.resolve(target)
                val result = executeCli(arrayOf("intent", source.path, "--target", target, "--render", "--out", out.path))
                assertEquals(0, result.exitCode, result.toString())
                val outcome = org.flowlang.cli.Json.mapper.readTree(out.resolve("cli-target-outcome.json"))
                assertEquals("EXECUTABLE", outcome.path("outcome").asText())
                val receipt = org.flowlang.cli.Json.mapper.readTree(out.resolve("target-artifact-evidence.json"))
                val artifact = out.resolve(receipt.path("artifactFileName").asText()).readText()
                val prefix = if (target == "jenkins") "params." else "inputs."
                assertTrue("(${prefix}a || ${prefix}b) && ${prefix}c" in artifact, artifact)
            }
        } finally {
            folder.deleteRecursively()
        }
    }

    @Test fun intentApprovalTextStaysOnItsCommentLineAndInTheInputArgument() {
        val folder = Files.createTempDirectory("approval-render").toFile()
        try {
            for (viaPolicy in listOf(false, true)) {
                val message = """"first\rsecond\nthird\u2028last""""
                val source = folder.resolve("approval.yaml")
                val stepParam = if (viaPolicy) "" else "        params: {message: $message}"
                val policy = if (viaPolicy) "policies:\n  - name: manual\n    type: APPROVAL\n    message: $message\n" else ""
                source.writeText("intentVersion: \"2.0\"\nkind: FlowIntentDocument\nname: text-boundary\nworkflows:\n" +
                    "  - name: delivery\n    kind: DEPLOY\n    steps:\n      - id: approval\n        capability: APPROVE\n$stepParam\n$policy")
                val out = folder.resolve("out-$viaPolicy")
                val result = executeCli(arrayOf("intent", source.path, "--target", "jenkins", "--render", "--out", out.path))
                assertEquals(0, result.exitCode)
                val code = out.resolve("Jenkinsfile").readText()
                val comment = code.lineSequence().single { "// Flow param message:" in it }
                assertTrue("first" in comment && "last" in comment, comment)
                assertFalse('\r' in code || '\u2028' in code, code)
                assertTrue(code.lineSequence().single { "input message:" in it }.contains("first\\rsecond\\nthird\\u2028last"), code)
            }
        } finally {
            folder.deleteRecursively()
        }
    }

    @Test fun expressionRoundTripDistinguishesLiteralInterpolationFromAnInput() {
        val literal = StringLiteralNode(value = "C:\\new\\tools \${x}")
        assertEquals(literal.value, ExpressionRenderer.approvalDisplayText(ExpressionRenderer.approvalMessage(literal)))
        assertEquals(literal, ExpressionParser.parseSource(ExpressionRenderer.render(literal)))
        assertIs<TemplateStringNode>(ExpressionParser.parseSource("\"\${x}\""))
        assertFailsWith<IllegalArgumentException> { ExpressionParser.parseSource("secret(\"one\", \"two\")") }
        assertFailsWith<IllegalArgumentException> { ExpressionParser.parseSource("9007199254740993") }
        assertEquals("9007199254740994", ExpressionRenderer.render(ExpressionParser.parseSource("9007199254740994")))
    }
}
