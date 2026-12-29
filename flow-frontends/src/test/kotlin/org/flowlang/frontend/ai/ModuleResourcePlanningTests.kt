// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.io.path.createTempFile
import kotlin.test.*
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.modules.ModuleRegistry

/** One workflow can express the same address through distinct signatures. */
class ModuleResourcePlanningTests {
    private val catalog = """
        kind: FlowModule
        name: herbarium
        version: "1.0"
        description: Independent collection
        systemTypes:
          shelf: {input: {}}
        actions:
    """.trimIndent() + listOf("creates", "reads", "updates", "deletes", "writes").mapIndexed { i, bucket ->
        val split = i == 1 || i == 3
        val params = if (split) "tag: {type: text, required: true}, wing: {type: text, required: true}"
            else "address: {type: map, required: true}"
        val binding = if (split) "parameter: tag, scopeParameter: wing" else "parameter: address"
        val safety = if (i == 3) "destructive: true, requires: [safety]" else "destructive: false"
        """
            event$i:
              kind: action
              operation: {name: EVENT_$i, description: Entry operation}
              targetTypes: [shelf]
              input: {$params}
              output: {}
              effects: {$bucket: [{resource: sheet, $binding}]}
              safety: {$safety}
        """.trimIndent().prependIndent("  ")
    }.joinToString("\n", prefix = "\n")

    private val relay = """
        reshape:
          kind: action
          operation: {name: RESHAPE, description: Amend a sheet and return the same address}
          targetTypes: [shelf]
          input: {record: {type: map, required: true}}
          output: {carried: {type: map, required: true}, sibling: {type: map, required: true}}
          effects: {updates: [{resource: sheet, parameter: record, preservesAs: carried}]}
          safety: {destructive: false}
    """.trimIndent().prependIndent("  ")

    private val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDescriptors(listOf("$catalog\n$relay")))
    private val address = """{scope: "east", type: "sheet", key: "a:b"}"""
    private val create = "herbarium.event0 site { address: $address }"
    private val read = """herbarium.event1 site { tag: "a:b" wing: "east" }"""
    private val change = "herbarium.event2 site { address: $address }"
    private val remove = """herbarium.event3 site { tag: "a:b" wing: "east" }"""
    private val put = "herbarium.event4 site { address: $address }"

    private fun compile(steps: String): CompilationResult {
        val file = createTempFile("sheet-", ".flow").toFile()
        return try {
            file.writeText("""
                version "1.0"
                use module "herbarium" version "1.0"
                flow "catalogue" {
                  input { choose: boolean required key: text required }
                  systems { system "site" { type: shelf } }
                  steps {
                    approve manual { message: "Approve changes" }
                    $steps
                  }
                }
            """.trimIndent())
            FlowSourceFrontend(compiler).compile(file)
        } finally {
            file.delete()
        }
    }

    private fun rejected(steps: String, code: String) {
        val result = assertIs<CompilationResult.Rejected>(compile(steps))
        assertTrue(result.rejection.diagnostics.any { it.code == code }, result.rejection.diagnostics.toString())
    }

    @Test fun aKnownAddressHasOneHistoryAcrossDifferentDeclarations() {
        compile("$create $read $change $remove $create $read").requireAccepted()
        compile("$remove $put $read").requireAccepted()
        for (use in listOf(read, change, remove))
            rejected("$create $remove $use", "RESOURCE_NOT_PRESENT")
        rejected("$read $create", "RESOURCE_ALREADY_PRESENT")
        rejected("$create $create", "RESOURCE_ALREADY_PRESENT")
        compile("$remove " + read.replace("east", "west")).requireAccepted()
        compile("$remove " + read.replace("a:b", "a").replace("east", "east:b")).requireAccepted()
    }

    @Test fun aJoinDoesNotSerializeExclusiveAlternativesOrForgetTheirCommonPostcondition() {
        compile("if choose { $create } else { $create } $read").requireAccepted()
        compile("if choose { $remove } else { $read } $read").requireAccepted()
        rejected("if choose { $remove } else { $remove } $read", "RESOURCE_NOT_PRESENT")
        rejected("if choose { $create } else { $read } $create", "RESOURCE_ALREADY_PRESENT")
        compile("if false { $create $create } else { $change }").requireAccepted()
    }

    @Test fun assignmentAndMergeCannotHideADeletedAddress() {
        val consume = change.replace(address, "dest")
        rejected("set alias = $address set dest = alias $remove $consume", "RESOURCE_NOT_PRESENT")
        val branches = "if choose { set left = $address } else { set right = $address }"
        rejected("$branches set dest = merge(left, right) $remove $consume", "RESOURCE_NOT_PRESENT")
        val dynamic = branches.replace("right = $address", "right = " + address.replace("east", "west"))
        compile("$dynamic set dest = merge(left, right) $remove $consume").requireAccepted()
    }

    @Test fun onlyTheDeclaredOutputCarriesKnownIdentityAcrossTransformationsAndAliases() {
        val first = "herbarium.reshape site { record: $address } -> revision"
        val next = "set source = revision.carried herbarium.reshape site { record: source } -> amended"
        val alias = "set dest = amended.carried"
        val consume = change.replace(address, "dest")
        rejected("$first $next $alias $remove $consume", "RESOURCE_NOT_PRESENT")
        rejected("$first $remove " + change.replace(address, "revision.carried"), "RESOURCE_NOT_PRESENT")
        compile("$first $next $alias $remove $create $consume").requireAccepted()
        compile("$first $next $alias " + remove.replace("east", "west") + " $consume").requireAccepted()
        // A map of the same type does not imply the preserved identity.
        compile("$first $remove " + change.replace(address, "revision.sibling")).requireAccepted()
    }

    @Test fun anUnknownKeyOnlyInvalidatesKnowledgeInOverlappingScopes() {
        val unknown = put.replace("\"a:b\"", "key")
        compile("$remove $unknown $read").requireAccepted()
        rejected("$remove " + unknown.replace("east", "west") + " $read", "RESOURCE_NOT_PRESENT")
    }
}
