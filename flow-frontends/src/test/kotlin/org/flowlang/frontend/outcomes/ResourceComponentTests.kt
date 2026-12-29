// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.databind.node.ObjectNode
import java.io.File
import java.security.KeyPairGenerator
import java.security.Signature
import java.time.Instant
import java.util.Base64
import kotlin.io.path.createTempDirectory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalConditionNode
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.requireAccepted
import org.flowlang.effects.ResourceState
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.ModuleCapability
import org.flowlang.modules.ModuleRegistry

/** Values are deliberately equal. Swapping the two witnesses must still fail. */
class ResourceComponentTests {
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private val keys = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    private val address = ResourceIdentity("sector", "sample", "sector")
    private fun at(offset: Int) = now.minusSeconds(100L - offset).toString()
    private fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)

    private val descriptor = """
        kind: FlowModule
        name: orbits
        version: "1.0"
        description: Test scanner
        systemTypes:
          satellite: {input: {}}
        actions:
          locate:
            kind: action
            operation: {name: LOCATE, description: Read a sample}
            targetTypes: [satellite]
            input: {locator: {type: map, required: true}}
            output: {serial: {type: text, required: true}, zone: {type: text, required: true}}
            effects: {reads: [{resource: sample, parameter: locator}]}
            safety: {destructive: false}
          register:
            kind: action
            operation: {name: REGISTER, description: Register a sample}
            targetTypes: [satellite]
            input: {locator: {type: map, required: true}}
            output:
              issued: {type: map, required: true}
              serial: {type: text, required: true}
              zone: {type: text, required: true}
            effects: {creates: [{resource: sample, parameter: locator, output: issued}]}
            safety: {destructive: false}
          inspect:
            kind: action
            operation: {name: INSPECT, description: Inspect a sample}
            targetTypes: [satellite]
            input:
              locator: {type: text, required: true}
              region: {type: text, required: true}
            output: {}
            effects: {reads: [{resource: sample, parameter: locator, scopeParameter: region}]}
            safety: {destructive: false}
    """.trimIndent()
    private val frontend = FlowSourceFrontend(FrontendCompilerComposition.compiler(ModuleRegistry.fromDescriptors(listOf(descriptor))))

    private enum class KeySource { DIRECT, LITERAL, RELAY }
    private enum class Alias { NONE, SCALARS, PACKED, ISSUED, MERGED_KEY, MERGED_MAP }

    private fun review(
        version: Int, embedded: Boolean = false, external: Boolean = false, literalScope: Boolean = false,
        sourceOfKey: KeySource = KeySource.DIRECT, age: Int = 300,
        alias: Alias = Alias.NONE, branchIndex: Int = 0,
        mutate: (List<OperationObservation>) -> List<OperationObservation> = { it }
    ): OperationOutcomeReview {
        val root = createTempDirectory("components-").toFile()
        fun save(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        val capture = "synthetic scanner evidence".toByteArray()
        val sha = OperationOutcomeReader.sha256(capture)
        fun sign(data: Any): SignedOperationObservation {
            val payload = Json.mapper.writeValueAsBytes(data)
            val signer = Signature.getInstance("Ed25519").apply {
                initSign(keys.private)
                update(if (data is OperationRunObservation)
                    OperationObservationAuthentication.runSigningBytes("reader", payload, version)
                else OperationObservationAuthentication.signingBytes("reader", payload, version))
            }
            return SignedOperationObservation("reader", encode(payload), encode(signer.sign()), encode(capture))
        }
        try {
            val allocating = version == 3
            val branching = alias == Alias.MERGED_KEY || alias == Alias.MERGED_MAP
            val inputs = when {
                external && branching -> """
                    input {
                      alpha: text required
                      beta: text required
                      zulu: text required
                      primary: boolean required
                    }
                """
                external -> "input { alpha: text required\n zulu: text required }"
                branching -> "input { primary: boolean required }"
                else -> ""
            }
            val origin = when {
                external -> ""
                allocating -> """orbits.register station { locator: {scope: "sector", type: "sample"} } -> first"""
                else -> """
                    orbits.locate station { locator: {scope: "sector", type: "sample", key: "sector"} } -> first
                    orbits.locate station { locator: {scope: "sector", type: "sample", key: "sector"} } -> second
                """
            }
            val relay = if (sourceOfKey == KeySource.RELAY) "orbits.locate station { locator: first.issued } -> second" else ""
            val key = when (sourceOfKey) {
                KeySource.LITERAL -> "\"sector\""
                KeySource.RELAY -> "second.serial"
                KeySource.DIRECT -> if (external) "zulu" else "first.serial"
            }
            val alternative = if (external) "beta" else "second.serial"
            val scope = when {
                literalScope -> "\"sector\""
                external -> "alpha"
                allocating -> "first.zone"
                else -> "second.zone"
            }
            fun packed(value: String) = """{scope: $scope, type: "sample", key: $value}"""
            fun split(serial: String, region: String) = "orbits.inspect station { locator: $serial\n region: $region }"
            fun viaMap(value: String) = "set packet = $value set forwarded = packet orbits.locate station { locator: forwarded }"
            val use = when (alias) {
                Alias.NONE -> if (embedded) "orbits.locate station { locator: ${packed(key)} }" else split(key, scope)
                Alias.ISSUED -> viaMap("first.issued")
                Alias.SCALARS, Alias.PACKED -> {
                    val chain = "set localKey = $key set echoKey = localKey set regionName = $scope"
                    val consume = if (alias == Alias.PACKED)
                        viaMap("""{scope: regionName, type: "sample", key: echoKey}""")
                    else split("echoKey", "regionName")
                    "$chain $consume"
                }
                Alias.MERGED_KEY, Alias.MERGED_MAP -> {
                    fun branch(value: String) = if (alias == Alias.MERGED_MAP) packed(value) else value
                    val consume = if (alias == Alias.MERGED_MAP) viaMap("chosen") else split("chosen", scope)
                    """
                        if primary { set left = ${branch(key)} } else { set right = ${branch(alternative)} }
                        set chosen = merge(left, right)
                        $consume
                    """
                }
            }
            val source = File(root, "scanner.flow").apply {
                writeText("""
                    version "1.0"
                    use module "orbits" version "1.0"
                    flow "scan" {
                      $inputs
                      systems { system "station" { type: satellite } }
                      steps {
                        $origin
                        $relay
                        $use
                      }
                    }
                """.trimIndent())
            }
            val unit = frontend.compile(source).requireAccepted()
            val workflow = unit.graph.workflows.single()
            val nodes = unit.graph.nodes.associateBy { it.id }
            val tasks = workflow.rootNodeIds.map(nodes::getValue).filterIsInstance<CanonicalTaskNode>()
            fun select(task: CanonicalTaskNode) = RequirementSelector(ModuleCapability(requireNotNull(task.semantics.capability).value),
                workflow.name, nodeId = task.id.value)
            val resource = if (allocating) OutcomeResource("subject", disposition = ResourceDisposition.CREATED_IN_RUN,
                creator = select(tasks.first()), owner = "scanner",
                allocation = ResourceAllocation(address.scope, address.type, "first", listOf("issued"), "sec"))
            else OutcomeResource("subject", address, ResourceDisposition.SHARED)
            val facts = if (version == 1) mapOf("exists" to Json.mapper.nodeFactory.booleanNode(true)) else emptyMap()
            val success = ExpectedOperationStatus.SUCCEEDED
            val contract = OperationOutcomeRequirements(version, unit.graphDigest.value, "scan", "a".repeat(32), at(0),
                "reviewer", listOf(resource), tasks.mapIndexed { index, task ->
                    OperationOutcomeRequirement("read-$index", select(task), resource.id, "locator", postconditions = facts,
                        maxAgeSeconds = if (index == tasks.lastIndex) age else 300, evidence = if (version == 1) null else AttemptOutcomePolicy(success))
                }, if (version == 1) null else RunEvidenceRequirement(workflow.name, success))
            val requests = OperationOutcomeReader.requirements(save("requirements.json", contract))
            val events = tasks.mapIndexed { index, task -> ObservedInvocation("task-$index", task.id.value, 1,
                at(3 + 2 * index), at(4 + 2 * index), ObservationStatus.SUCCEEDED) }
            val invocations = if (branching) {
                val condition = unit.graph.nodes.filterIsInstance<CanonicalConditionNode>().single()
                val decisionTime = events.last().startedAt
                val choice = ObservedInvocation("choose", condition.id.value, 1, decisionTime, decisionTime,
                    ObservationStatus.SUCCEEDED, branchIndex = branchIndex)
                events.dropLast(1) + choice + events.last()
            } else events
            val run = if (version == 1) null else sign(OperationRunObservation(version, "trace", requests.source.sha256,
                contract.graphDigest, contract.runId, contract.challenge, workflow.name, contract.startedAt, at(50), true,
                ObservationStatus.SUCCEEDED, sourceSha256 = sha, sourceSizeBytes = capture.size, invocations = invocations))
            val claims = events.mapIndexed { index, event ->
                OperationObservation(version, "result-$index", requests.source.sha256, contract.graphDigest, contract.runId,
                    contract.challenge, ObservationKind.RESULT, event.status, event.nodeId, address, event.completedAt, sha,
                    capture.size, invocationId = event.id.takeIf { version >= 2 }, resourceId = resource.id.takeIf { allocating },
                    instanceId = "instance-one".takeIf { allocating })
            }.toMutableList()
            val first = claims.first()
            val second = if (external || allocating) first else claims[1]
            if (version == 1) claims += claims.map { it.copy(id = "state-" + it.id, kind = ObservationKind.STATE, facts = facts) }
            if (allocating) {
                claims += first.copy(id = "creation", kind = ObservationKind.CREATION, created = true)
                claims += first.copy(id = "owner", kind = ObservationKind.OWNERSHIP, owner = "scanner")
                claims += first.copy(id = "slot", kind = ObservationKind.ALLOCATION, binding = "first", path = listOf("issued"))
            }
            fun binding(result: OperationObservation, ref: String, component: ResourceComponent) =
                result.copy(id = component.name, kind = ObservationKind.BINDING, component = component,
                    binding = ref.substringBefore('.'), path = ref.split('.').drop(1),
                    nodeId = if (external) null else result.nodeId, observedAt = if (external) at(2) else result.observedAt)
            if (alias == Alias.ISSUED)
                claims += first.copy(id = "issued", kind = ObservationKind.BINDING, binding = "first", path = listOf("issued"))
            else when (sourceOfKey) {
                KeySource.DIRECT -> claims += if (branching && branchIndex == 1)
                    binding(second, alternative, ResourceComponent.KEY)
                else binding(first, key, ResourceComponent.KEY)
                KeySource.RELAY -> {
                    claims += first.copy(id = "original", kind = ObservationKind.BINDING, binding = "first", path = listOf("issued"))
                    claims += binding(claims[1], key, ResourceComponent.KEY)
                }
                KeySource.LITERAL -> Unit
            }
            if (!literalScope && alias != Alias.ISSUED) claims += binding(second, scope, ResourceComponent.SCOPE)
            val bundle = OperationObservationBundle(version, mutate(claims).reversed().map(::sign), run)
            val grant = ObservationGrant("reader", encode(keys.public.encoded), listOf(address.scope), listOf(address.type),
                ObservationKind.entries.filter { allocating || it != ObservationKind.ALLOCATION },
                listOf(workflow.name).takeIf { version >= 2 }.orEmpty())
            return OperationOutcomeReviewer.evaluate(unit, requests, OperationOutcomeReader.observations(save("bundle.json", bundle)),
                OperationOutcomeReader.trust(save("trust.json", OperationObservationTrust(version, listOf(grant)))), now)
                .also { assertFalse(it.executionAuthorized) }
        } finally {
            root.deleteRecursively()
        }
    }

    @Test fun pureAssignmentChainsKeepTheOriginalTaskOrInputEvidenceSlots() {
        for (alias in listOf(Alias.SCALARS, Alias.PACKED)) {
            for (version in 2..3) {
                val observed = review(version, alias = alias)
                assertEquals(OperationOutcomeState.SATISFIED, observed.state, observed.toString())
                val expected = mapOf("serial" to "task-0", "zone" to if (version == 2) "task-1" else "task-0")
                assertEquals(expected, observed.results.last().resourceLineage.associate { it.path.single() to it.producerInvocationId })
            }
            val external = review(2, external = true, alias = alias)
            assertEquals(OperationOutcomeState.SATISFIED, external.state, external.toString())
            assertEquals(listOf("alpha", "zulu"), external.execution?.invocationTargets?.single()?.componentInputs)
            assertTrue(external.results.single().resourceLineage.isEmpty())
            val lost = review(2, alias = alias) { claims -> claims.filter { it.component != ResourceComponent.KEY } }
            assertEquals(OperationOutcomeState.UNRESOLVED, lost.state, lost.toString())
            val unverified = review(1, alias = alias)
            assertEquals(OperationOutcomeState.UNRESOLVED, unverified.state, unverified.toString())
        }
        val issued = review(3, alias = Alias.ISSUED)
        assertEquals(OperationOutcomeState.SATISFIED, issued.state, issued.toString())
        val origin = issued.results.last().resourceLineage.single()
        assertEquals("first", origin.binding)
        assertEquals(listOf("issued"), origin.path)
        assertEquals("instance-one", origin.instanceId)
        val substituted = review(3, alias = Alias.ISSUED) { claims ->
            claims.map { if (it.id == "issued") it.copy(binding = "forwarded") else it }
        }
        assertTrue(substituted.state != OperationOutcomeState.SATISFIED)
    }

    @Test fun mergedComponentsAndMapsUseTheObservedBranchEvenWhenBothProducersRan() {
        for (alias in listOf(Alias.MERGED_KEY, Alias.MERGED_MAP)) for (branch in 0..1) {
            val observed = review(2, alias = alias, branchIndex = branch)
            assertEquals(OperationOutcomeState.SATISFIED, observed.state, observed.toString())
            val key = observed.results.last().resourceLineage.single { it.path == listOf("serial") }
            assertEquals("task-$branch", key.producerInvocationId)
            val substituted = review(2, alias = alias, branchIndex = branch) { claims ->
                val decoy = claims.single { it.id == "result-${1 - branch}" }
                claims.map { if (it.component != ResourceComponent.KEY) it else it.copy(
                    binding = if (branch == 0) "second" else "first", invocationId = decoy.invocationId,
                    nodeId = decoy.nodeId, observedAt = decoy.observedAt) }
            }
            assertEquals(OperationOutcomeState.UNRESOLVED, substituted.state, substituted.toString())
        }
    }

    @Test fun workflowInputInventoryIncludesBothArmsButOnlyTheActualArmCanSupplyItsKey() {
        for (alias in listOf(Alias.MERGED_KEY, Alias.MERGED_MAP)) {
            val observed = review(2, external = true, alias = alias, branchIndex = 1)
            assertEquals(OperationOutcomeState.SATISFIED, observed.state, observed.toString())
            val task = observed.execution?.invocationTargets?.single { it.nodeId == observed.results.single().nodeId }
            assertEquals(listOf("alpha", "beta", "zulu"), task?.componentInputs)
            val substituted = review(2, external = true, alias = alias, branchIndex = 1) { claims ->
                claims.map { if (it.component == ResourceComponent.KEY) it.copy(binding = "zulu") else it }
            }
            assertEquals(OperationOutcomeState.UNRESOLVED, substituted.state, substituted.toString())
        }
    }

    @Test fun optionalSignedFieldsAreExactAndPresenceIsOnlyAvailableForInvocationState() {
        for (version in 1..3) {
            val state = OperationObservation(version, "sample", "0".repeat(64), "1".repeat(64), "run", "a".repeat(32),
                ObservationKind.STATE, ObservationStatus.SUCCEEDED, "operation", address, at(1), "2".repeat(64), 1,
                invocationId = "invocation".takeIf { version >= 2 }, resourceId = "subject".takeIf { version == 3 })
            fun decode(claim: OperationObservation, edit: ObjectNode.() -> Unit = {}): OperationObservation {
                val tree = Json.mapper.valueToTree<ObjectNode>(claim).apply(edit)
                return OperationOutcomeReader.observation(Json.mapper.writeValueAsBytes(tree))
            }
            assertEquals(state, decode(state))
            for (presence in listOf(ResourceState.PRESENT, ResourceState.ABSENT)) {
                val claim = state.copy(presence = presence)
                if (version == 1) assertFailsWith<OutcomeInputException> { decode(claim) }
                else assertEquals(claim, decode(claim))
                assertFailsWith<OutcomeInputException> { decode(claim.copy(kind = ObservationKind.RESULT)) }
            }
            assertFailsWith<OutcomeInputException> { decode(state.copy(presence = ResourceState.UNKNOWN)) }
            assertFailsWith<OutcomeInputException> { decode(state) { putNull("presence") } }
            assertFailsWith<OutcomeInputException> { decode(state) { put("presence", " ABSENT ") } }
            assertFailsWith<OutcomeInputException> { decode(state) { put("component", "KEY") } }
            val key = state.copy(kind = ObservationKind.BINDING, binding = "output", component = ResourceComponent.KEY)
            assertEquals(key, decode(key))
            assertFailsWith<OutcomeInputException> { decode(key) { putNull("component") } }
            assertFailsWith<OutcomeInputException> { decode(key) { put("component", " KEY ") } }
        }
    }

    @Test fun splitAndEmbeddedCoordinatesRetainIndependentProducersAndPaths() {
        for (embedded in listOf(false, true)) for (version in 1..3) {
            val review = review(version, embedded)
            assertEquals(OperationOutcomeState.SATISFIED, review.state, review.toString())
            val read = review.results.last()
            assertTrue(read.observationIds.containsAll(listOf("SCOPE", "KEY")))
            if (version >= 2) {
                val expected = mapOf("serial" to "task-0", "zone" to if (version == 2) "task-1" else "task-0")
                assertEquals(expected, read.resourceLineage.associate { it.path.single() to it.producerInvocationId })
            }
        }
        val partial = review(3, embedded = true, literalScope = true)
        assertEquals(OperationOutcomeState.SATISFIED, partial.state, partial.toString())
        assertEquals("KEY", partial.results.last().resourceLineage.single().observationId)
    }

    @Test fun equalValuesCannotMaskWrongRolesMissingEvidenceOrSubstitutedProducers() {
        for (version in 1..3) {
            fun reject(change: (OperationObservation) -> OperationObservation?) {
                val altered = review(version) { it.mapNotNull(change) }
                assertTrue(altered.state != OperationOutcomeState.SATISFIED, altered.toString())
            }
            reject { if (it.component == ResourceComponent.SCOPE) null else it }
            reject { it.copy(component = when (it.component) {
                ResourceComponent.KEY -> ResourceComponent.SCOPE
                ResourceComponent.SCOPE -> ResourceComponent.KEY
                null -> null
            }) }
            reject { if (it.component == ResourceComponent.KEY) it.copy(path = listOf("zone")) else it }
            reject { if (it.component == ResourceComponent.KEY) it.copy(component = null) else it }
            reject { if (it.component == ResourceComponent.KEY) it.copy(observedAt = at(75)) else it }
        }
        val substituted = review(2) { claims ->
            val decoy = claims.single { it.component == ResourceComponent.SCOPE }
            claims.map { if (it.component == ResourceComponent.KEY) it.copy(binding = decoy.binding, nodeId = decoy.nodeId,
                invocationId = decoy.invocationId, observedAt = decoy.observedAt) else it }
        }
        assertEquals(OperationOutcomeState.UNRESOLVED, substituted.state, substituted.toString())
        val recycled = review(3) { claims ->
            claims.map { if (it.component == ResourceComponent.KEY) it.copy(instanceId = "instance-two") else it }
        }
        assertEquals(OperationOutcomeState.VIOLATED, recycled.state, recycled.toString())
    }

    @Test fun onlyDirectCreatorOutputsCanReconstituteAnAllocationAndWitnessesCannotBeDowngraded() {
        for (source in listOf(KeySource.LITERAL, KeySource.RELAY)) {
            val forged = review(3, sourceOfKey = source)
            assertEquals(OperationOutcomeState.VIOLATED, forged.state, forged.toString())
            assertEquals("OUTCOME_ALLOCATION_PRODUCER_SLOT", forged.results.last().code)
        }
        val external = review(3) { claims ->
            claims.map { if (it.component == ResourceComponent.KEY) it.copy(nodeId = null, path = emptyList()) else it }
        }
        assertEquals(OperationOutcomeState.UNRESOLVED, external.state, external.toString())
        val stale = review(2, age = 95)
        assertEquals("OUTCOME_OBSERVATION_STALE", stale.results.last().code, stale.toString())
        val downgrade = review(2) { claims ->
            claims.map { if (it.component == ResourceComponent.KEY) it.copy(formatVersion = 1, invocationId = null) else it }
        }
        assertEquals(OperationOutcomeState.UNRESOLVED, downgrade.state, downgrade.toString())
        assertTrue("OUTCOME_EVIDENCE_VERSION" in downgrade.diagnostics, downgrade.toString())
    }

    @Test fun oneInputCanScopeSeveralAddressesOnlyWithAConsistentWitnessForEveryUse() {
        val fixture = ModuleResourceFixture(891)
        val input = "ref:runtimeValue"
        val unit = fixture.compile(keyValue = "archive", scopeValue = input,
            addressLiteral = """{scope: "$input", type: "${fixture.category}", key: "item"}""").requireAccepted()
        val task = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val event = ObservedInvocation("read", task.id.value, 1, at(3), at(4), ObservationStatus.SUCCEEDED)
        val source = OperationObservation(2, "source", "0".repeat(64), unit.graphDigest.value, "scan", "a".repeat(32),
            ObservationKind.BINDING, ObservationStatus.SUCCEEDED, resource = fixture.upstream, observedAt = at(2),
            sourceSha256 = "0".repeat(64), sourceSizeBytes = 1, invocationId = event.id, component = ResourceComponent.SCOPE,
            binding = "runtimeValue")
        val target = source.copy(id = "target", resource = fixture.upstream.copy(key = "archive"))
        fun inspect(vararg claims: OperationObservation): List<ResourceIdentity> {
            val inspector = ResourceInspector(unit.graph, claims.toList(), now)
            assertEquals(listOf("runtimeValue"), inspector.componentInputs(task))
            val used = linkedSetOf<String>()
            val accesses = ResourceEffectReview(inspector).accesses(task) {
                inspector.assemble(it as ResourceOperand.Assembled, 300, used, consumer = event)
            }
            assertEquals(setOf("source", "target"), used)
            return requireNotNull(accesses).map { it.identity }
        }
        assertEquals(setOf(source.resource, target.resource), inspect(target, source).toSet())
        assertEquals("OUTCOME_COMPONENT_ADDRESS_AMBIGUOUS", assertFailsWith<UnresolvedOutcome> { inspect(source) }.code)
        assertEquals("OUTCOME_COMPONENT_CONFLICT", assertFailsWith<UnresolvedOutcome> {
            inspect(source, target.copy(resource = target.resource.copy(scope = "elsewhere")))
        }.code)
        assertEquals("OUTCOME_COMPONENT_ADDRESS_AMBIGUOUS", assertFailsWith<UnresolvedOutcome> {
            inspect(source, target.copy(invocationId = "different-attempt"))
        }.code)
    }

    @Test fun workflowInputsHaveNoInventedProducerAndMustPrecedeTheActualConsumer() {
        for (embedded in listOf(false, true)) for (version in 1..2) {
            val observed = review(version, embedded, external = true)
            assertEquals(OperationOutcomeState.SATISFIED, observed.state, observed.toString())
            assertTrue(observed.results.single().resourceLineage.isEmpty())
            if (version == 2) assertEquals(listOf("alpha", "zulu"),
                observed.execution?.invocationTargets?.single()?.componentInputs)
        }
        fun reject(change: (OperationObservation) -> OperationObservation) {
            val altered = review(2, external = true) { claims ->
                claims.map { if (it.component == ResourceComponent.KEY) change(it) else it }
            }
            assertEquals(OperationOutcomeState.UNRESOLVED, altered.state, altered.toString())
        }
        reject { it.copy(invocationId = "unrelated") }
        reject { it.copy(observedAt = at(4)) }
        reject { it.copy(binding = "alpha", component = ResourceComponent.SCOPE) }
        reject { it.copy(path = listOf("field")) }
    }
}
