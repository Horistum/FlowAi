package org.flowlang.frontend.ai

import org.flowlang.io.BoundedIo
import org.flowlang.serialization.FlowJson

/** Roles named by a bounded infrastructure request. No module or target is authorized here. */
data class InfrastructureGoal(
    val cluster: String,
    val implementation: String,
    val clusterState: String?,
    val clusterRole: String?,
    val operation: String?,
    val managedResource: String?,
    val orchestrationTarget: String?
)

internal object InfrastructureGoalReader {
    private const val VOCABULARY = "targets/authoring/infrastructure-terms-v1.json"
    private val terms = checkNotNull(javaClass.classLoader.getResourceAsStream(VOCABULARY)).use {
        FlowJson.readTree(BoundedIo.decodeUtf8(BoundedIo.readBytes(it, 8192)), VOCABULARY)
    }
    private fun alternatives(values: List<String>) =
        values.sortedByDescending { it.length }.joinToString("|", "(?:", ")") { Regex.escape(it) }

    private val platforms = alternatives(terms.required("platforms").map { it.textValue() })
    private val implementations = alternatives(terms.required("implementations").map { it.textValue() })
    private val targets = terms.required("targets").fields().asSequence().associate { it.key.lowercase() to it.value.textValue() }
    private val deliverable = alternatives(targets.keys.toList() + listOf("pipeline", "workflow"))
    private const val NAME = "[a-z0-9][a-z0-9._/-]{0,127}"
    private const val ARTICLE = "(?:(?:an?|the|our) )?"
    private const val RESOURCE = """(?<resource>(?:(?:release|namespace|workload|service|database|network|bucket|certificate) )?$NAME)"""
    private const val WORK = """(?<operation>deploy|provision|verify) $ARTICLE$RESOURCE"""
    private const val INTRO = """(?:(?:please )?(?:create|build|write|prepare|generate|give me) )?"""
    private val cluster = """(?<cluster>(?:$platforms(?: cluster)?|cluster)(?: (?:named|called) $NAME)?)"""
    private val header = """$INTRO$ARTICLE(?<deliverable>$deliverable) """
    private val tool = """(?<tool>$implementations)(?![\w-])"""
    private val using = """(?:with|using) $tool"""
    private val forCluster = """(?:for|on) $ARTICLE(?:(?<state>new|existing) )?$cluster"""
    private val atWork = """$WORK (?:to|on|in|inside) ${ARTICLE}existing $cluster"""
    private fun form(text: String) = Regex("^$text", RegexOption.IGNORE_CASE)

    private val unspecified = form("$header$forCluster $using")
    private val toolFirst = form("$INTRO$ARTICLE$tool (?<deliverable>pipeline|workflow) $forCluster")
    private val provision = form("""${header}to (?:provision|create) ${ARTICLE}(?:new )?$cluster $using""")
    private val workload = form("""${header}to $atWork $using""")
    private val inspectExisting = form("""${header}to verify ${ARTICLE}existing $cluster $using""")
    private val runner = form("""(?:(?:${header}to )?run) $tool (?:on|inside) ${ARTICLE}existing $cluster to $WORK""")
    private val whitespace = Regex("""\s+""")

    private val forms = listOf(workload to "reuse", inspectExisting to "manage-existing", provision to "provision",
        runner to "runner", unspecified to null, toolFirst to null)

    fun inspect(original: String): SourceGoalCoverage? {
        val text = original.trim().replace(whitespace, " ").removeSuffix(".")
        for ((pattern, declaredRole) in forms) {
            val match = pattern.find(text) ?: continue
            // A second clause can qualify or reverse the apparent lifecycle. Preserve it for review.
            if (match.range.last != text.lastIndex)
                return SourceGoalCoverage(null, listOf(original), partial = true)
            fun literal(name: String) = match.groups[name]?.value
            val subject = requireNotNull(literal("cluster"))
            val state = when (declaredRole) {
                null -> literal("state")?.lowercase()
                "provision" -> "new"
                else -> "existing"
            }
            val role = declaredRole ?: "provision".takeIf { state == "new" }
            val operation = when (role) {
                "provision" -> "provision"
                "manage-existing" -> "verify"
                "reuse", "runner" -> requireNotNull(literal("operation")).lowercase()
                else -> null
            }
            val resource = when (role) {
                "provision", "manage-existing" -> subject
                "reuse", "runner" -> literal("resource")
                else -> null
            }
            val goal = InfrastructureGoal(subject, requireNotNull(literal("tool")), state, role, operation,
                resource, literal("deliverable")?.let { targets[it.lowercase()] })
            return SourceGoalCoverage(null, listOf(original), partial = true, infrastructure = goal)
        }
        return null
    }
}
