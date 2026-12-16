// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

import org.flowlang.generators.manifest.TargetJob
import org.flowlang.generators.manifest.TargetManifest
import org.flowlang.generators.manifest.AdapterManifestLowering.id as sanitizeId

/** Preserves GitHub cancellation and dependency success semantics while translating explicit Flow conditions. */
internal object GitHubJobConditionAuthority {
    /** Additional waits expose ancestor outcomes to GitHub's direct-needs-only context.
     * They are adapter scheduling evidence, never new canonical dependency edges.
     */
    fun materialize(jobs: List<TargetJob>): List<TargetJob> {
        val byId = jobs.associateBy { it.id }
        require(byId.size == jobs.size) { "GitHub job identities must be unique." }
        val remaining = jobs.associate { it.id to it.dependsOn.distinct().size }.toMutableMap()
        val dependents = mutableMapOf<String, MutableList<String>>()
        for (job in jobs) for (dependency in job.dependsOn.distinct()) {
            require(dependency in byId) { "GitHub job '${job.id}' has missing dependency '$dependency'." }
            dependents.getOrPut(dependency) { mutableListOf() }.add(job.id)
        }
        val queue = ArrayDeque(remaining.filterValues { it == 0 }.keys)
        val explicit = mutableSetOf<String>()
        var visited = 0
        while (queue.isNotEmpty()) {
            val id = queue.removeFirst()
            val parent = byId.getValue(id)
            visited++
            for (child in dependents[id].orEmpty()) {
                if (id in explicit || parent.metadata["condition"] != null || parent.metadata["providerApprovalPayload"] == "true") {
                    explicit.add(child)
                }
                val unmatched = remaining.getValue(child) - 1
                remaining[child] = unmatched
                if (unmatched == 0) queue.addLast(child)
            }
        }
        require(visited == jobs.size) { "GitHub job dependencies contain a cycle." }
        return jobs.map { job ->
            if (job.id !in explicit) return@map job
            val ancestors = linkedSetOf<String>()
            val pending = ArrayDeque(job.dependsOn.asReversed())
            while (pending.isNotEmpty()) {
                val id = pending.removeLast()
                if (ancestors.add(id)) pending.addAll(byId.getValue(id).dependsOn.asReversed())
            }
            val added = ancestors - job.dependsOn.toSet()
            if (added.isEmpty()) job else job.copy(dependsOn = job.dependsOn + added,
                metadata = job.metadata + ("githubConditionAncestorWaits" to added.joinToString(",")))
        }
    }

    fun expression(job: TargetJob, manifest: TargetManifest): String? {
        val own = job.metadata["condition"]?.let {
            GitHubActionsTargetExpressionTranslator.github(it, manifest.inputs, manifest.compatibility.expressionSupport)
        }
        if (job.metadata["errorHandler"] == "true") {
            val parts = mutableListOf("!cancelled()", "failure()")
            if (!own.isNullOrBlank()) parts += "($own)"
            return parts.joinToString(" && ")
        }

        // Ordering can complete through an unselected branch; workspace availability cannot.
        // The renderer validates transfer topology before reaching this scheduling boundary.
        val workspaceProducers = job.steps.flatMap { it.flatten() }
            .filter { it.type == "adapter-continuity-download" }
            .map { step -> requireNotNull(step.metadata["continuitySourceJob"]) {
                "GitHub workspace download '${step.id}' has no producer identity."
            } }.toSet()
        require(job.dependsOn.containsAll(workspaceProducers)) {
            "GitHub workspace consumers must retain their producer dependencies."
        }
        val strictDependencies = workspaceProducers.map(::sanitizeId).toSet()
        val dependencyKinds = job.dependsOn.map { dependency ->
            val safeDependency = sanitizeId(dependency)
            val predecessor = manifest.jobs.firstOrNull {
                it.id == dependency
            }
            val guard = predecessor?.metadata?.get("condition")
            // Only the typed Boolean contract permits re-evaluating a predecessor's guard.
            val conditional = guard?.takeIf { GitHubBooleanCondition.supports(it,
                manifest.inputs.filter { input -> input.type == "boolean" }.map { input -> input.name }.toSet()) }
            Triple(safeDependency, predecessor?.metadata?.get("providerApprovalPayload") == "true", conditional)
        }
        val needsExplicitScheduling = dependencyKinds.any { (_, isApproval, guard) -> isApproval || guard != null }
        val dependencyConditions = if (needsExplicitScheduling) {
            dependencyKinds.map { (safeDependency, _, guard) ->
                if (safeDependency in strictDependencies) {
                    "needs.$safeDependency.result == 'success'"
                } else if (guard != null) {
                    val translated = GitHubActionsTargetExpressionTranslator.github(guard, manifest.inputs, manifest.compatibility.expressionSupport)
                    "(needs.$safeDependency.result == 'success' || (needs.$safeDependency.result == 'skipped' && !($translated)))"
                } else {
                    "needs.$safeDependency.result == 'success'"
                }
            }
        } else {
            emptyList()
        }

        val parts = mutableListOf<String>()
        if (dependencyConditions.isNotEmpty()) parts += "!cancelled()"
        if (!own.isNullOrBlank()) parts += "($own)"
        parts += dependencyConditions
        return parts.takeIf { it.isNotEmpty() }?.joinToString(" && ")
    }
}
