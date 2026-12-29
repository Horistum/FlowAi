// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*

class RequestFidelityConformanceTests {
    @Test fun joinedFieldCriteriaArePrivateToVersionEleven() {
        val json = org.flowlang.serialization.FlowJson
        val validator = org.flowlang.artifacts.ArtifactSchemaValidator
        val file = File("conformance/operation-regions/joined.requirements.json")
        fun schema(version: Int) = json.readTree(File("schemas/request-requirements-v$version.schema.json"))
        val doc = json.readTree(file) as com.fasterxml.jackson.databind.node.ObjectNode
        validator.validate(doc, schema(11))
        for (version in 9..10) {
            doc.put("formatVersion", version)
            assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema(version)) }
        }
        doc.put("formatVersion", 11)
        val ref = doc["requirements"][2]["check"]["valueFrom"]["body"] as com.fasterxml.jackson.databind.node.ObjectNode
        ref.put("step", 1)
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema(11)) }
        ref.remove("step")
        val pair = ref["join"] as com.fasterxml.jackson.databind.node.ObjectNode
        (pair["otherwise"] as com.fasterxml.jackson.databind.node.ObjectNode).put("output", "a.b")
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema(11)) }
        pair.remove("otherwise")
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema(11)) }
    }

    @Test fun regionRequirementsHaveASeparateVersionAndTypedControlFields() {
        val json = org.flowlang.serialization.FlowJson
        val doc = json.readTree(File("conformance/operation-regions/observations.requirements.json")) as com.fasterxml.jackson.databind.node.ObjectNode
        val schema = json.readTree(File("schemas/request-requirements-v10.schema.json"))
        val validator = org.flowlang.artifacts.ArtifactSchemaValidator
        validator.validate(doc, schema)
        doc.put("formatVersion", 9)
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, json.readTree(File("schemas/request-requirements-v9.schema.json"))) }
        doc.put("formatVersion", 10)
        val path = doc["requirements"][0]["check"]["regionPath"]
        val retry = path[2] as com.fasterxml.jackson.databind.node.ObjectNode
        retry.put("max", 101)
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema) }
        retry.put("max", 3)
        (path[0] as com.fasterxml.jackson.databind.node.ObjectNode).put("propagate", "true")
        assertFailsWith<IllegalArgumentException> { validator.validate(doc, schema) }
    }

    @Test fun emittedOccurrenceRequirementsHaveAPublishedSchemaWithoutBroadeningEarlierVersions() {
        val goal = "Run Meter on the existing Lab to notify channel=Rail receipt=false count=7, " +
            "then run Beacon on the existing Pool to notify channel=Rail receipt=@1.ok. Never deploy."
        val request = org.flowlang.ai.normalization.AiIntentRequest(goal)
        val contract = assertNotNull(org.flowlang.frontend.ai.SourceGoalContract.parse(request))
        val json = org.flowlang.cli.Json.mapper
        val document = json.readTree(json.writeValueAsBytes(contract.requirements)) as com.fasterxml.jackson.databind.node.ObjectNode
        fun validate(version: Int) {
            val suffix = if (version == 1) "" else "-v$version"
            val schema = json.readTree(File("schemas/request-requirements$suffix.schema.json"))
            org.flowlang.artifacts.ArtifactSchemaValidator.validate(document, schema)
        }
        validate(9)
        for (version in 1..8) {
            document.put("formatVersion", version)
            assertFailsWith<IllegalArgumentException> { validate(version) }
        }
        document.put("formatVersion", 9)
        (document["requirements"][1]["check"]["valueFrom"]["receipt"] as com.fasterxml.jackson.databind.node.ObjectNode)
            .put("step", 0)
        assertFailsWith<IllegalArgumentException> { validate(9) }
    }

    @Test fun triggerInventoryRequiresIndependentVersionEightAndRetainsVersionFiveChecks() {
        val json = org.flowlang.serialization.FlowJson
        val schema = json.readTree(File("schemas/request-requirements-v8.schema.json"))
        val value = json.readTree(File("conformance/failure-regions/infrastructure-readiness.requirements.json")) as com.fasterxml.jackson.databind.node.ObjectNode
        value.put("formatVersion", 8)
        val check = (value["requirements"] as com.fasterxml.jackson.databind.node.ArrayNode).addObject().put("id", "activation")
            .put("sourceQuote", value["request"]["userText"].asText()).putObject("check").put("kind", "trigger-kinds")
        val kinds = check.putArray("kinds")
        val root = createTempDirectory("requirements-triggers-").toFile()
        try {
            val file = File(root, "requirements.json")
            fun read() = org.flowlang.frontend.ai.RequestRequirementsReader.read(file.apply { writeText(value.toString()) })
            fun validate() = org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema)
            validate()
            read()
            kinds.add("MANUAL")
            for (version in 1..7) {
                value.put("formatVersion", version)
                val suffix = if (version == 1) "" else "-v$version"
                val legacy = json.readTree(File("schemas/request-requirements$suffix.schema.json"))
                assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, legacy) }
                assertFailsWith<org.flowlang.frontend.ai.RequestRequirementsException> { read() }
            }
            value.put("formatVersion", 8)
            for (invalid in listOf("unknown-kind", "excessive-count", "blank-workflow")) {
                kinds.removeAll()
                when (invalid) {
                    "unknown-kind" -> kinds.add("AUTOMATIC")
                    "excessive-count" -> repeat(33) { kinds.add("MANUAL") }
                    else -> check.put("workflow", "   ")
                }
                assertFailsWith<IllegalArgumentException> { validate() }
                assertFailsWith<org.flowlang.frontend.ai.RequestRequirementsException> { read() }
            }
        } finally { root.deleteRecursively() }
    }

    @Test fun producerPathIsANonemptyBoundedFieldSequenceInVersionEight() {
        val json = org.flowlang.serialization.FlowJson
        val value = json.readTree(File("examples/system-automation/data-recovery-rehearsal.requirements.json")) as com.fasterxml.jackson.databind.node.ObjectNode
        val entry = value.path("requirements").single { it["id"].asText() == "restore-backup" }
        value.putArray("requirements").add(entry)
        val check = entry.path("check") as com.fasterxml.jackson.databind.node.ObjectNode
        val root = createTempDirectory("requirements-producer-path-").toFile()
        try {
            val file = File(root, "requirements.json")
            fun read() = org.flowlang.frontend.ai.RequestRequirementsReader.read(file.apply { writeText(value.toString()) })
            fun schema(version: Int) = json.readTree(File("schemas/request-requirements" + (if (version == 1) "" else "-v$version") + ".schema.json"))
            fun invalid(version: Int) {
                value.put("formatVersion", version)
                assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema(version)) }
                assertFailsWith<org.flowlang.frontend.ai.RequestRequirementsException> { read() }
            }
            check.putArray("producerPath").add("metadata").add("name")
            value.put("formatVersion", 8)
            org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema(8))
            read()
            for (version in 1..7) invalid(version)
            check.putNull("producerPath")
            invalid(8)
            val fields = check.putArray("producerPath")
            invalid(8)
            fields.add(true)
            invalid(8)
            fields.removeAll().add(1)
            invalid(8)
            fields.removeAll()
            fields.add("nested.field")
            invalid(8)
            fields.removeAll()
            repeat(9) { fields.add("value") }
            invalid(8)
        } finally { root.deleteRecursively() }
    }

    @Test fun versionFiveExplicitParameterScopeIsFrozenOutOfEarlierSchemasAndReaders() {
        val mapper = org.flowlang.serialization.FlowJson
        val schema = mapper.readTree(File("schemas/request-requirements-v5.schema.json"))
        val legacy = mapper.readTree(File("schemas/request-requirements-v4.schema.json"))
        val root = createTempDirectory("requirements-v5-").toFile()
        try {
            for (kind in listOf("literal-parameter", "value-from")) {
                val value = mapper.readTree(File("conformance/failure-regions/infrastructure-readiness.requirements.json")) as com.fasterxml.jackson.databind.node.ObjectNode
                value.put("formatVersion", 5)
                val entry = value.putArray("requirements").addObject().put("id", "parameter")
                    .put("sourceQuote", value["request"]["userText"].asText())
                val check = entry.putObject("check").put("kind", kind).put("parameter", "resource")
                    .put("evaluationScope", "SELECTED_OPERATIONS")
                if (kind == "literal-parameter") {
                    check.putObject("selector").put("capability", "VERIFY"); check.put("expected", "worker")
                } else {
                    check.putObject("producer").put("capability", "PROVISION")
                    check.putObject("consumer").put("capability", "VERIFY")
                }
                org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema)
                val file = File(root, "requirements.json").apply { writeText(value.toString()) }
                org.flowlang.frontend.ai.RequestRequirementsReader.read(file)
                value.put("formatVersion", 4)
                assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, legacy) }
                file.writeText(value.toString())
                assertFailsWith<org.flowlang.frontend.ai.RequestRequirementsException> {
                    org.flowlang.frontend.ai.RequestRequirementsReader.read(file)
                }
            }
        } finally { root.deleteRecursively() }
    }
    @Test fun versionTwoSchemaAndReaderAgreeOnSystemRequirementsAndBounds() {
        val mapper = org.flowlang.serialization.FlowJson
        val schema = mapper.readTree(File("schemas/request-requirements-v2.schema.json"))
        val oldSchema = mapper.readTree(File("schemas/request-requirements.schema.json"))
        val files = File("examples/system-automation").listFiles()!!.filter { it.name.endsWith(".requirements.json") }
        assertEquals(3, files.size)
        files.forEach { file ->
            val value = mapper.readTree(file)
            org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema)
            org.flowlang.frontend.ai.RequestRequirementsReader.read(file)
            assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, oldSchema) }
        }
        val original = mapper.readTree(files.first()) as com.fasterxml.jackson.databind.node.ObjectNode
        val selected = original.path("requirements").first { it.path("check").path("kind").asText() == "capability-count" }
        original.putArray("requirements").add(selected)
        val mutations = listOf<(com.fasterxml.jackson.databind.node.ObjectNode) -> Unit>(
            { it.put("formatVersion", 99) },
            { (it.path("requirements")[0].path("check").path("selector") as com.fasterxml.jackson.databind.node.ObjectNode)
                .putObject("parameters").apply { repeat(17) { put("field$it", "x") } } },
            { (it.path("requirements")[0].path("check").path("selector") as com.fasterxml.jackson.databind.node.ObjectNode)
                .putObject("parameters").put("resource", "x".repeat(1001)) },
            { (it.path("requirements")[0].path("check").path("selector") as com.fasterxml.jackson.databind.node.ObjectNode)
                .putObject("parameters").put("invalid-key", "x") }
        )
        val root = createTempDirectory("requirements-v2-").toFile()
        try {
            mutations.forEach { mutate ->
                val value = original.deepCopy().also(mutate)
                assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, schema) }
                val file = File(root, "requirements.json").apply { writeText(value.toString()) }
                assertFailsWith<org.flowlang.frontend.ai.RequestRequirementsException> {
                    org.flowlang.frontend.ai.RequestRequirementsReader.read(file)
                }
            }
        } finally { root.deleteRecursively() }
    }
    @Test fun versionFourPreservesExistingSystemChecksWithoutWideningVersionTwoSchema() {
        val mapper = org.flowlang.serialization.FlowJson
        val current = mapper.readTree(File("schemas/request-requirements-v4.schema.json"))
        val legacy = mapper.readTree(File("schemas/request-requirements-v2.schema.json"))
        val root = createTempDirectory("requirements-v4-compatibility-").toFile()
        try {
            File("examples/system-automation").listFiles()!!.filter { it.name.endsWith(".requirements.json") }.forEach { source ->
                val value = mapper.readTree(source) as com.fasterxml.jackson.databind.node.ObjectNode
                value.put("formatVersion", 4)
                org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, current)
                assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(value, legacy) }
                val file = File(root, source.name).apply { writeText(value.toString()) }
                org.flowlang.frontend.ai.RequestRequirementsReader.read(file)
            }
        } finally { root.deleteRecursively() }
    }
    @Test fun corpusMeetsIndependentInventoryOutcomeAndMutationGates() {
        val checks = RequestFidelityCorpus(File(".")).checks()
        assertEquals(3, checks.size)
        assertTrue(checks.all { it.passed }, checks.filterNot { it.passed }.joinToString { "${it.name}: ${it.message}" })
    }
    @Test fun publishedRequirementsSchemaAcceptsTheCorpusAndRetainsRequestVocabulary() {
        val schema = org.flowlang.serialization.FlowJson.readTree(File("schemas/request-requirements.schema.json"))
        val proposalSchema = org.flowlang.serialization.FlowJson.readTree(File("schemas/ai-proposal.schema.json"))
        assertEquals(proposalSchema.path("properties").path("request"), schema.path("properties").path("request"))
        File("conformance/authoring").listFiles()!!.filter { it.name.endsWith(".requirements.json") }.forEach { file ->
            org.flowlang.artifacts.ArtifactSchemaValidator.validate(org.flowlang.serialization.FlowJson.readTree(file), schema)
        }
        val invalid = org.flowlang.serialization.FlowJson.readTree(File("examples/proposals/reviewed-requirements.json")) as com.fasterxml.jackson.databind.node.ObjectNode
        val requirements = invalid.path("requirements") as com.fasterxml.jackson.databind.node.ArrayNode
        val first = requirements[0].deepCopy<com.fasterxml.jackson.databind.JsonNode>()
        while (requirements.size() <= 256) requirements.add(first)
        assertFailsWith<IllegalArgumentException> { org.flowlang.artifacts.ArtifactSchemaValidator.validate(invalid, schema) }
    }

    @Test fun changedOracleBytesAndBrokenRequestBindingAreRejected() {
        val root = createTempDirectory("corpus-integrity-").toFile()
        try {
            File("conformance/authoring").copyRecursively(File(root, "conformance/authoring"))
            val requirements = File(root, "conformance/authoring/deployment-specified.requirements.json")
            val original = requirements.readText()
            requirements.appendText("\n")
            assertFailsWith<IllegalArgumentException> { RequestFidelityCorpus(root).verifyInventory() }
            requirements.writeText(original)
            val proposal = File(root, "conformance/authoring/deployment-specified.proposal.json")
            proposal.writeText(proposal.readText().replace("After manual approval", "Before manual approval"))
            assertFailsWith<IllegalArgumentException> { RequestFidelityCorpus(root).verifyInventory() }
        } finally { root.deleteRecursively() }
    }
}
