// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.modules

import java.util.Collections

/** A malformed catalog is configuration failure, never a reason to pick a fallback owner. */
class ModuleCatalogException(val code: String, message: String) : IllegalArgumentException("$code: $message")

/**
 * Validated identity snapshot of one composed module inventory.
 *
 * System type names are globally unique and case-sensitive in this composition.
 * Neither registry order nor descriptor filenames select an owner. The snapshot
 * copies and protects identity-bearing maps; it is not a deep freeze of arbitrary
 * schema default values or expression payloads.
 */
class ModuleCatalogIndex private constructor(
    private val modules: Map<String, FlowModule>,
    private val systems: Map<String, Pair<FlowModule, SystemTypeContract>>
) : ModuleCatalog {
    override fun findModule(name: String): FlowModule? = modules[name]
    override fun allModules(): Collection<FlowModule> = modules.values
    override fun findSystemType(typeName: String): Pair<FlowModule, SystemTypeContract>? = systems[typeName]

    companion object {
        /** Capture the declarations once; provider lookup overrides cannot redefine their identities. */
        fun capture(catalog: ModuleCatalog): ModuleCatalogIndex =
            if (catalog is ModuleCatalogIndex) catalog else fromModules(catalog.allModules())

        fun fromMap(modules: Map<String, FlowModule>): ModuleCatalogIndex {
            val entries = modules.entries.map { it.key to it.value }
            val mismatches = entries.filter { (key, module) -> key != module.name }
                .sortedBy { it.first }
            if (mismatches.isNotEmpty()) {
                throw ModuleCatalogException("MODULE_CATALOG_KEY_MISMATCH", mismatches.joinToString("; ") { (key, module) ->
                    "Module key '$key' does not match declared name '${module.name}'."
                })
            }
            return fromModules(entries.map { it.second })
        }

        private fun validateOperations(module: FlowModule) {
            val definitions = mutableSetOf<String>()
            for ((key, action) in module.actions.toSortedMap()) {
                fun reject(reason: String): Nothing =
                    throw ModuleCatalogException("INVALID_MODULE_OPERATION", "Action '" + module.name + ".$key' $reason.")
                if (action.implementedCapabilities.any { ':' in it }) reject("cannot claim another operation through implements")
                if (action.operation == null && action.effects.resourceBindings.isNotEmpty())
                    reject("requires a module operation for bound resources")
                val op = action.operation ?: continue
                if (!ModuleOperation.validName(op.name) || op.name.substringBefore(':') != module.name ||
                    key != action.name || !ModuleOperation.validMember(key) || op.description.isBlank() || !definitions.add(op.name))
                    reject("requires a unique operation owned and described by this module")
                if (action.implementedCapabilities.isNotEmpty() || action.additionalParams ||
                    action.targetTypes.isEmpty() || !module.systemTypes.keys.containsAll(action.targetTypes) ||
                    action.targetTypes.any { !ModuleOperation.validMember(it) } ||
                    action.input.keys.any { it.isBlank() || it.equals("system", ignoreCase = true) } ||
                    action.output.keys.any(String::isBlank))
                    reject("requires a closed input signature and declared system types")
                fun validateLabels(labels: List<String>) {
                    if (labels.any(String::isBlank) || labels.toSet().size != labels.size)
                        reject("requires distinct, nonblank declarations")
                }
                validateLabels(action.secrets)
                validateLabels(action.requiredCapabilities)
                if (action.effects == Effects()) reject("requires explicit effects")
                if (action.effects.resourceBindings.isEmpty()) {
                    ModuleEffectBucket.entries.forEach { validateLabels(it.labels(action.effects)) }
                } else {
                    validateResources(module, action, ::reject)
                }
                if (action.safety.destructive && ModuleEffectBucket.entries.none {
                        it != ModuleEffectBucket.READS && it.labels(action.effects).isNotEmpty()
                    }) reject("cannot describe a destructive operation using only reads")
                if (action.effects.deletes.isNotEmpty() && !action.safety.destructive ||
                    action.safety.destructive && !action.safety.requiresSafety)
                    reject("requires destructive classification and safety controls for deletion")
            }
        }

        private fun validateResources(module: FlowModule, action: ModuleActionContract, reject: (String) -> Nothing) {
            action.effects.resourceBindingError()?.let(reject)
            val checked = mutableSetOf<String>()
            val secrets = action.secrets.toSet()
            fun checkInput(name: String, type: SchemaType) {
                if (!checked.add(name)) return
                val field = action.input[name]
                if (field == null || field.type != type || !field.required ||
                    field.defaultValue != null || field.sensitive || name in secrets)
                    reject("requires an explicit, public, required $type input for resource operand '$name'")
            }
            for ((_, _, binding) in action.effects.resourceBindings) {
                val (key, scope) = binding
                binding.outputField()?.let { output ->
                    val field = action.output[output]
                    if (field == null || field.type != SchemaType.MAP || !field.required ||
                        field.defaultValue != null || field.sensitive || output in secrets)
                        reject("requires a public, required map output for resource identity '$output'")
                }
                checkInput(key, if (scope == null) SchemaType.MAP else SchemaType.TEXT)
                if (scope != null) checkInput(scope, SchemaType.TEXT)
            }
            for (target in action.targetTypes) {
                // Inspect the smaller key set without copying a large shared system schema per action.
                val fields = module.systemTypes.getValue(target).input.keys
                val conflict = if (fields.size < checked.size) fields.firstOrNull(checked::contains)
                    else checked.firstOrNull(fields::contains)
                if (conflict != null) reject("cannot source resource operand '$conflict' from system configuration")
            }
        }

        private fun snapshot(action: ModuleActionContract): ModuleActionContract {
            fun <T> frozen(items: List<T>) = Collections.unmodifiableList(items.toList())
            return action.copy(
                targetTypes = Collections.unmodifiableSet(action.targetTypes.toSet()),
                implementedCapabilities = Collections.unmodifiableSet(action.implementedCapabilities.toSet()),
                input = immutableMap(action.input), output = immutableMap(action.output),
                secrets = frozen(action.secrets), requiredCapabilities = frozen(action.requiredCapabilities),
                effects = with(action.effects) {
                    Effects(frozen(reads), frozen(writes), frozen(creates), frozen(updates),
                        frozen(deletes), frozen(executes), frozen(network), frozen(filesystem), frozen(resourceBindings))
                }
            )
        }

        fun fromModules(modules: Iterable<FlowModule>): ModuleCatalogIndex {
            val declarations = modules.map { module ->
                module.copy(
                    systemTypes = immutableMap(module.systemTypes.mapValues { (_, type) ->
                        type.copy(input = immutableMap(type.input))
                    }),
                    actions = immutableMap(module.actions.mapValues { (_, action) -> snapshot(action) })
                )
            }
            val duplicateModules = declarations.groupBy { it.name }.filterValues { it.size > 1 }.keys.sorted()
            if (duplicateModules.isNotEmpty()) {
                throw ModuleCatalogException("DUPLICATE_MODULE_ID", "Duplicate modules: ${duplicateModules.joinToString()}")
            }
            declarations.sortedBy { it.name }.forEach { module ->
                if (module.name.isBlank() || module.version.isBlank()) {
                    throw ModuleCatalogException("MODULE_CATALOG_INVALID_IDENTITY", "Module name and version must not be blank.")
                }
                validateOperations(module)
                module.systemTypes.toSortedMap().forEach { (key, type) ->
                    if (key.isBlank() || key != type.name) {
                        throw ModuleCatalogException("SYSTEM_TYPE_KEY_MISMATCH",
                            "Module '${module.name}@${module.version}' system key '$key' does not match a non-blank declared name '${type.name}'.")
                    }
                }
            }
            val owners = declarations.flatMap { module -> module.systemTypes.keys.map { it to module } }
                .groupBy({ it.first }, { it.second })
            val conflicts = owners.filterValues { it.size > 1 }.toSortedMap()
            if (conflicts.isNotEmpty()) {
                throw ModuleCatalogException("DUPLICATE_SYSTEM_TYPE", conflicts.entries.joinToString("; ") { (type, modules) ->
                    "System type '$type' has multiple owners: " +
                        modules.map { "${it.name}@${it.version}" }.sorted().joinToString() + "."
                })
            }
            return ModuleCatalogIndex(
                immutableMap(declarations.associateBy { it.name }),
                immutableMap(declarations.flatMap { module ->
                    module.systemTypes.map { (name, type) -> name to (module to type) }
                }.toMap())
            )
        }

        private fun <K, V> immutableMap(values: Map<K, V>): Map<K, V> =
            Collections.unmodifiableMap(LinkedHashMap(values))
    }
}
