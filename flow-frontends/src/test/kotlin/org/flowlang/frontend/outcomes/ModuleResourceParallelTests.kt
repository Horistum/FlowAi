// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.io.File
import java.security.KeyPairGenerator
import java.security.Signature
import java.time.Instant
import java.util.Base64
import kotlin.io.path.createTempDirectory
import kotlin.io.path.createTempFile
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalCapabilityId
import org.flowlang.compiler.CanonicalConditionNode
import org.flowlang.compiler.CanonicalMatchNode
import org.flowlang.compiler.CanonicalDependencyEdge
import org.flowlang.compiler.CanonicalDependencyEvidence
import org.flowlang.compiler.CanonicalDependencyKind
import org.flowlang.compiler.CanonicalDependencyResolution
import org.flowlang.compiler.CanonicalExecutionGraph
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.requireAccepted
import org.flowlang.effects.CanonicalIntentEffectAuthority
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.FailureRegion
import org.flowlang.frontend.ai.FidelityRequirementState
import org.flowlang.frontend.ai.RecoveryFidelityEvaluator
import org.flowlang.frontend.ai.RequiredFailureDisposition
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.ModuleCapability
import org.flowlang.intent.StandardCapability
import org.flowlang.modules.ModuleRegistry

/** A module unknown to the planner. Its two lookups can independently return the same key. */
class ModuleResourceParallelTests {
    private val catalog = """
        kind: FlowModule
        name: census
        version: "1.0"
        description: Record specimens
        systemTypes:
          lab: {input: {}}
        actions:
    """.trimIndent() + listOf("inspect" to "reads", "amend" to "updates", "issue" to "creates", "archive" to "creates").joinToString("\n", prefix = "\n") { (name, bucket) ->
        val output = if (name == "issue") ", output: address" else ""
        """
            $name:
              kind: action
              operation: {name: ${name.uppercase()}, description: Handle a specimen}
              targetTypes: [lab]
              input: {locator: {type: map, required: true}}
              output: {address: {type: map, required: true}}
              effects: {$bucket: [{resource: sheet, parameter: locator$output}]}
              safety: {destructive: false}
        """.trimIndent().prependIndent("  ")
    }
    private val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDescriptors(listOf(catalog)))
    private fun compile(steps: String): CompilationResult {
        val file = createTempFile("census-", ".flow").toFile()
        return try {
            file.writeText("""
                version "1.0"
                use module "census" version "1.0"
                flow "collection" {
                  systems { system "site" { type: lab } }
                  steps { $steps }
                }
            """.trimIndent())
            FlowSourceFrontend(compiler).compile(file)
        } finally {
            file.delete()
        }
    }

    private fun rejected(steps: String, code: String = "RESOURCE_PARALLEL_CONFLICT") {
        val rejection = assertIs<CompilationResult.Rejected>(compile(steps)).rejection
        assertTrue(rejection.diagnostics.any { it.code == code }, rejection.diagnostics.toString())
    }

    private fun fork(first: String, second: String, failFast: Boolean = false) =
        """parallel failFast $failFast { branch "one" { $first } branch "two" { $second } }"""
    private fun key(value: String) = """{scope: "east", type: "sheet", key: "$value"}"""
    private val read = "census.inspect site { locator: ${key("a")} }"
    private val change = "census.amend site { locator: ${key("a")} }"

    @Test fun sharingRequiresAllArmsToOnlyReadEvenIfAliasesOrNestingHideAWritingArm() {
        compile(fork(read, read)).requireAccepted()
        compile(fork("$change $read", change.replace("east", "west"))).requireAccepted()
        rejected(fork(change, read))
        rejected(fork(read, change, failFast = true))
        rejected(fork(change, change))
        rejected(fork(fork(read, read), change))
        rejected("set dest = ${key("a")} " + fork(change.replace(key("a"), "dest"), read))
        rejected("$read -> origin " + fork(change, read).replace(key("a"), "origin.address"))
    }

    @Test fun theJoinRetainsFactsEstablishedByIndependentArms() {
        val other = read.replace("east", "west")
        val fresh = read.replace("inspect", "archive")
        rejected(fork(fresh, other) + " $fresh", "RESOURCE_ALREADY_PRESENT")
        rejected(fork(other, fresh) + " $fresh", "RESOURCE_ALREADY_PRESENT")
    }

    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private fun at(offset: Int) = now.minusSeconds(100L - offset).toString()
    private val keys = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    private val capture = "synthetic specimen record".toByteArray()
    private fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)
    private fun sign(data: Any, version: Int): SignedOperationObservation {
        val bytes = Json.mapper.writeValueAsBytes(data)
        val signer = Signature.getInstance("Ed25519").apply {
            initSign(keys.private)
            update(if (data is OperationRunObservation) OperationObservationAuthentication.runSigningBytes("reader", bytes, version)
                else OperationObservationAuthentication.signingBytes("reader", bytes, version))
        }
        return SignedOperationObservation("reader", encode(bytes), encode(signer.sign()), encode(capture))
    }

    private fun review(
        version: Int = 2,
        alias: Boolean = false,
        failFast: Boolean = true,
        failed: Boolean = false,
        mutate: (List<ObservedInvocation>) -> List<ObservedInvocation> = { it }
    ): OperationOutcomeReview {
        val root = createTempDirectory("census-run-").toFile()
        fun save(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        try {
            val allocation = version == 3
            val lookup = if (allocation) """census.issue site { locator: {scope: "east", type: "sheet"} }""" else read
            val unit = compile("""
                $lookup -> alpha
                ${lookup.replace(key("a"), key("b"))} -> beta
                parallel failFast $failFast {
                  branch "update" {
                    census.amend site { locator: alpha.address } -> edit
                    census.inspect site { locator: alpha.address } -> check
                  }
                  branch "lookup" { census.inspect site { locator: beta.address } -> consult }
                }
                census.inspect site { locator: alpha.address } -> joined
            """.trimIndent()).requireAccepted()
            val workflow = unit.graph.workflows.single().name
            val tasks = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { requireNotNull(it.resultName) }
            fun selector(id: String): RequirementSelector {
                val task = tasks.getValue(id)
                return RequirementSelector(ModuleCapability(requireNotNull(task.semantics.capability).value), workflow,
                    nodeId = task.id.value)
            }
            val outputs = mapOf("alpha" to "x", "beta" to if (alias) "x" else "y")
            val uses = if (allocation) outputs else mapOf("alpha" to "a", "beta" to "b")
            val target = uses + mapOf("edit" to "x", "check" to "x", "consult" to outputs.getValue("beta"), "joined" to "x")
            fun address(id: String) = ResourceIdentity("east", "sheet", id)
            val resources = if (allocation) outputs.map { (slot, id) ->
                OutcomeResource(id, disposition = ResourceDisposition.CREATED_IN_RUN, owner = "lab", creator = selector(slot),
                    allocation = ResourceAllocation("east", "sheet", slot, listOf("address"), id))
            } else target.values.distinct().map { id ->
                if (id == "x") OutcomeResource(id, address(id), ResourceDisposition.MANAGED, owner = "lab")
                else OutcomeResource(id, address(id), ResourceDisposition.SHARED)
            }
            val contract = OperationOutcomeRequirements(version, unit.graphDigest.value, "visit", "a".repeat(32), at(0), "curator",
                resources, target.map { (id, resource) ->
                    OperationOutcomeRequirement(id, selector(id), resource, "locator", postconditions = emptyMap(),
                        evidence = when {
                            failed && id == "consult" -> AttemptOutcomePolicy(ExpectedOperationStatus.FAILED)
                            failed && id in setOf("edit", "check", "joined") ->
                                AttemptOutcomePolicy(ExpectedOperationStatus.SUCCEEDED, OperationPresence.WHEN_REACHED)
                            else -> AttemptOutcomePolicy(ExpectedOperationStatus.SUCCEEDED)
                        })
                }, RunEvidenceRequirement(workflow, if (failed) ExpectedOperationStatus.FAILED else ExpectedOperationStatus.SUCCEEDED))
            val requests = OperationOutcomeReader.requirements(save("requirements.json", contract))
            fun event(id: String, start: Int, end: Int) = ObservedInvocation(id, tasks.getValue(id).id.value, 1,
                at(start), at(end), ObservationStatus.SUCCEEDED)
            // The longest arm appears first in the ledger. Only the local order is meaningful.
            val events = mutate(listOf(event("alpha", 1, 2), event("beta", 2, 3), event("consult", 4, 10),
                event("edit", 3, 5), event("check", 6, 7), event("joined", 10, 12)))
            val digest = OperationOutcomeReader.sha256(capture)
            val run = OperationRunObservation(version, "history", requests.source.sha256, contract.graphDigest, contract.runId,
                contract.challenge, workflow, contract.startedAt, at(50), true,
                if (failed) ObservationStatus.FAILED else ObservationStatus.SUCCEEDED, if (failed) "lost" else null,
                sourceSha256 = digest, sourceSizeBytes = capture.size, invocations = events)
            val claims = events.flatMap { event ->
                val id = event.id
                val resource = target.getValue(id)
                val result = OperationObservation(version, "result-$id", requests.source.sha256, contract.graphDigest,
                    contract.runId, contract.challenge, ObservationKind.RESULT, event.status, event.nodeId, address(resource),
                    event.completedAt, digest, capture.size, invocationId = id,
                    resourceId = if (allocation) resource else null, instanceId = if (allocation) "item-$resource" else null)
                buildList {
                    add(result)
                    val output = outputs[id]
                    if (output != null) {
                        val slot = result.copy(resource = address(output), binding = id, path = listOf("address"))
                        add(slot.copy(id = "binding-$id", kind = ObservationKind.BINDING))
                        if (allocation) {
                            add(slot.copy(id = "allocation-$id", kind = ObservationKind.ALLOCATION))
                            add(result.copy(id = "creation-$id", kind = ObservationKind.CREATION, created = true))
                        }
                    }
                    if (id == "edit" || allocation && output != null)
                        add(result.copy(id = "owner-$id", kind = ObservationKind.OWNERSHIP, owner = "lab",
                            observedAt = if (id == "edit") event.startedAt else event.completedAt))
                }
            }
            val bundle = OperationObservationBundle(version, claims.reversed().map { sign(it, version) }, sign(run, version))
            val grant = ObservationGrant("reader", encode(keys.public.encoded), listOf("east"), listOf("sheet"),
                claims.map { it.kind }.distinct(), listOf(workflow))
            return OperationOutcomeReviewer.evaluate(unit, requests,
                OperationOutcomeReader.observations(save("bundle.json", bundle)),
                OperationOutcomeReader.trust(save("trust.json", OperationObservationTrust(version, listOf(grant)))), now)
        } finally {
            root.deleteRecursively()
        }
    }

    private fun OperationOutcomeReview.reject(code: String) {
        assertTrue(state != OperationOutcomeState.SATISFIED, toString())
        assertTrue(code in diagnostics || results.any { it.code == code }, toString())
    }

    @Test fun aSignedForkAllowsArbitraryInterleavingAndOverlapBetweenIndependentArms() {
        for (version in 2..3) {
            val result = review(version)
            assertEquals(OperationOutcomeState.SATISFIED, result.state, result.toString())
            val targets = result.execution!!.invocationTargets
            val branches = targets.filter { it.parallelPath.isNotEmpty() }
            assertEquals(3, branches.size)
            assertEquals(1, branches.flatMap { it.parallelPath.keys }.distinct().size)
            assertEquals(listOf(0, 0, 1), branches.map { it.parallelPath.values.single() }.sorted())
            val interleaved = review(version) { it.toMutableList().apply { add(3, removeAt(2)) } }
            assertEquals(OperationOutcomeState.SATISFIED, interleaved.state, interleaved.toString())
        }
    }

    @Test fun matchingDynamicKeysConflictEvenWhenTheObservedScheduleHappenedToSerializeTheArms() {
        review(alias = true).reject("OUTCOME_RESOURCE_PARALLEL_CONFLICT")
        review(alias = true) { events ->
            events.map { if (it.id == "consult") it.copy(startedAt = at(8)) else it }
        }.reject("OUTCOME_RESOURCE_PARALLEL_CONFLICT")
    }

    @Test fun noInvocationMayJumpTheForkItsOwnPredecessorOrTheJoin() {
        for ((id, time) in listOf("edit" to 2, "check" to 4, "joined" to 9))
            review { events -> events.map { if (it.id == id) it.copy(startedAt = at(time)) else it } }
                .reject("OUTCOME_INVOCATION_TIME")
        review { events -> events.filterNot { it.id == "consult" } }.reject("OUTCOME_INVOCATION_MISSING")
        review { events -> events.map {
            if (it.id == "consult") it.copy(status = ObservationStatus.FAILED, errorId = "aborted") else it
        } }.reject("OUTCOME_EXTRA_INVOCATION")
    }

    @Test fun anInterruptedArmRequiresSignedEvidenceForAllUnstartedWork() {
        fun attempt(version: Int, fast: Boolean, retained: Set<String>, cancelled: Set<String>, end: Int = 4) =
            review(version, failFast = fast, failed = true) { events ->
                val ids = events.associate { it.id to it.nodeId }
                events.filter { it.id in setOf("alpha", "beta", "consult") + retained }.map {
                    if (it.id == "consult") it.copy(status = ObservationStatus.FAILED, errorId = "lost",
                        completedAt = at(end), cancelledNodeIds = cancelled.map(ids::getValue)) else it
                }
            }
        for (version in 2..3) {
            val suffix = setOf("edit", "check")
            val full = attempt(version, true, emptySet(), suffix)
            assertEquals(OperationOutcomeState.SATISFIED, full.state, full.toString())
            val execution = requireNotNull(full.execution)
            assertEquals(ObservationStatus.FAILED, execution.status)
            assertTrue(full.results.filter { it.id in suffix + "joined" }.all { it.code == "OUTCOME_NOT_REACHED" })
            assertEquals(listOf("alpha", "beta"), full.lifecycle.map { it.invocationId })
            val targets = execution.invocationTargets.filter { it.parallelPath.isNotEmpty() }
            assertEquals(3, targets.size)
            assertTrue(targets.all { it.failFastForks == it.parallelPath.keys.toList() })
            // An in-flight operation may complete after the failure, but a new one cannot start.
            val partial = attempt(version, true, setOf("edit"), setOf("check"))
            assertEquals(OperationOutcomeState.SATISFIED, partial.state, partial.toString())
            assertEquals("edit", partial.lifecycle.last().invocationId)
            attempt(version, true, suffix, emptySet()).reject("OUTCOME_CANCELLATION_UNCONFIRMED")
            attempt(version, true, emptySet(), setOf("edit")).reject("OUTCOME_CANCELLATION_UNCONFIRMED")
            attempt(version, true, emptySet(), suffix + "joined").reject("OUTCOME_CANCELLATION_UNCONFIRMED")
            attempt(version, false, emptySet(), suffix).reject("OUTCOME_CANCELLATION_UNCONFIRMED")
            val waited = attempt(version, false, suffix, emptySet())
            assertEquals(OperationOutcomeState.SATISFIED, waited.state, waited.toString())
        }
    }

    private fun trace(graph: CanonicalExecutionGraph, events: List<ObservedInvocation>) = RunTraceReviewer(graph,
        OperationRunObservation(2, "trace", "a".repeat(64), "b".repeat(64), "run", "a".repeat(32),
            graph.workflows.single().name, at(0), at(50), true, ObservationStatus.SUCCEEDED,
            sourceSha256 = OperationOutcomeReader.sha256(capture), sourceSizeBytes = capture.size, invocations = events)
    ).verify()

    @Test fun portableNestedForksUseStructuralAncestryAndIsolateBranchOutputs() {
        val nested = fork("$read -> first", "$read -> second")
        val parallel = fork("$nested $read -> local", "$read -> sibling")
        val graph = compile("$read -> outside $parallel $read -> joined").requireAccepted().graph
        val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { requireNotNull(it.resultName) }
        fun edge(from: String, to: String) = CanonicalDependencyEdge(tasks.getValue(from).id, tasks.getValue(to).id,
            CanonicalDependencyKind.VALUE, from, evidence = CanonicalDependencyEvidence.DATA_REFERENCE,
            resolution = CanonicalDependencyResolution.RESOLVED)
        // The run verifier consumes canonical structure independently of the frontend.
        // Inject cross-arm and out-of-scope edges even though source validation rejects both.
        val portable = graph.copy(
            nodes = graph.nodes.map { task ->
                if (task !is CanonicalTaskNode) task else task.copy(semantics = task.semantics.copy(
                    capability = CanonicalCapabilityId(StandardCapability.VERIFY.name),
                    parameters = mapOf("resource" to key("a")),
                    effects = CanonicalIntentEffectAuthority.effectsFor(StandardCapability.VERIFY)))
            },
            dependencyEdges = listOf(edge("outside", "second"), edge("first", "second"), edge("first", "local"),
                edge("local", "sibling"), edge("local", "joined"), edge("outside", "joined"))
        )
        fun event(id: String, start: Int, end: Int) = ObservedInvocation(id, tasks.getValue(id).id.value, 1,
            at(start), at(end), ObservationStatus.SUCCEEDED)
        val events = listOf(event("outside", 1, 2), event("first", 2, 4), event("sibling", 3, 10),
            event("second", 3, 6), event("local", 6, 8), event("joined", 10, 11))
        val review = trace(portable, events)
        fun source(to: String, from: String) = review.producerFor(to, tasks.getValue(from).id.value)?.id
        assertEquals("outside", source("second", "outside"))
        assertEquals("outside", source("joined", "outside"))
        assertNull(source("second", "first"))
        assertNull(source("local", "first"))
        assertNull(source("sibling", "local"))
        assertNull(source("joined", "local"))
        assertTrue(review.unorderedInvocations("first", "second"))
        assertTrue(review.unorderedInvocations("second", "sibling"))
        assertTrue(review.unorderedInvocations("sibling", "local"))
        assertFalse(review.unorderedInvocations("first", "local"))
        assertFalse(review.unorderedInvocations("sibling", "joined"))
        val early = events.map { if (it.id == "local") it.copy(startedAt = at(5)) else it }
        assertEquals("OUTCOME_INVOCATION_TIME", assertFailsWith<UnresolvedOutcome> { trace(portable, early) }.code)
    }

    @Test fun retriesKeepTheirOwnClockInsideTheForkAndCannotCancelAfterRecovery() {
        val retry = """retry { max: 2 delay: "1s" backoff: fixed } { $read -> lookup }"""
        val graph = compile(fork(retry, "$read -> sibling", true)).requireAccepted().graph
        val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.resultName }
        val lookup = tasks.getValue("lookup").id.value
        val sibling = tasks.getValue("sibling").id.value
        val first = ObservedInvocation("lost", lookup, 1, at(1), at(2), ObservationStatus.FAILED, "missing")
        val last = ObservedInvocation("found", lookup, 2, at(3), at(4), ObservationStatus.SUCCEEDED)
        val parallel = ObservedInvocation("other", sibling, 1, at(1), at(15), ObservationStatus.SUCCEEDED)
        val result = trace(graph, listOf(first, parallel, last))
        assertTrue(result.unorderedInvocations("other", "found"))
        assertFalse(result.unorderedInvocations("lost", "found"))
        assertEquals("OUTCOME_RETRY_DELAY", assertFailsWith<UnresolvedOutcome> {
            trace(graph, listOf(first, parallel, last.copy(startedAt = at(2))))
        }.code)
        assertEquals("OUTCOME_CANCELLATION_UNCONFIRMED", assertFailsWith<UnresolvedOutcome> {
            trace(graph, listOf(first.copy(cancelledNodeIds = listOf(sibling)), last))
        }.code)
    }

    @Test fun catchingAnErrorInAnArmDoesNotTerminateOrCancelItsSibling() {
        val retried = """retry { max: 1 delay: "1s" backoff: fixed } { $read -> body }"""
        val region = "try { set flag = true $retried } on error { $read -> handler }"
        val graph = compile(fork(region, "$read -> sibling", true)).requireAccepted().graph
        val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.resultName }
        fun event(name: String, start: Int, end: Int) = ObservedInvocation(name, tasks.getValue(name).id.value, 1,
            at(start), at(end), ObservationStatus.SUCCEEDED)
        val failed = event("body", 1, 2).copy(status = ObservationStatus.FAILED, errorId = "absent")
        val handled = event("handler", 3, 5).copy(causedBy = failed.id)
        val sibling = event("sibling", 6, 8)
        val result = trace(graph, listOf(failed, handled, sibling))
        assertEquals(RecoveryPath.RECOVERED, result.recoveries.values.single().path)
        fun select(id: String) = tasks.getValue(id).let {
            RequirementSelector(ModuleCapability(requireNotNull(it.semantics.capability).value), nodeId = it.id.value)
        }
        val check = FailureRegion(listOf(select("body")), listOf(select("handler")), RequiredFailureDisposition.RECOVER)
        val fidelity = RecoveryFidelityEvaluator(graph)
        assertEquals(FidelityRequirementState.REVIEW_REQUIRED, fidelity.evaluate(check).first)
        val (state, matched) = fidelity.runRegion(check)
        assertEquals(FidelityRequirementState.SATISFIED, state)
        assertEquals(result.recoveries.keys.single(), matched?.id?.value)
        assertEquals(FidelityRequirementState.VIOLATED,
            fidelity.runRegion(check.copy(handler = listOf(select("sibling")))).first)
        assertTrue(result.unorderedInvocations(handled.id, sibling.id))
        assertEquals("OUTCOME_CANCELLATION_UNCONFIRMED", assertFailsWith<UnresolvedOutcome> {
            trace(graph, listOf(failed.copy(cancelledNodeIds = listOf(sibling.nodeId)), handled))
        }.code)
        assertEquals("OUTCOME_INVOCATION_PATH", assertFailsWith<UnresolvedOutcome> {
            trace(graph, listOf(failed, handled.copy(causedBy = null), sibling))
        }.code)
    }

    @Test fun aTaskResultGuardRetainsStructuralOrderWithoutAddingAnUnsupportedDependency() {
        val graph = compile("$read -> sample if sample.address exists { $read -> next }").requireAccepted().graph
        val choice = graph.nodes.filterIsInstance<CanonicalConditionNode>().single()
        assertFalse(graph.dependencyEdges.any { it.targetNodeId == choice.id })
        val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.resultName }
        val events = listOf(
            ObservedInvocation("lookup", tasks.getValue("sample").id.value, 1, at(1), at(2), ObservationStatus.SUCCEEDED),
            ObservedInvocation("choose", choice.id.value, 1, at(2), at(3), ObservationStatus.SUCCEEDED, branchIndex = 0),
            ObservedInvocation("use", tasks.getValue("next").id.value, 1, at(3), at(4), ObservationStatus.SUCCEEDED)
        )
        trace(graph, events)
        assertEquals("OUTCOME_INVOCATION_PATH", assertFailsWith<UnresolvedOutcome> {
            trace(graph, events.drop(1))
        }.code)
    }

    @Test fun existenceGuardsDoNotImposeAnUnconditionalReadOfAPartialLocal() {
        for (predicate in listOf("marker exists", "marker exists and marker")) {
            val graph = compile("if false { set marker = true } if $predicate { $read }").requireAccepted().graph
            val guards = graph.nodes.filterIsInstance<CanonicalConditionNode>()
            val events = guards.mapIndexed { index, node ->
                ObservedInvocation("choice$index", node.id.value, 1, at(index), at(index + 1),
                    ObservationStatus.SUCCEEDED, branchIndex = 1)
            }
            assertEquals(2, guards.size)
            assertFalse(graph.dependencyEdges.any { it.targetNodeId == guards.last().id &&
                it.kind == CanonicalDependencyKind.VALUE && it.channel == "marker" })
            trace(graph, events)
        }
    }

    @Test fun signedChoiceDoesNotAuthorizeAnImpossibleOrUnobservedArm() {
        val yes = "$read -> yes"
        val no = "$read -> no"
        val cases = listOf(
            "if true { $yes } else { $no }" to 0,
            "set flag = false set alias = flag if alias { $no } else { $yes }" to 1,
            """match "sample" { when false { $no } when true { $yes } default { $read -> other } }""" to 1,
            """match "sample" { when enabled { $yes } when false { $no } default { $read -> other } }""" to 0
        )
        for ((source, index) in cases) {
            val graph = compile(source).requireAccepted().graph
            val choice = graph.nodes.single { it is CanonicalConditionNode || it is CanonicalMatchNode }
            // Decision guards are structural. Only the assignments read values through plan edges.
            assertFalse(graph.dependencyEdges.any { it.targetNodeId == choice.id })
            val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.resultName }
            val decision = ObservedInvocation("choose", choice.id.value, 1, at(1), at(2),
                ObservationStatus.SUCCEEDED, branchIndex = index)
            fun run(name: String) = ObservedInvocation("selected", tasks.getValue(name).id.value, 1,
                at(2), at(3), ObservationStatus.SUCCEEDED)
            trace(graph, listOf(decision, run("yes")))
            for (bad in listOf(
                listOf(run("yes")), listOf(decision, run("no")),
                listOf(decision.copy(branchIndex = null), run("yes")),
                listOf(decision.copy(branchIndex = 1 - index), run("no")),
                listOf(decision.copy(branchIndex = 255), run("yes")),
                listOf(decision, run("yes").copy(branchIndex = 0))
            )) assertFailsWith<UnresolvedOutcome> { trace(graph, bad) }
            if (choice is CanonicalMatchNode && index == 0) trace(graph, listOf(decision.copy(branchIndex = 2), run("other")))
            if (choice is CanonicalMatchNode && index == 1) assertFailsWith<UnresolvedOutcome> {
                trace(graph, listOf(decision.copy(branchIndex = 2), run("other")))
            }
        }
    }

    @Test fun retryAcceptsModuleDeclaredReadsButNeverReplaysMutationAsARead() {
        fun retry(step: String) {
            val graph = compile("""retry { max: 2 delay: "1s" backoff: fixed } { $step }""").requireAccepted().graph
            val task = graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
            trace(graph, listOf(
                ObservedInvocation("lost", task.id.value, 1, at(1), at(2), ObservationStatus.FAILED, "missing"),
                ObservedInvocation("found", task.id.value, 2, at(3), at(4), ObservationStatus.SUCCEEDED)
            ))
        }
        retry(read)
        assertEquals("OUTCOME_UNSUPPORTED_RUN_SHAPE", assertFailsWith<UnresolvedOutcome> { retry(change) }.code)
    }
}
