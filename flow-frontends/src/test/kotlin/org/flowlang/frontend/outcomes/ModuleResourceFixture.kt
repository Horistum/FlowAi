// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.databind.JsonNode
import kotlin.io.path.createTempFile
import org.flowlang.cli.Json
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.FlowCompilationService
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.ModuleCapability
import org.flowlang.modules.ModuleRegistry

/** Independently named ports with two ways to denote an address. */
internal class ModuleResourceFixture(private val tag: Int = 0) {
    private val owner = "observer$tag"
    private val meaning = "$owner:RELAY_$tag"
    val category = "stream$tag"
    val input = "port$tag"
    val output = "slot$tag"
    val scope = "area$tag"
    val upstream = ResourceIdentity("north", category, "item")
    val downstream = ResourceIdentity("south", category, "item")
    val selector = RequirementSelector(ModuleCapability(meaning), workflow = "route")
    val facts = mapOf("available" to Json.mapper.valueToTree<JsonNode>(true))

    private fun compiler(read: String, write: String, zone: String, anotherRead: Boolean, labelsOnly: Boolean): FlowCompilationService {
        val extra = if (anotherRead) ", {resource: $category, parameter: alternate}" else ""
        val reads = if (labelsOnly) category else "{resource: $category, parameter: $read}$extra"
        val writes = if (labelsOnly) category else "{resource: $category, parameter: $write, scopeParameter: $zone}"
        val descriptor = """
            kind: FlowModule
            name: $owner
            version: "1.0"
            description: Remote readings
            systemTypes:
              station$tag: {input: {}}
            actions:
              relay$tag:
                kind: action
                operation: {name: RELAY_$tag, description: Archive a reading}
                targetTypes: [station$tag]
                input:
                  $input: {type: map, required: true}
                  alternate: {type: map, required: true}
                  $output: {type: text, required: true}
                  alternateKey: {type: text, required: true}
                  $scope: {type: text, required: true}
                  alternateArea: {type: text, required: true}
                output: {}
                effects: {reads: [$reads], writes: [$writes]}
                safety: {destructive: false}
        """.trimIndent()
        return FrontendCompilerComposition.compiler(ModuleRegistry.fromDescriptors(listOf(descriptor)))
    }

    fun compileSource(address: String, scopeExpression: String = "\"south\""): CompilationResult {
        val frontend = FlowSourceFrontend(compiler(input, output, scope, anotherRead = false, labelsOnly = false))
        val source = createTempFile("resource-", ".flow").toFile()
        try {
            source.writeText("""
                version "1.0"
                use module "$owner" version "1.0"
                flow "route" {
                  systems { system "site" { type: station$tag } }
                  steps {
                    $owner.relay$tag site {
                      $input: $address
                      alternate: {}
                      $output: "item"
                      alternateKey: "item"
                      $scope: $scopeExpression
                      alternateArea: "south"
                    }
                  }
                }
            """.trimIndent())
            return frontend.compile(source)
        } finally {
            source.delete()
        }
    }

    // These three other fields deliberately hold equal values. No equality-based search can pick a role.
    fun compile(
        read: String = input,
        write: String = output,
        zone: String = scope,
        keyValue: String = "item",
        scopeValue: String = "south",
        anotherRead: Boolean = false,
        labelsOnly: Boolean = false,
        addressType: String = category,
        fromInput: Boolean = false,
        addressLiteral: String? = null
    ): CompilationResult {
        val frontend = IntentYamlFrontend(compiler(read, write, zone, anotherRead, labelsOnly))
        val runtime = if (fromInput) ", {name: incoming, type: map, required: true}" else ""
        val address = if (fromInput) "ref:incoming" else Json.mapper.writeValueAsString(upstream.copy(type = addressType)).replace("\n", " ")
        val intent = """
            intentVersion: "3.0"
            kind: FlowIntentDocument
            name: transfer
            inputs: [{name: runtimeValue, type: text, required: true}$runtime]
            systems: [{name: site, type: station$tag, config: {}}]
            workflows:
              - name: route
                kind: CUSTOM
                body:
                  - kind: operation
                    id: turn
                    capability: "$meaning"
                    uses: $owner.relay$tag
                    params:
                      system: site
                      $input: ${addressLiteral ?: address}
                      alternate: $address
                      $output: "$keyValue"
                      alternateKey: item
                      $scope: "$scopeValue"
                      alternateArea: south
        """.trimIndent()
        return frontend.compileText(intent)
    }
}
