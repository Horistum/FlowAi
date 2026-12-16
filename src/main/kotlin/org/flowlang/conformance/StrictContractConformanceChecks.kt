// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

import org.flowlang.serialization.*
import org.flowlang.intent.IntentYamlLoader
import org.flowlang.modules.CanonicalModuleLoader

/** Independent calls through public entry points with accepted baselines and rejected mutants. */
internal class StrictContractConformanceChecks {
    data class Probe(val name: String = "accepted", val enabled: Boolean = true)
    fun checks(): List<ConformanceCheck> = listOf(
        check(STRICT) {
            val yamlReaders: List<(String) -> Probe> = listOf(
                { FlowYaml.read(it, Probe::class.java) }, { FlowYaml.readStrict(it, Probe::class.java) })
            val valid = """{"name":"accepted","enabled":false}"""
            val invalid = listOf("""{"unknown":true}""", """{"enabled":"false"}""", """{"enabled":null}""",
                """{"name":"a","name":"b"}""", "{} {}", "null")
            yamlReaders.all { read ->
                read(valid) == Probe("accepted", false) && invalid.all { rejects<FlowYamlException> { read(it) } }
            } && FlowJson.read(valid, Probe::class.java) == Probe("accepted", false) &&
                invalid.all { text -> rejects<FlowJsonException> { FlowJson.read(text, Probe::class.java) } }
        },
        check(MAPS) {
            val valid = """{"a":{"id":1},"b":{"id":2}}"""
            FlowYaml.readMap(valid).size == 2 && FlowJson.readTree(valid).size() == 2 &&
                listOf("""{"a":1,"a":2}""", """{"a":{"id":1,"id":2}}""", "{} {}").all { text ->
                    rejects<FlowYamlException> { FlowYaml.readMap(text) } && rejects<FlowJsonException> { FlowJson.readTree(text) }
                } && rejects<FlowYamlException> { FlowYaml.readMap("{}\n---\n{}") }
        },
        check(BOUNDS) {
            val valid = "{\"value\":[[1]]}"
            val deep = "{\"value\":" + "[".repeat(ContractReadLimits.MAX_DEPTH + 1) + "1" +
                "]".repeat(ContractReadLimits.MAX_DEPTH + 1) + "}"
            FlowYaml.readMap(valid).isNotEmpty() && FlowJson.readTree(valid).size() == 1 &&
                rejects<FlowYamlException> { FlowYaml.readMap(deep) } &&
                rejects<FlowJsonException> { FlowJson.readTree(deep) } &&
                rejects<FlowYamlException> { FlowYaml.readMap("first: &x safe\nsecond: *x") } &&
                FlowYaml.readMap("value: '*literal'")["value"] == "*literal"
        },
        check(VOCABULARY) {
            val intent = "name: strict-probe\nworkflows: []"
            val module = """
                kind: FlowModule
                name: strict-probe
                version: "1.0"
                description: strict probe
                systemTypes: {probe: {input: {}}}
                actions:
                  inspect:
                    kind: action
                    targetTypes: [probe]
                    input: {}
                    output: {}
                    effects: {}
                    safety: {destructive: false}
            """.trimIndent()
            IntentYamlLoader.loadText(intent).name == "strict-probe" &&
                CanonicalModuleLoader.loadText(module).name == "strict-probe" &&
                rejects<org.flowlang.intent.IntentSourceException>("UNKNOWN_INTENT_FIELD") { IntentYamlLoader.loadText(intent + "\nunknown: true") } &&
                rejects<CanonicalModuleLoader.ContractException> { CanonicalModuleLoader.loadText(module + "\nunknown: true") }
        }
    )

    private fun check(name: String, probe: () -> Boolean): ConformanceCheck = runCatching(probe).fold(
        { passed -> ConformanceCheck(name, passed, if (passed) null else "Strict contract invariant was violated.") },
        { error -> ConformanceCheck(name, false, error.message ?: error.javaClass.simpleName) }
    )

    companion object {
        const val STRICT = "architecture-recovery.language.strict-typed-contracts"
        const val MAPS = "architecture-recovery.language.single-document-duplicate-rejection"
        const val BOUNDS = "architecture-recovery.language.bounded-contract-parsing"
        const val VOCABULARY = "architecture-recovery.language.contract-vocabulary-preservation"
    }
}
