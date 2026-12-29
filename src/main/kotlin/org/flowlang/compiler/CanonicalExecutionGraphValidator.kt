// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.compiler

import org.flowlang.controls.ControlDecision
import org.flowlang.controls.ControlDecisionStatus
import org.flowlang.controls.ControlEvidenceStatus
import org.flowlang.controls.ControlRequirementScopeKind
import org.flowlang.controls.ControlRequirementSource
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ModuleEffectCanonicalizer
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.modules.ModuleOperation

data class CanonicalExecutionGraphIssue(
    val code: String,
    val location: String,
    val message: String
)

data class CanonicalExecutionGraphValidationReport(
    val valid: Boolean,
    val issues: List<CanonicalExecutionGraphIssue>
)

class InvalidCanonicalExecutionGraphException(
    val issues: List<CanonicalExecutionGraphIssue>
) : IllegalArgumentException(
    "Canonical execution graph is invalid: " +
        issues.joinToString { "${it.code} at ${it.location}: ${it.message}" }
)

object CanonicalExecutionGraphValidator {
    fun requireValid(build: CanonicalExecutionGraphBuild): CanonicalExecutionGraphValidationReport {
        val report = validate(build)
        if (!report.valid) throw InvalidCanonicalExecutionGraphException(report.issues)
        return report
    }

    fun validate(build: CanonicalExecutionGraphBuild): CanonicalExecutionGraphValidationReport {
        val graph = build.graph
        val issues = mutableListOf<CanonicalExecutionGraphIssue>()
        val workflowsById = graph.workflows.groupBy(CanonicalWorkflow::id)
        workflowsById.filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.workflow.duplicate", "workflows.$id", "Workflow '$id' is declared more than once.")
        }
        if (graph.workflows.isEmpty()) {
            issues += issue(
                "graph.workflow.missing",
                "workflows",
                "Canonical execution graph must declare at least one workflow."
            )
        }
        duplicateNames(graph.workflows.map(CanonicalWorkflow::name)).forEach { name ->
            issues += issue(
                "graph.workflow.name.duplicate",
                "workflows.$name",
                "Workflow name '$name' is declared more than once."
            )
        }
        val workflowIds = workflowsById.keys

