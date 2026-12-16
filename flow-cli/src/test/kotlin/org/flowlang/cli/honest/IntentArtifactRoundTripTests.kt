// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*
import org.flowlang.adapters.yaml.IntentYamlLoader
import org.flowlang.artifacts.ArtifactPublicationVerifier
import org.flowlang.serialization.FlowJson

class IntentArtifactRoundTripTests {
    @Test fun structuredArtifactsReloadWithoutLosingMeaningAndLegacyArtifactsKeepTheirWireShape() {
        val root = createTempDirectory("intent-wire-").toFile()
        try {
            val operation = """{"id":"observe","capability":"VERIFY","params":{"resource":"account-blue"}}"""
            val structured = operation.replaceFirst("{", """{"kind":"operation",""")
            val literal = """{"kind":"value","id":"stamp","value":{"nested":[2,false,null,{"source":"ref:enabled"}]}}"""
            val conditional = """{"kind":"branch","id":"choose","when":"ref:enabled","then":[$structured],"otherwise":[]}"""
            val retry = """{"kind":"retry","id":"read_again","maxAttempts":2,"delaySeconds":0,"body":[$structured]}"""
            val handler = """{"kind":"operation","id":"alert","capability":"NOTIFY","params":{"channel":"ops"}}"""
            val recovery = """{"kind":"attempt","id":"watch","body":[$retry],"onFailure":[$handler],"disposition":"propagate"}"""
            for ((version, workflow, schema) in listOf(
                Triple("2.0", """"steps":[$operation]""", "schemas/intent.schema.json"),
                Triple("3.0", """"body":[$literal,$conditional]""", "schemas/intent-v3.schema.json"),
                Triple("3.1", """"body":[$literal,$recovery]""", "schemas/intent-v3.1.schema.json")
            )) {
                val input = File(root, "source-$version.json")
                input.writeText("""{"intentVersion":"$version","kind":"FlowIntentDocument","name":"scope",
                    "inputs":[{"name":"enabled","type":"boolean","required":true}],
                    "workflows":[{"name":"main","kind":"CUSTOM",$workflow}]}""")
                val dir = File(root, "out-$version")
                val result = executeCli(arrayOf("intent", input.path, "--out", dir.path))
                assertIs<CliExecutionResult.TargetNeutral>(result, "$version: ${result.presentation.items.lastOrNull()}")
                val normalized = File(dir, "normalized-intent.json")
                if (version == "2.0") {
                    val arg = FlowJson.readTree(normalized)["workflows"][0]["steps"][0]["params"]["resource"]
                    assertEquals("string", arg["kind"].asText())
                    assertEquals("account-blue", arg["value"].asText())
                } else {
                    assertEquals(IntentYamlLoader.load(input), IntentYamlLoader.load(normalized), version)
                }
                val entry = FlowJson.readTree(File(dir, "flow-artifact-bundle.json"))["artifacts"]
                    .single { it["name"].asText() == normalized.name }
                assertEquals(schema, entry["schema"].asText())
                assertNotNull(ArtifactPublicationVerifier().verify(dir).publication)
                assertTrue(File(dir, "canonical-execution-plan.json").isFile)
            }
        } finally { root.deleteRecursively() }
    }
}
