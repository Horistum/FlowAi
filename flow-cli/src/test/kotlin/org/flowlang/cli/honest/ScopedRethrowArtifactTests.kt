// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.Test
import kotlin.test.assertContains
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertIs
import kotlin.test.assertTrue
import org.flowlang.artifacts.ArtifactPublicationVerifier
import org.flowlang.generators.manifest.TargetMaterialization
import org.flowlang.generators.manifest.TargetRenderMode
import org.flowlang.generators.manifest.TargetRenderPolicy
import org.flowlang.serialization.FlowJson
import org.flowlang.targets.builtin.JenkinsManifestRenderer

class ScopedRethrowArtifactTests {
    private fun intent(disposition: String) = """
        {"kind":"FlowIntentDocument","intentVersion":"3.1","name":"read_and_handle",
         "systems":[{"name":"repo","type":"git"}],"workflows":[{"name":"main","kind":"CUSTOM","body":[
           {"kind":"attempt","id":"guard","disposition":"$disposition","body":[
             {"kind":"retry","id":"bounded","maxAttempts":3,"delaySeconds":5,"body":[
               {"kind":"operation","id":"read","capability":"CHECKOUT","uses":"git.checkout",
                "params":{"branch":"trunk","system":"repo","url":"git://127.0.0.1:9418/repository.git"}}
             ]}],
            "onFailure":[{"kind":"operation","id":"audit","capability":"CHECKOUT","uses":"git.checkout",
                "params":{"branch":"alternate","system":"repo","url":"git://127.0.0.1:9418/repository.git"}}]}]}]}
    """.trimIndent()

    @Test
    fun onlyAuthoredPropagationProducesTheScopedCaughtFailureTransfer() {
        val root = createTempDirectory("scoped-rethrow").toFile()
        try {
            for (disposition in listOf("propagate", "recover")) {
                val input = File(root, "$disposition.json").apply { writeText(intent(disposition)) }
                val out = File(root, disposition)
                val result = executeCli(arrayOf("intent", input.path, "--target", "jenkins", "--render", "--out", out.path))
                assertEquals(0, result.exitCode, result.presentation.items.toString())
                assertNotNull(ArtifactPublicationVerifier().verify(out).publication)
                val plan = FlowJson.readTree(File(out, "canonical-execution-plan.json"))
                val handler = plan["nodes"].single()["errorHandler"]
                val jenkinsfile = File(out, "Jenkinsfile").readText()
                assertTrue(jenkinsfile.indexOf("retry(3)") < jenkinsfile.indexOf("git branch: 'alternate'"))
                if (disposition == "recover") {
                    assertEquals(1, handler.size())
                    assertFalse(jenkinsfile.contains("flowOriginalFailure"))
                    continue
                }
                assertEquals(2, handler.size())
                val control = handler.last()
                assertEquals("rethrow-caught-failure", control["kind"].asText())
                assertTrue(control.path("detail").isNull || control.path("detail").isMissingNode)
                assertContains(jenkinsfile, "Flow error handler also failed; preserving the original failure.")
                val marker = Regex("throw " + Regex.escape("\$flowOriginalFailure_") + "[0-9]+").find(jenkinsfile)
                assertNotNull(marker)
                assertTrue(jenkinsfile.indexOf("git branch: 'alternate'") < marker.range.first)

                val manifest = assertIs<CliExecutionResult.Targeted>(result).evidence.manifest
                val job = manifest.jobs.single()
                val region = job.steps.single()
                val body = region.children.single { it.type == "try-body" }
                val failure = region.children.single { it.type == "error-handler" }
                val rethrow = failure.children.last()
                assertEquals("scoped-control", rethrow.rendererPayload?.kind)
                val ordinaryFailure = rethrow.copy(type = "fail", params = mapOf("detail" to "error"),
                    rendererPayload = null, materialization = TargetMaterialization.semanticOnly("Ordinary fail"))
                val ordinaryManifest = manifest.copy(jobs = listOf(job.copy(steps = listOf(
                    region.copy(children = listOf(body, failure.copy(children = failure.children.dropLast(1) + ordinaryFailure)))
                ))))
                assertEquals(TargetRenderMode.REVIEW_ONLY, TargetRenderPolicy.evaluate(ordinaryManifest).mode)
                assertFalse(JenkinsManifestRenderer().render(ordinaryManifest).contains("flowOriginalFailure"))
                for (forged in listOf(
                    region.copy(children = listOf(body.copy(children = body.children + rethrow),
                        failure.copy(children = failure.children.dropLast(1)))),
                    region.copy(children = listOf(body, failure.copy(children = listOf(rethrow) + failure.children.dropLast(1)))),
                    region.copy(children = listOf(body, failure.copy(children = failure.children.dropLast(1) +
                        rethrow.copy(params = mapOf("message" to "ambient")))))
                )) assertFailsWith<IllegalArgumentException> {
                    JenkinsManifestRenderer().render(manifest.copy(jobs = listOf(job.copy(steps = listOf(forged)))))
                }
            }
        } finally {
            root.deleteRecursively()
        }
    }
}