        val nodesById = graph.nodes.groupBy(CanonicalExecutionNode::id)
        nodesById.filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.node.duplicate", "nodes.$id", "Node '$id' is declared more than once.")
        }
        val nodeById = nodesById.mapValues { (_, values) -> values.first() }
        graph.nodes.forEach { node ->
            if (node.workflow !in workflowIds) {
                issues += issue(
                    "graph.node.workflow.unknown",
                    "nodes.${node.id}.workflow",
                    "Node '${node.id}' references unknown workflow '${node.workflow}'."
                )
            }
            duplicateNames(node.semantics.outputs).forEach { output ->
                issues += issue(
                    "graph.node.output.duplicate",
                    "nodes.${node.id}.outputs.$output",
                    "Node '${node.id}' declares output '$output' more than once."
                )
            }
            duplicateNames(node.semantics.requiredCapabilities.map(CanonicalCapabilityId::value)).forEach { capability ->
                issues += issue(
                    "graph.node.capability.duplicate",
                    "nodes.${node.id}.requiredCapabilities.$capability",
                    "Node '${node.id}' declares capability '$capability' more than once."
                )
            }
        }

        val placements = linkedMapOf<CanonicalNodeId, MutableList<String>>()
        val failureRegionIds = mutableSetOf<String>()
        graph.workflows.forEach { workflow ->
            workflow.failurePolicy.handler?.let { handler ->
                if (!failureRegionIds.add(handler.id)) {
                    issues += issue(
                        "graph.workflow.failure-handler.duplicate",
                        "workflows.${workflow.id}.failurePolicy.handler.id",
                        "Workflow failure-handler region '${handler.id}' is declared more than once."
                    )
                }
                handler.nodeIds.forEachIndexed { index, id ->
                    placements.getOrPut(id) { mutableListOf() } +=
                        "workflows.${workflow.id}.failurePolicy.handler.nodeIds[$index]"
                    val handlerNode = nodeById[id]
                    if (handlerNode == null) {
                        issues += issue(
                            "graph.workflow.failure-handler.dangling",
                            "workflows.${workflow.id}.failurePolicy.handler.nodeIds[$index]",
                            "Workflow '${workflow.id}' references missing failure-handler node '$id'."
                        )
                    } else if (handlerNode.workflow != workflow.id) {
                        issues += issue(
                            "graph.workflow.failure-handler.crossing",
                            "workflows.${workflow.id}.failurePolicy.handler.nodeIds[$index]",
                            "Workflow '${workflow.id}' cannot own failure-handler node '$id' from '${handlerNode.workflow}'."
                        )
                    }
                    if (id in workflow.rootNodeIds) {
                        issues += issue(
                            "graph.workflow.failure-handler.root-overlap",
                            "workflows.${workflow.id}.failurePolicy.handler.nodeIds[$index]",
                            "Workflow failure-handler node '$id' cannot also be a normal workflow root."
                        )
                    }
                }
            }
            workflow.rootNodeIds.forEachIndexed { index, id ->
                placements.getOrPut(id) { mutableListOf() } += "workflows.${workflow.id}.rootNodeIds[$index]"
                val root = nodeById[id]
                if (root == null) {
                    issues += issue(
                        "graph.workflow.root.dangling",
                        "workflows.${workflow.id}.rootNodeIds[$index]",
                        "Workflow '${workflow.id}' references missing root node '$id'."
                    )
                } else if (root.workflow != workflow.id) {
                    issues += issue(
                        "graph.workflow.root.crossing",
                        "workflows.${workflow.id}.rootNodeIds[$index]",
                        "Workflow '${workflow.id}' cannot own root '$id' from '${root.workflow}'."
                    )
                }
            }
        }
        graph.nodes.forEach { node ->
            node.structuralChildren().forEachIndexed { index, child ->
                placements.getOrPut(child) { mutableListOf() } += "nodes.${node.id}.children[$index]"
                val childNode = nodeById[child]
                if (childNode == null) {
                    issues += issue(
                        "graph.structure.child.dangling",
                        "nodes.${node.id}.children[$index]",
                        "Node '${node.id}' references missing structural child '$child'."
                    )
                } else if (childNode.workflow != node.workflow) {
                    issues += issue(
                        "graph.structure.workflow.crossing",
                        "nodes.${node.id}.children[$index]",
                        "Node '${node.id}' cannot contain child '$child' from workflow '${childNode.workflow}'."
                    )
                }
            }
        }
        graph.nodes.forEach { node ->
            val locations = placements[node.id].orEmpty()
            when {
                locations.isEmpty() -> issues += issue(
                    "graph.node.unreachable",
                    "nodes.${node.id}",
                    "Node '${node.id}' is not owned by a workflow root or structural parent."
                )
                locations.size > 1 -> issues += issue(
                    "graph.node.multiple-membership",
                    "nodes.${node.id}",
                    "Node '${node.id}' has multiple structural owners: ${locations.joinToString()}."
                )
            }
        }
        val handlerTerminals = graph.nodes.filterIsInstance<CanonicalTryNode>().mapNotNull { region ->
            region.errorHandlerNodeIds.lastOrNull()?.takeIf { region.errorHandlerNodeIds.size > 1 }
        }.toSet()
        graph.nodes.filterIsInstance<CanonicalControlOperationNode>()
            .filter { it.operation == CanonicalControlOperationKind.RETHROW_CAUGHT_FAILURE }
            .filter { it.id !in handlerTerminals }.forEach { node ->
                issues += issue("graph.rethrow.scope.invalid", "nodes.${node.id}",
                    "Caught-failure transfer must be the terminal operation of a nonempty local error handler.")
            }
        validateStructuralAcyclic(graph, nodeById, issues)
        validateWorkflowFailureRegions(graph, nodeById, issues)

        duplicateNames(graph.inputs.map(CanonicalGraphInput::name)).forEach { name ->
            issues += issue("graph.input.duplicate", "inputs.$name", "Input '$name' is declared more than once.")
        }
        duplicateNames(graph.triggers.map(CanonicalGraphTrigger::id)).forEach { id ->
            issues += issue("graph.trigger.duplicate", "triggers.$id", "Trigger '$id' is declared more than once.")
        }
        graph.outputs.groupBy { output ->
            val workflow = output.sourceNodeId?.let { source -> nodeById[source]?.workflow }
            workflow to output.name
        }.filterValues { it.size > 1 }.keys.forEach { (workflow, name) ->
            issues += issue(
                "graph.output.duplicate",
                "outputs.${workflow?.value.orEmpty()}.$name",
                "Output '$name' is declared more than once in workflow '$workflow'."
            )
        }
        graph.triggers.forEach { trigger ->
            if (trigger.workflows.toSet().size != trigger.workflows.size) {
                issues += issue(
                    "graph.trigger.workflow.duplicate",
                    "triggers.${trigger.id}.workflows",
                    "Trigger '${trigger.id}' repeats a workflow route."
                )
            }
            trigger.workflows.forEach { workflow ->
                if (workflow !in workflowIds) {
                    issues += issue(
                        "graph.trigger.workflow.unknown",
                        "triggers.${trigger.id}.workflows",
                        "Trigger '${trigger.id}' references unknown workflow '$workflow'."
                    )
                }
            }
        }
        graph.outputs.forEach { output ->
            if (graph.workflows.size > 1 && output.sourceNodeId == null) {
                issues += issue(
                    "graph.output.workflow.unresolved",
                    "outputs.${output.name}.sourceNodeId",
                    "Multi-workflow output '${output.name}' must identify its owning source node."
                )
            }
            if (output.sourceNodeId != null && output.sourceNodeId !in nodeById) {
                issues += issue(
                    "graph.output.source.dangling",
                    "outputs.${output.name}.sourceNodeId",
                    "Output '${output.name}' references missing node '${output.sourceNodeId}'."
                )
            }
        }
        duplicateNames(graph.requiredCapabilities.map(CanonicalCapabilityId::value)).forEach { capability ->
            issues += issue(
                "graph.capability.duplicate",
                "requiredCapabilities.$capability",
                "Required capability '$capability' is declared more than once."
            )
        }

        validateEdges(graph, nodeById, issues)
        validateMerges(graph, nodeById, issues)
        validateOrderingAcyclic(graph, issues)
        validateControls(build, issues)
        graph.topologyRequirements.groupBy { it.id }.filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue(
                "graph.topology.duplicate",
                "topologyRequirements.$id",
                "Topology requirement '$id' is declared more than once."
            )
        }
        validateBindings(build, nodeById, issues)

        return CanonicalExecutionGraphValidationReport(
            valid = issues.isEmpty(),
            issues = issues.sortedWith(compareBy(CanonicalExecutionGraphIssue::location, CanonicalExecutionGraphIssue::code))
        )
    }

    private fun validateStructuralAcyclic(
        graph: CanonicalExecutionGraph,
        nodes: Map<CanonicalNodeId, CanonicalExecutionNode>,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        val visiting = mutableSetOf<CanonicalNodeId>()
        val visited = mutableSetOf<CanonicalNodeId>()
        fun visit(id: CanonicalNodeId): Boolean {
            if (id in visiting) return false
            if (id in visited) return true
            val node = nodes[id] ?: return true
            visiting += id
            for (child in node.structuralChildren()) if (!visit(child)) return false
            visiting -= id
            visited += id
            return true
        }
        graph.workflows.flatMap { workflow ->
            workflow.rootNodeIds + workflow.failurePolicy.handler?.nodeIds.orEmpty()
        }.forEach { root ->
            if (!visit(root)) {
                issues += issue(
                    "graph.structure.cycle",
                    "workflows",
                    "Canonical execution graph contains a structural cycle involving '$root'."
                )
                return
            }
        }
    }

    private fun validateWorkflowFailureRegions(
        graph: CanonicalExecutionGraph,
        nodes: Map<CanonicalNodeId, CanonicalExecutionNode>,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        fun closure(roots: List<CanonicalNodeId>): Set<CanonicalNodeId> {
            val result = linkedSetOf<CanonicalNodeId>()
            fun visit(id: CanonicalNodeId) {
                if (!result.add(id)) return
                nodes[id]?.structuralChildren().orEmpty().forEach(::visit)
            }
            roots.forEach(::visit)
            return result
        }

        graph.workflows.forEach { workflow ->
            val normalRegion = closure(workflow.rootNodeIds)
            val failureRegion = closure(workflow.failurePolicy.handler?.nodeIds.orEmpty())
            (normalRegion intersect failureRegion).forEach { nodeId ->
                issues += issue(
                    "graph.workflow.failure-handler.region-overlap",
                    "workflows.${workflow.id}.failurePolicy.handler",
                    "Node '$nodeId' cannot belong to both normal and workflow-failure regions."
                )
            }
            if (failureRegion.isEmpty()) return@forEach

            graph.dependencyEdges.forEachIndexed { index, edge ->
                val source = edge.sourceNodeId
                val target = edge.targetNodeId
                if (
                    source != null &&
                    ((source in normalRegion && target in failureRegion) ||
                        (source in failureRegion && target in normalRegion))
                ) {
                    issues += issue(
                        "graph.workflow.failure-handler.edge-crossing",
                        "dependencyEdges[$index]",
                        "Dependency edge cannot cross between normal and workflow-failure regions."
                    )
                }
                edge.candidates.forEach { candidate ->
                    if (
                        (candidate in normalRegion && target in failureRegion) ||
                        (candidate in failureRegion && target in normalRegion)
                    ) {
                        issues += issue(
                            "graph.workflow.failure-handler.candidate-crossing",
                            "dependencyEdges[$index].candidates",
                            "Dependency candidate cannot cross between normal and workflow-failure regions."
                        )
                    }
                }
            }
            graph.outputs.forEach { output ->
                if (output.sourceNodeId in failureRegion) {
                    issues += issue(
                        "graph.workflow.failure-handler.output",
                        "outputs.${output.name}.sourceNodeId",
                        "Workflow failure-handler values cannot be published as normal workflow outputs."
                    )
                }
            }
        }
    }

    private fun validateEdges(
        graph: CanonicalExecutionGraph,
        nodes: Map<CanonicalNodeId, CanonicalExecutionNode>,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        val seen = mutableSetOf<List<String?>>()
        graph.dependencyEdges.forEachIndexed { index, edge ->
            val location = "dependencyEdges[$index]"
            if (edge.targetNodeId !in nodes) {
                issues += issue("graph.edge.target.dangling", "$location.targetNodeId", "Dependency edge references missing target '${edge.targetNodeId}'.")
            }
            edge.sourceNodeId?.let { source ->
                if (source !in nodes) {
                    issues += issue("graph.edge.source.dangling", "$location.sourceNodeId", "Dependency edge references missing source '$source'.")
                } else if (nodes[source]?.workflow != nodes[edge.targetNodeId]?.workflow) {
                    issues += issue(
                        "graph.edge.workflow.crossing",
                        "$location.sourceNodeId",
                        "Dependency edge cannot cross workflow ownership without an explicit inter-workflow contract."
                    )
                }
                if (source == edge.targetNodeId) {
                    issues += issue("graph.edge.self", location, "Dependency edge '${edge.targetNodeId}' cannot point to itself.")
                }
            }
            edge.candidates.forEach { candidate ->
                if (candidate !in nodes) {
                    issues += issue("graph.edge.candidate.dangling", "$location.candidates", "Dependency edge candidate '$candidate' does not exist.")
                } else if (nodes[candidate]?.workflow != nodes[edge.targetNodeId]?.workflow) {
                    issues += issue(
                        "graph.edge.candidate.workflow.crossing",
                        "$location.candidates",
                        "Dependency candidate '$candidate' crosses workflow ownership."
                    )
                }
            }
            edge.path.forEach { pathNode ->
                if (pathNode !in nodes) {
                    issues += issue("graph.edge.path.dangling", "$location.path", "Dependency evidence path references missing node '$pathNode'.")
                } else if (nodes[pathNode]?.workflow != nodes[edge.targetNodeId]?.workflow) {
                    issues += issue(
                        "graph.edge.path.workflow.crossing",
                        "$location.path",
                        "Dependency evidence path node '$pathNode' crosses workflow ownership."
                    )
                }
            }
            val key = listOf(
                edge.sourceNodeId?.value,
                edge.targetNodeId.value,
                edge.kind.name,
                edge.channel,
                edge.stateLifetime?.name,
                edge.evidence.name,
                edge.resolution.name
            )
            if (!seen.add(key)) {
                issues += issue("graph.edge.duplicate", location, "Canonical dependency relation is declared more than once.")
            }
        }
    }

    private fun validateMerges(
        graph: CanonicalExecutionGraph,
        nodes: Map<CanonicalNodeId, CanonicalExecutionNode>,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        graph.valueMerges.groupBy(CanonicalValueMerge::id).filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.merge.duplicate", "valueMerges.$id", "Merge '$id' is declared more than once.")
        }
        graph.valueMerges.groupBy(CanonicalValueMerge::targetNodeId).filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.merge.target.duplicate", "valueMerges.$id", "Node '$id' owns more than one merge contract.")
        }
        graph.valueMerges.forEachIndexed { index, merge ->
            val location = "valueMerges[$index]"
            val target = nodes[merge.targetNodeId]
            if (target == null) {
                issues += issue("graph.merge.target.dangling", "$location.targetNodeId", "Merge target '${merge.targetNodeId}' does not exist.")
                return@forEachIndexed
            }
            if (target.workflow != merge.workflow) {
                issues += issue("graph.merge.workflow.mismatch", "$location.workflow", "Merge workflow does not match its target node.")
            }
            if (target !is CanonicalControlOperationNode || target.operation != CanonicalControlOperationKind.SET) {
                issues += issue("graph.merge.target.invalid", "$location.targetNodeId", "Merge target must be one canonical SET node.")
            }
            if (target is CanonicalControlOperationNode && target.operation == CanonicalControlOperationKind.SET) {
                val expectedDetail =
                    "${merge.resultBinding} = merge(${merge.inputs.map { it.binding }.sorted().joinToString(", ")})"
                if (target.detail != expectedDetail) {
                    issues += issue(
                        "graph.merge.target.detail.mismatch",
                        "$location.targetNodeId",
                        "Merge target detail must be the canonical projection of its typed merge contract."
                    )
                }
            }
            val inputTypes = merge.inputs.map(CanonicalValueMergeInput::valueType)
            val knownInputTypes = inputTypes.filterNotNull().distinct()
            if (knownInputTypes.size > 1) {
                issues += issue(
                    "graph.merge.type.incompatible",
                    "$location.inputs",
                    "Merge inputs carry incompatible canonical value types."
                )
            }
            val derivedType = knownInputTypes.singleOrNull()
                ?.takeIf { candidate -> inputTypes.all { inputType -> inputType == candidate } }
            if (merge.valueType != derivedType) {
                issues += issue(
                    "graph.merge.type.mismatch",
                    "$location.valueType",
                    "Merge result type must be derived only when every input has the same known type."
                )
            }
            merge.inputs.forEachIndexed { inputIndex, input ->
                val producer = nodes[input.producerNodeId]
                if (producer == null) {
                    issues += issue("graph.merge.input.dangling", "$location.inputs[$inputIndex].producerNodeId", "Merge input producer '${input.producerNodeId}' does not exist.")
                } else if (producer.workflow != merge.workflow) {
                    issues += issue("graph.merge.input.workflow.crossing", "$location.inputs[$inputIndex].producerNodeId", "Merge input crosses workflow ownership.")
                }
                val valueEdge = graph.dependencyEdges.any { edge ->
                    edge.sourceNodeId == input.producerNodeId &&
                        edge.targetNodeId == merge.targetNodeId &&
                        edge.kind == CanonicalDependencyKind.VALUE &&
                        edge.channel == input.binding &&
                        edge.evidence == CanonicalDependencyEvidence.DATA_REFERENCE &&
                        edge.resolution == CanonicalDependencyResolution.RESOLVED
                }
                if (!valueEdge) {
                    issues += issue("graph.merge.edge.value.missing", "$location.inputs[$inputIndex]", "Merge input '${input.binding}' has no exact VALUE edge to its merge node.")
                }
                val orderingEdge = graph.dependencyEdges.any { edge ->
                    edge.sourceNodeId == input.producerNodeId &&
                        edge.targetNodeId == merge.targetNodeId &&
                        edge.kind == CanonicalDependencyKind.ORDERING &&
                        edge.evidence == CanonicalDependencyEvidence.DATA_REFERENCE &&
                        edge.resolution == CanonicalDependencyResolution.RESOLVED
                }
                if (!orderingEdge) {
                    issues += issue("graph.merge.edge.ordering.missing", "$location.inputs[$inputIndex]", "Merge input '${input.binding}' has no ordering edge to its merge node.")
                }
            }
            val allowedValueEdges = merge.inputs.map { it.producerNodeId to it.binding }.toSet()
            graph.dependencyEdges.filter { edge ->
                edge.targetNodeId == merge.targetNodeId &&
                    edge.kind == CanonicalDependencyKind.VALUE &&
                    edge.evidence == CanonicalDependencyEvidence.DATA_REFERENCE
            }.forEach { edge ->
                if ((edge.sourceNodeId to edge.channel) !in allowedValueEdges) {
                    issues += issue("graph.merge.edge.value.unowned", location, "Merge target carries a VALUE edge not owned by its typed merge contract.")
                }
            }
        }
    }

    private fun validateOrderingAcyclic(
        graph: CanonicalExecutionGraph,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        val adjacency = graph.dependencyEdges
            .filter {
                it.kind == CanonicalDependencyKind.ORDERING &&
                    it.resolution == CanonicalDependencyResolution.RESOLVED &&
                    it.sourceNodeId != null
            }
            .groupBy { requireNotNull(it.sourceNodeId) }
            .mapValues { (_, edges) -> edges.map(CanonicalDependencyEdge::targetNodeId) }
        val visiting = mutableSetOf<CanonicalNodeId>()
        val visited = mutableSetOf<CanonicalNodeId>()
        fun visit(id: CanonicalNodeId): Boolean {
            if (id in visiting) return false
            if (id in visited) return true
            visiting += id
            for (next in adjacency[id].orEmpty()) if (!visit(next)) return false
            visiting -= id
            visited += id
            return true
        }
        for (node in graph.nodes) {
            if (!visit(node.id)) {
                issues += issue(
                    "graph.dependency.ordering.cycle",
                    "dependencyEdges",
                    "Canonical ordering dependencies contain a cycle involving '${node.id}'."
                )
                return
            }
        }
    }

    private fun validateControls(
        build: CanonicalExecutionGraphBuild,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        val graph = build.graph
        val duplicateRequirements = graph.controlRequirements.groupBy { it.id }.filterValues { it.size > 1 }.keys
        duplicateRequirements.forEach { id ->
            issues += issue("graph.control.requirement.duplicate", "controlRequirements.$id", "Control requirement '$id' is declared more than once.")
        }
        val duplicateEvidence = graph.controlEvidence.groupBy { it.requirementId }.filterValues { it.size > 1 }.keys
        duplicateEvidence.forEach { id ->
            issues += issue("graph.control.evidence.duplicate", "controlEvidence.$id", "Control requirement '$id' has more than one evidence record.")
        }
        val requirements = graph.controlRequirements.map { it.id }.toSet()
        val danglingEvidence = graph.controlEvidence.filter { it.requirementId !in requirements }
        danglingEvidence.forEach { evidence ->
            issues += issue("graph.control.evidence.dangling", "controlEvidence.${evidence.requirementId}", "Control evidence references unknown requirement '${evidence.requirementId}'.")
        }
        graph.controlRequirements.filter { requirement ->
            requirement.source == ControlRequirementSource.CANONICAL_CAPABILITY &&
                requirement.scope.kind == ControlRequirementScopeKind.INTENT
        }.forEach { requirement ->
            issues += issue(
                "graph.control.scope.contradictory",
                "controlRequirements.${requirement.id}.scope",
                "Capability-only control requirement '${requirement.id}' must retain authored operation scope."
            )
        }
        if (duplicateRequirements.isNotEmpty() || duplicateEvidence.isNotEmpty() || danglingEvidence.isNotEmpty()) return

        val expectedDecision = deriveControlDecision(graph)
        if (build.bindings.programMetadata.controlDecision != expectedDecision) {
            issues += issue(
                "graph.control.decision.drift",
                "controlDecision",
                "Control decision must be derived from the exact graph requirements and evidence."
            )
        }
    }

    /** Independent consistency oracle; it intentionally does not call the planning Authority. */
    private fun deriveControlDecision(graph: CanonicalExecutionGraph): ControlDecision {
        val evidenceById = graph.controlEvidence.associateBy { it.requirementId }
        val blocking = mutableListOf<String>()
        val pending = mutableListOf<String>()
        graph.controlRequirements.forEach { requirement ->
            when (evidenceById[requirement.id]?.status ?: ControlEvidenceStatus.UNKNOWN) {
                ControlEvidenceStatus.SATISFIED -> Unit
                ControlEvidenceStatus.UNSATISFIED,
                ControlEvidenceStatus.UNKNOWN -> blocking += requirement.id
                ControlEvidenceStatus.DYNAMIC -> pending += requirement.id
            }
        }
        return when {
            blocking.isNotEmpty() -> ControlDecision(
                status = ControlDecisionStatus.BLOCKED,
                blockingRequirementIds = blocking.sorted(),
                pendingRequirementIds = pending.sorted()
            )
            pending.isNotEmpty() -> ControlDecision(
                status = ControlDecisionStatus.PENDING,
                pendingRequirementIds = pending.sorted()
            )
            else -> ControlDecision(ControlDecisionStatus.ALLOWED)
        }
    }

    /** The graph may arrive from a plan projection without an installed module inventory. */
    private fun resourceBindingError(node: CanonicalExecutionNode, owner: String?): String? {
        val semantics = node.semantics
        val effects = semantics.effects
        if (effects.none { it.resourceBinding != null }) return null
        val capability = semantics.capability?.value
        if (node !is CanonicalTaskNode || capability == null || !ModuleOperation.validName(capability) ||
            capability.substringBefore(':') != owner) return "requires its declared operation owner"
        val feature = ModuleOperation.featureFor(capability)
        if (semantics.requiredCapabilities.none { it.value == feature }) return "omits its operation feature"
        if (!semantics.safety.destructive && effects.any { it.operation == EffectOperation.DELETE })
            return "omits destructive classification for deletion"
        if (semantics.safety.destructive && effects.all { it.operation == EffectOperation.READ })
            return "describes a destructive task using only reads"
        if (effects.distinct().size != effects.size) return "duplicates a resource effect"
        val roles = effects.map { effect ->
            val role = effect.resourceBinding ?: return "mixes bound and unbound effects"
            if (!ModuleEffectCanonicalizer.isDeclaredProjection(effect)) return "changes the declared effect semantics"
            if (role.parameter !in semantics.parameters ||
                role.scopeParameter?.let { it !in semantics.parameters } == true)
                return "references a missing resource parameter"
            if (role.outputField() != null && !role.exposesOutput(node.resultName, semantics.outputs))
                return "does not expose the declared resource output"
            role to effect.resource
        }
        return ResourceOperandBinding.conflict(roles)
    }

    private fun validateBindings(
        build: CanonicalExecutionGraphBuild,
        nodes: Map<CanonicalNodeId, CanonicalExecutionNode>,
        issues: MutableList<CanonicalExecutionGraphIssue>
    ) {
        val bindings = build.bindings
        val taskIds = nodes.values.filterIsInstance<CanonicalTaskNode>().map(CanonicalTaskNode::id).toSet()
        val bindingsById = bindings.tasks.groupBy(CanonicalTaskBinding::nodeId)
        bindingsById.filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.binding.duplicate", "bindings.tasks.$id", "Task '$id' has more than one implementation binding.")
        }
        for ((id, node) in nodes) {
            val owner = bindingsById[id]?.singleOrNull()?.module
            resourceBindingError(node, owner)?.let { reason ->
                issues += issue("graph.resource.binding.invalid", "nodes.$id.effects", "Node '$id' $reason.")
            }
        }
        val bindingIds = bindingsById.keys
        (taskIds - bindingIds).forEach { id ->
            issues += issue("graph.binding.missing", "bindings.tasks.$id", "Canonical task '$id' has no implementation binding.")
        }
        (bindingIds - taskIds).forEach { id ->
            issues += issue("graph.binding.orphan", "bindings.tasks.$id", "Implementation binding '$id' does not reference a canonical task.")
        }
        bindings.tasks.forEach { binding ->
            val node = nodes[binding.nodeId] as? CanonicalTaskNode ?: return@forEach
            if (binding.parameterProjectionMode == TaskParameterProjectionMode.EMPTY && node.semantics.parameters.isNotEmpty()) {
                issues += issue(
                    "graph.binding.parameter-shape.contradictory",
                    "bindings.tasks.${binding.nodeId}.parameterProjectionMode",
                    "Task '${binding.nodeId}' cannot hide semantic parameters behind an empty compatibility projection."
                )
            }
        }

        val metadataById = bindings.nodeMetadata.groupBy(CanonicalNodeProjectionMetadata::nodeId)
        metadataById.filterValues { it.size > 1 }.keys.forEach { id ->
            issues += issue("graph.projection-metadata.duplicate", "bindings.nodeMetadata.$id", "Node '$id' has more than one projection metadata record.")
        }
        metadataById.keys.filter { it !in nodes }.forEach { id ->
            issues += issue("graph.projection-metadata.orphan", "bindings.nodeMetadata.$id", "Projection metadata references unknown node '$id'.")
        }
        (nodes.keys - metadataById.keys).forEach { id ->
            issues += issue("graph.projection-metadata.missing", "bindings.nodeMetadata.$id", "Canonical node '$id' has no compatibility projection identity.")
        }
        bindings.nodeMetadata.groupBy(CanonicalNodeProjectionMetadata::planNodeId)
            .filterValues { records ->
                records.mapNotNull { metadata -> nodes[metadata.nodeId]?.workflow }.toSet().size > 1
            }
            .keys
            .forEach { planNodeId ->
                issues += issue(
                    "graph.projection-plan-id.workflow-crossing",
                    "bindings.nodeMetadata.$planNodeId",
                    "Compatibility plan-node id '$planNodeId' cannot be shared by multiple workflows."
                )
            }
        bindings.nodeMetadata.groupBy { metadata ->
            nodes[metadata.nodeId]?.workflow to metadata.planNodeId
        }.filterValues { it.size > 1 }.keys.forEach { (workflow, planNodeId) ->
            issues += issue(
                "graph.projection-plan-id.duplicate",
                "bindings.nodeMetadata.${workflow?.value.orEmpty()}.$planNodeId",
                "Compatibility plan-node id '$planNodeId' is declared more than once in workflow '$workflow'."
            )
        }
        build.graph.workflows.forEach { workflow ->
            val projection = bindings.workflowPlans.singleOrNull { it.workflowId == workflow.id }
            val handler = workflow.failurePolicy.handler
            if ((handler == null) != (projection?.failureCompatibility == null)) {
                issues += issue(
                    "graph.workflow.failure-compatibility.mismatch",
                    "bindings.workflowPlans.${workflow.id}.failureCompatibility",
                    "Workflow failure policy and compatibility boundary metadata must be present together."
                )
            }
            projection?.failureCompatibility?.let { compatibility ->
                if (compatibility.boundaryNodeId in bindings.nodeMetadata.map { it.planNodeId }) {
                    issues += issue(
                        "graph.workflow.failure-compatibility.node-collision",
                        "bindings.workflowPlans.${workflow.id}.failureCompatibility.boundaryNodeId",
                        "Workflow failure compatibility boundary id collides with a canonical graph node projection."
                    )
                }
            }
        }
        val graphWorkflows = build.graph.workflows.associate { it.id to it.name }
        val bindingWorkflows = bindings.workflowPlans.associate { it.workflowId to it.workflowName }
        if (graphWorkflows != bindingWorkflows) {
            issues += issue(
                "graph.workflow.projection-metadata.mismatch",
                "bindings.workflowPlans",
                "Workflow projection metadata must exactly match canonical graph workflow identity."
            )
        }
    }

    private fun duplicateNames(values: List<String>): Set<String> =
        values.groupingBy { it }.eachCount().filterValues { it > 1 }.keys

    private fun issue(code: String, location: String, message: String) =
        CanonicalExecutionGraphIssue(code, location, message)
}
