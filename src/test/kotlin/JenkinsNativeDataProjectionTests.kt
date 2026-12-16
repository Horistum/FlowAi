// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.io.File
import kotlin.test.*
import org.flowlang.adapters.yaml.TargetRegistryYamlLoader
import org.flowlang.compiler.requireAccepted
import org.flowlang.distribution.reference.ReferenceTargetProjections
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.generators.manifest.*
import org.flowlang.materialization.TargetMaterializationRequest
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class JenkinsNativeDataProjectionTests {
    private val modules by lazy { ModuleRegistry.fromDirectory(File("modules")) }
    private val targets by lazy { TargetRegistryYamlLoader.loadDirectory(File("targets")) }
    private val pipeline by lazy { ReferenceTargetProjections.pipeline(targets, modules = modules) }
    private val provider get() = ReferenceTargetProjections.registry.requireProvider("jenkins")
    private fun manifest(body: String): TargetManifest {
        val file = kotlin.io.path.createTempFile(suffix = ".flow").toFile()
        try {
            file.writeText("""
                version "1.0"
                use module "helm" version "1.0"
                use module "jenkins" version "1.0"
                flow "native-data" {
                  systems { system "renderer" { type: helm } system "controller" { type: jenkins } }
                  steps { $body }
                }
            """.trimIndent())
            val compiled = FlowSourceFrontend(FrontendCompilerComposition.compiler(modules,
                StandardEnvironmentSafetyPolicyNotes.policy(File(".")))).compile(file).requireAccepted()
            return pipeline.generate(TargetMaterializationRequest.fromCompilation(compiled,
                testTargetSelection("jenkins", targets), strict = true))
        } finally { file.delete() }
    }
    private val render = """helm.template renderer { chart: "charts/service" values: "env/test.yaml" } -> rendered"""
    private val test = """jenkins.test controller { suite: "regression" target: rendered.text }"""

    @Test fun testConsumesActualRenderedTextAndPropagatesDownstreamFailure() {
        val text = provider.render(manifest("$render $test"))
        assertContains(text, "def flowNativeText1 = withEnv(")
        assertContains(text, "returnStdout: true")
        assertContains(text, "text(name: 'input', value: flowNativeText1)")
        assertContains(text, "wait: true, propagate: false).result != 'SUCCESS'")
        assertContains(text, "error('Configured test job failed.')")
        assertFalse(text.contains("value: 'rendered.text'"))
        assertFalse(text.contains("returnStatus"))
    }

    @Test fun optionalHelmAndNotificationInputsHaveLiteralDefaults() {
        val text = provider.render(manifest("""
            helm.template renderer { chart: "charts/service" }
            jenkins.notify controller { channel: "duty" }
        """))
        assertContains(text, "'FLOW_HELM_VALUES=' + ''")
        assertContains(text, "'FLOW_HELM_NAMESPACE=' + ''")
        assertContains(text, "build(job: 'duty', parameters: [text(name: 'subject', value: ''), text(name: 'body', value: '')]")
    }

    @Test fun rendererRejectsForwardReferencesAndUnimplementedOutputFields() {
        val m = manifest("$render $test"); val job = m.jobs.single()
        assertFails { provider.renderer.render(m.copy(jobs = listOf(job.copy(steps = job.steps.reversed())))) }
        val consumer = job.steps.last(); val payload = consumer.rendererPayload!!
        for (invalid in listOf("rendered.code", "rendered.ok", "unknown.text", "rendered", "readFile(\"secret\")")) {
            val binding = payload.bindings.getValue("target").copy(value = invalid)
            val changed = consumer.copy(rendererPayload = payload.copy(bindings = payload.bindings + ("target" to binding)))
            assertFails { provider.renderer.render(m.copy(jobs = listOf(job.copy(steps = listOf(job.steps.first(), changed))))) }
        }
    }

    @Test fun blankChartOrJobIdentityCannotBecomeExecutable() {
        for (body in listOf("""helm.template renderer { chart: " " }""",
                """jenkins.test controller { suite: "" target: "manifest" }""",
                """jenkins.notify controller { channel: " " }""")) {
            assertFails { provider.render(manifest(body)) }
        }
    }

    @Test fun producedDataDoesNotEscapeConditionalScopes() {
        val m = manifest("$render $test"); val job = m.jobs.single()
        val producer = job.steps.first(); val consumer = job.steps.last()
        val wrapper = producer.copy(id = "hidden", type = "try-body", module = null, action = null,
            rendererPayload = null, metadata = emptyMap(), children = listOf(producer))
        assertFails { provider.renderer.render(m.copy(jobs = listOf(job.copy(steps = listOf(wrapper, consumer))))) }
    }
}
