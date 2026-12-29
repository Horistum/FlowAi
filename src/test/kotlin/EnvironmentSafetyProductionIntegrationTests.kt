// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.io.ByteArrayOutputStream
import java.io.PrintStream
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue
import org.flowlang.cli.honest.runCli
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.IntentEnvironmentDecisions
import org.flowlang.intent.IntentStep
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentWorkflow
import org.flowlang.intent.IntentWorkflowKind
import org.flowlang.intent.StandardCapability
import org.flowlang.modules.Effects
import org.flowlang.modules.FlowModule
import org.flowlang.modules.ModuleActionContract
import org.flowlang.modules.ModuleCatalogIndex
import org.flowlang.modules.SchemaField
import org.flowlang.modules.SchemaType
import org.flowlang.modules.SystemTypeContract
import org.flowlang.parser.FlowParser
import org.flowlang.planner.ConditionNode
import org.flowlang.planner.TaskNode
import org.flowlang.safety.EnvironmentParameterEvidence
import org.flowlang.safety.EnvironmentSensitivity
import org.flowlang.safety.EnvironmentValueKind
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class EnvironmentSafetyProductionIntegrationTests {
    @Test
    fun standardPolicyPrioritizesSensitiveThenUnknownThenNonSensitive() {
        val policy = StandardEnvironmentSafetyPolicyNotes.policy()
        val evidence = policy.classify(
            listOf(
                EnvironmentParameterEvidence("namespace", EnvironmentValueKind.LITERAL, literalValue = "dev"),
                EnvironmentParameterEvidence("cluster", EnvironmentValueKind.REFERENCE, referencePath = listOf("targetCluster")),
                EnvironmentParameterEvidence("environment", EnvironmentValueKind.LITERAL, literalValue = "prod")
            )
        )
        assertEquals(EnvironmentSensitivity.SENSITIVE, evidence.sensitivity)
        assertEquals("environment.sensitive.production-like", evidence.ruleId)
    }

    @Test
    fun destinationClassificationCannotHideStrongerEvidenceOrInventItFromARunner() {
        val policy = StandardEnvironmentSafetyPolicyNotes.policy()
        fun classify(destination: String, namespace: String) = policy.classify(
            mapOf("workloadEnvironment" to destination, "namespace" to namespace))
        assertEquals(EnvironmentSensitivity.SENSITIVE, classify("PRODUCTION", "qa").sensitivity)
        assertEquals(EnvironmentSensitivity.SENSITIVE, classify("qa", "live").sensitivity)
        assertEquals(EnvironmentSensitivity.SENSITIVE, classify("prod", "unclassified").sensitivity)
        assertEquals(EnvironmentSensitivity.UNKNOWN, classify("qa", "unclassified").sensitivity)
        assertEquals(EnvironmentSensitivity.NON_SENSITIVE, classify("Lab", "qa").sensitivity)
        for (parameters in listOf(mapOf("workloadEnvironment" to "Lab"), mapOf("executionEnvironment" to "prod"))) {
            val evidence = policy.classify(parameters)
            assertFalse(evidence.evidenceAvailable)
            assertEquals(EnvironmentSensitivity.UNKNOWN, evidence.sensitivity)
        }
    }

    @Test
    fun destinationApprovalIsRequiredAtBothIntentAndFlowBoundaries() {
        val step = IntentStep("delivery", StandardCapability.DEPLOY, params = mapOf(
            "workloadEnvironment" to IntentString("production"), "namespace" to IntentString("qa")))
        val intent = IntentDocument(name = "workload", workflows = listOf(
            IntentWorkflow("main", IntentWorkflowKind.CUSTOM, listOf(step))))
        val decisions = IntentEnvironmentDecisions.assess(intent, StandardEnvironmentSafetyPolicyNotes.policy())
        assertTrue(decisions.missing.single().blocksLowering)
        fun validate(destination: String, approval: String = "") = FrontendCompilerComposition.flowValidator().validate(parse(
            """
            version "1.0"
            use module "helm" version "1.0"
            flow "workload" {
              input { site: text required }
              systems { system "installer" { type: helm } }
              steps {
                $approval
                helm.upgrade installer {
                  chart: "charts/payments"
                  release: "Glacier"
                  namespace: "qa"
                  workloadEnvironment: $destination
                  executionEnvironment: "prod"
                }
              }
            }
            """
        ))
        assertTrue(validate("\"production\"").issues.any { it.code == "ENVIRONMENT_APPROVAL_REQUIRED" })
        assertTrue(validate("site").issues.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" })
        assertTrue(validate("\"production\"", """approve manual { message: "Proceed" }""").valid)
        assertTrue(validate("\"AKS cluster named Alpine-9\"").valid)
    }

    private val catalog = run {
        val text = SchemaField(SchemaType.TEXT)
        val system = SystemTypeContract("console", mapOf("namespace" to text, "workloadEnvironment" to text))
        val action = ModuleActionContract("publish", targetTypes = setOf(system.name), input = mapOf("namespace" to text),
            implementedCapabilities = setOf("DEPLOY"), effects = Effects(updates = listOf("release")))
        val module = FlowModule("orbit", "1.0", systemTypes = mapOf(system.name to system), actions = mapOf(action.name to action))
        ModuleCatalogIndex.fromModules(listOf(module))
    }

    private fun publish(config: String, params: String = "", before: String = ""): CompilationResult {
        val file = Files.createTempFile("flow-system-environment", ".flow").toFile()
        return try {
            file.writeText("""
                version "1.0"
                use module "orbit" version "1.0"
                flow "release" {
                  input { site: option ["dev", "prod"] required, environment: option ["dev", "prod"] required }
                  systems { system "location" { type: console, $config } }
                  steps {
                    $before
                    orbit.publish location { $params }
                  }
                }
            """.trimIndent())
            FlowSourceFrontend(FrontendCompilerComposition.compiler(catalog)).compile(file)
        } finally {
            file.delete()
        }
    }

    private fun assertRejected(result: CompilationResult, code: String) {
        val diagnostics = assertIs<CompilationResult.Rejected>(result).rejection.diagnostics
        assertTrue(diagnostics.any { it.code == code }, diagnostics.toString())
    }

    @Test
    fun safetyAndPlanningResolveTheSameSchemaBoundParameterOverrides() {
        val production = "namespace: \"prod\""
        val engineering = "namespace: \"qa\""
        assertRejected(publish(production), "ENVIRONMENT_APPROVAL_REQUIRED")
        assertRejected(publish(engineering, production), "ENVIRONMENT_APPROVAL_REQUIRED")
        assertRejected(publish("workloadEnvironment: \"live\"", engineering), "ENVIRONMENT_APPROVAL_REQUIRED")
        assertRejected(publish("namespace: \"customer-a\""), "ENVIRONMENT_CLASSIFICATION_UNKNOWN")

        val explicit = publish("$production, stage: \"live\"", engineering).requireAccepted()
        assertEquals(mapOf("namespace" to "\"qa\""), explicit.canonicalPlan.nodes.single().inputs)
        val gated = publish(production, before = """approve manual { message: "Proceed" }""").requireAccepted()
        val (gate, task) = gated.executionPlan.nodes
        assertEquals(listOf(gate.id), assertIs<TaskNode>(task).dependsOn)
        assertEquals("\"prod\"", task.inputs["namespace"])
    }

    @Test
    fun aConditionalApprovalMustCoverTheInheritedTargetDomain() {
        val gate = """if site == "prod" { approve manual { message: "Proceed" } }"""
        val plan = publish("namespace: site", before = gate).requireAccepted().executionPlan
        val guarded = assertIs<ConditionNode>(plan.nodes.first()).then.single()
        assertEquals(listOf(guarded.id), assertIs<TaskNode>(plan.nodes.last()).dependsOn)
        assertRejected(publish("namespace: environment", before = gate), "ENVIRONMENT_CLASSIFICATION_UNKNOWN")
        assertRejected(publish("namespace: site, workloadEnvironment: \"live\"", before = gate), "ENVIRONMENT_APPROVAL_REQUIRED")
        assertRejected(publish("namespace: \"production\"", before = gate), "ENVIRONMENT_APPROVAL_REQUIRED")
        assertRejected(publish("namespace: site", "safety: onlyIf environment == \"dev\""), "ENVIRONMENT_CLASSIFICATION_UNKNOWN")
    }

    @Test
    fun boundIntentCannotHideAProductionDestinationInSystemConfiguration() {
        val source = """
            intentVersion: "2.0"
            kind: FlowIntentDocument
            name: dispatch
            systems: [{name: location, type: console, config: {namespace: prod}}]
            workflows:
              - name: delivery
                kind: DEPLOY
                steps:
                  - id: publish
                    capability: DEPLOY
                    uses: orbit.publish
                    params: {system: location}
        """.trimIndent()
        val frontend = IntentYamlFrontend(FrontendCompilerComposition.compiler(catalog))
        assertRejected(frontend.compileText(source), "ENVIRONMENT_APPROVAL_REQUIRED")
        val plan = frontend.compileText(source.replace("namespace: prod", "namespace: qa")).requireAccepted().canonicalPlan
        assertEquals("\"qa\"", plan.nodes.single().inputs["namespace"])
    }

    @Test
    fun flowValidatorIncludesSensitiveEnvironmentSafetyByDefault() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = "\"prod\"")))
        assertFalse(report.valid)
        assertTrue(report.issues.any { it.code == "ENVIRONMENT_APPROVAL_REQUIRED" }, report.issues.toString())
    }

    @Test
    fun approvedSensitiveLiteralPassesEnvironmentBoundary() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = "\"production\"", approval = true)))
        assertTrue(report.issues.none { it.code.startsWith("ENVIRONMENT_") }, report.issues.toString())
    }

    @Test
    fun knownEngineeringLiteralPassesEnvironmentBoundary() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = "\"qa\"")))
        assertTrue(report.issues.none { it.code.startsWith("ENVIRONMENT_") }, report.issues.toString())
    }

    @Test
    fun unclassifiedLiteralFailsClosedButIsNotInventedAsProduction() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = null, environment = "\"customer-a\"")))
        assertFalse(report.valid)
        assertTrue(report.issues.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" }, report.issues.toString())
        assertTrue(report.issues.none { it.code == "ENVIRONMENT_APPROVAL_REQUIRED" }, report.issues.toString())
    }

    @Test
    fun referenceRemainsReferenceAndFailsClosed() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = "environment", input = true)))
        val issue = report.issues.single { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" }
        assertTrue(issue.message.contains("runtime reference 'environment'"), issue.message)
        assertFalse(issue.message.contains("namespace=environment"), issue.message)
    }

    @Test
    fun unrelatedProductionTextIsNotEnvironmentEvidence() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(deploy(namespace = null, app = "\"production\"")))
        assertTrue(report.issues.none { it.code.startsWith("ENVIRONMENT_") }, report.issues.toString())
    }

    @Test
    fun sensitiveEnvironmentConditionalApprovalGuardsDynamicEnvironment() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(
            """
            version "1.0"
            use module "kubernetes" version "1.0"
            flow "conditional environment approval" {
              input { environment: option ["dev", "prod"] required }
              systems { system "k8s" { type: kubernetes } }
              steps {
                if environment == "prod" {
                  approve manual { message: "Production approval" }
                }
                kubernetes.deploy k8s {
                  app: "demo"
                  namespace: environment
                  image: "demo:1"
                }
              }
            }
            """
        ))
        assertTrue(report.issues.none { it.code.startsWith("ENVIRONMENT_") }, report.issues.toString())
    }

    @Test
    fun unrelatedConditionalApprovalDoesNotAuthorizeDynamicEnvironment() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(
            """
            version "1.0"
            use module "kubernetes" version "1.0"
            flow "unrelated approval" {
              input {
                environment: text required
                allow: boolean required
              }
              systems { system "k8s" { type: kubernetes } }
              steps {
                if allow == true {
                  approve manual { message: "Unrelated approval" }
                }
                kubernetes.deploy k8s {
                  app: "demo"
                  namespace: environment
                  image: "demo:1"
                }
              }
            }
            """
        ))
        assertTrue(report.issues.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" }, report.issues.toString())
    }

    @Test
    fun finiteOnlyIfGuardProvesDestructiveWorkIsNonSensitive() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(
            """
            version "1.0"
            use module "kubernetes" version "1.0"
            flow "finite non-sensitive cleanup" {
              input { environment: option ["dev", "test", "prod"] required }
              systems { system "k8s" { type: kubernetes } }
              steps {
                kubernetes.delete k8s {
                  resource: "namespace"
                  name: "old"
                  safety: onlyIf environment != "prod"
                }
              }
            }
            """
        ))
        assertTrue(report.issues.none { it.code in setOf("SAFETY_REQUIRED", "APPROVAL_REQUIRED") }, report.issues.toString())
    }

    @Test
    fun onlyIfGuardDoesNotPassWhenFiniteDomainStillContainsSensitiveValues() {
        val report = FrontendCompilerComposition.flowValidator().validate(parse(
            """
            version "1.0"
            use module "kubernetes" version "1.0"
            flow "unsafe finite cleanup" {
              input { environment: option ["dev", "test", "prod"] required }
              systems { system "k8s" { type: kubernetes } }
              steps {
                kubernetes.delete k8s {
                  resource: "namespace"
                  name: "old"
                  safety: onlyIf environment != "dev"
                }
              }
            }
            """
        ))
        assertTrue(report.issues.any { it.code == "APPROVAL_REQUIRED" }, report.issues.toString())
    }

    @Test
    fun conditionalApprovalTextDoesNotCountAsUnconditionalApproval() {
        val source = deploy(namespace = "\"prod\"")
            .replace("image: \"demo:1\"", "image: \"demo:1\"\n          safety: onlyIf allow == true")
            .replace("flow \"environment safety\" {", "flow \"environment safety\" {\n      input { allow: boolean required }")
        val report = FrontendCompilerComposition.flowValidator().validate(parse(source))
        assertTrue(report.issues.any { it.code == "ENVIRONMENT_APPROVAL_REQUIRED" }, report.issues.toString())
    }

    @Test
    fun cliBlocksUnsafeFlowBeforeExecutionPlanOutput() {
        val file = Files.createTempFile("flow-unsafe-environment", ".flow").toFile()
        file.writeText(deploy(namespace = "environment", input = true))
        val originalOut = System.out
        val output = ByteArrayOutputStream()
        try {
            System.setOut(PrintStream(output))
            val status = runCli(arrayOf("flow", file.absolutePath))
            assertEquals(2, status)
        } finally {
            System.setOut(originalOut)
            file.delete()
        }
        val text = output.toString()
        assertTrue(text.contains("ENVIRONMENT_CLASSIFICATION_UNKNOWN"), text)
        assertTrue(text.contains("CLI DIAGNOSTIC FAILURE"), text)
        assertFalse(text.contains("EXECUTION PLAN JSON"), text)
        assertFalse(text.contains("Exception in thread"), text)
    }

    private fun parse(source: String) = FlowParser().parse(source.trimIndent())

    private fun deploy(
        namespace: String?,
        app: String = "\"demo\"",
        approval: Boolean = false,
        input: Boolean = false,
        environment: String? = null
    ): String {
        val inputBlock = if (input) "input { environment: text required }" else ""
        val namespaceLine = namespace?.let { "namespace: $it" }.orEmpty()
        val environmentLine = environment?.let { "environment: $it" }.orEmpty()
        val approvalLine = if (approval) "approve manual { message: \"Approve target\" }" else ""
        return """
            version "1.0"
            use module "kubernetes" version "1.0"
            flow "environment safety" {
              $inputBlock
              systems {
                system "k8s" { type: kubernetes }
              }
              steps {
                $approvalLine
                kubernetes.deploy k8s {
                  app: $app
                  $namespaceLine
                  $environmentLine
                  image: "demo:1"
                }
              }
            }
        """
    }
}
