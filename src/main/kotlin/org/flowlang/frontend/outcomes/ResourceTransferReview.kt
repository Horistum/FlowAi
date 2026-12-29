// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CanonicalExecutionGraph
import org.flowlang.compiler.CanonicalTaskNode

/**
 * Each preserving call proves one link, including the input role assessed
 * separately by the caller. The graph supplies the order and actual producers.
 * Complete role coverage means a later consumer cannot bypass a missing link.
 */
internal class ResourceTransferReview(
    graph: CanonicalExecutionGraph,
    ledger: List<OperationObservation>,
    private val inspector: ResourceInspector
) {
    private val nodes = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.id.value }
    private val bindings = ledger.filter { it.kind == ObservationKind.BINDING }.groupBy { it.invocationId }
    private val transfers = nodes.mapValues { (_, node) ->
        node.semantics.effects.mapNotNull { it.resourceBinding }.distinct().filter { it.preservesAs != null }
    }

    fun preserves(producer: ObservedInvocation, operand: ResourceOperand.Output): Boolean {
        val node = nodes.getValue(producer.nodeId)
        return transfers.getValue(producer.nodeId).any {
            it.matchesOutput(node.resultName, node.semantics.outputs, operand.binding, operand.path)
        }
    }

    fun verify(
        node: CanonicalTaskNode, event: ObservedInvocation, requirement: OperationOutcomeRequirement,
        identity: ResourceIdentity, instanceId: String?, used: MutableSet<String>
    ) {
        if (event.status != ObservationStatus.SUCCEEDED) return
        val role = transfers.getValue(event.nodeId).singleOrNull { it.parameter == requirement.parameter } ?: return
        val records = bindings[event.id].orEmpty().filter {
            it.nodeId == event.nodeId && it.binding != null &&
                role.matchesOutput(node.resultName, node.semantics.outputs, it.binding, it.path)
        }
        // Never narrow to matching addresses. A second signed slot or
        // alternative exposure of the same field would be ambiguous.
        val record = records.singleOrNull() ?: throw UnresolvedOutcome("OUTCOME_PRESERVED_OUTPUT_MISSING_OR_AMBIGUOUS")
        if (record.component != null) throw Violation("OUTCOME_PRESERVED_OUTPUT_SLOT")
        val output = ResourceOperand.Output(event.nodeId, requireNotNull(record.binding), record.path)
        val claim = inspector.binding(output, requirement.maxAgeSeconds, used, event.id)
        if (claim.resource != identity || claim.instanceId != instanceId ||
            instanceId != null && claim.resourceId != requirement.resource)
            throw Violation("OUTCOME_PRESERVED_IDENTITY_CHANGED")
    }
}
