// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ModuleEffectCanonicalizer
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.modules.*

class ModuleResourceDescriptorTests {
    private val first = "{resource: item, parameter: first}"
    private val second = "{resource: item, parameter: second}"
    private val key = "{resource: item, parameter: target, scopeParameter: zone}"
    private val operation = "operation: {name: COMBINE, description: Combine two observations}"
    private val schema = """
        kind: FlowModule
        name: sampler
        version: "1.0"
        description: Field measurements
        systemTypes:
          device: {input: {}}
        actions:
          fold:
            kind: action
            $operation
            targetTypes: [device]
            input:
              first: {type: map, required: true}
              second: {type: map, required: true}
              target: {type: text, required: true}
              zone: {type: text, required: true}
              alternate: {type: text, required: true}
            output: {}
            safety: {destructive: false}
    """.trimIndent()

    private fun descriptor(effects: String = "writes: [$key], reads: [$first, $second]") =
        "$schema\n    effects: {$effects}"

    @Test fun rolesPreserveRepeatedTypesAndSharedScopesIndependentlyOfBucketOrder() {
        val alternate = key.replace("target", "alternate")
        val module = CanonicalModuleLoader.loadText(descriptor(
            "updates: [$first], writes: [$key, $alternate], reads: [$first, $second]"))
        val effects = module.actions.getValue("fold").effects
        val observed = ModuleEffectCanonicalizer.canonicalize(effects)
        assertEquals(listOf("item", "item"), effects.reads)
        assertEquals(listOf("first", "second", "target", "alternate", "first"),
            observed.map { it.resourceBinding?.parameter })
        assertEquals(listOf(null, null, "zone", "zone", null), observed.map { it.resourceBinding?.scopeParameter })
        assertTrue(observed.all { it.resource == "item" && it.domain == EffectDomain.UNKNOWN })
    }

    @Test fun resourceRolesDoNotRedefineExistingOperationsOrDeleteSafety() {
        val labels = listOf("reads", "writes", "creates", "updates", "deletes", "executes", "network", "filesystem")
        fun action(item: String) = descriptor(labels.reversed().joinToString(", ") { "$it: [$item]" })
        fun safe(item: String) = CanonicalModuleLoader.loadText(action(item).replace(
            "destructive: false", "destructive: true, requires: [safety]")).actions.getValue("fold").effects
        assertFailsWith<CanonicalModuleLoader.ContractException> { CanonicalModuleLoader.loadText(action(first)) }
        val legacy = ModuleEffectCanonicalizer.canonicalize(safe("item"))
        val bound = ModuleEffectCanonicalizer.canonicalize(safe(first))
        assertEquals(listOf(EffectOperation.READ, EffectOperation.UPSERT, EffectOperation.CREATE, EffectOperation.UPDATE,
            EffectOperation.DELETE, EffectOperation.EXECUTE, EffectOperation.EMIT, EffectOperation.UPSERT),
            bound.map { it.operation })
        assertEquals(listOf(true, true, true, true, true, false, true, false), bound.map { it.external })
        assertTrue(legacy.all { it.resourceBinding == null })
        assertEquals(legacy.map { it.copy(resourceBinding = ResourceOperandBinding("first")) }, bound)
    }

    @Test fun malformedOrPartialBindingsFailAtDescriptorLoad() {
        val source = descriptor()
        val invalid = listOf(
            descriptor("reads: [$first]").replace("destructive: false", "destructive: true, requires: [safety]"),
            source.replace(operation, "implements: [CUSTOM]"),
            source.replace(first, "item"),
            source.replace(key, "item"),
            source.replace(first, second),
            source.replace(key, "{resource: item}"),
            source.replace(key, "{parameter: target, scopeParameter: zone}"),
            source.replace(key, "{resource: item, parameter: target, scopeParameter: null}"),
            source.replace(key, "{resource: item, parameter: target, scopeParameter: zone, path: [field]}"),
            source.replace("scopeParameter: zone", "scopeParameter: missing"),
            source.replace("scopeParameter: zone", "scopeParameter: target"),
            source.replace("scopeParameter: zone", "scopeParameter: first"),
            source.replace("parameter: first", "parameter: absent"),
            source.replace("parameter: first", "parameter: 'a b'"),
            source.replace(first, first.replace("item", "'x '")),
            source.replace(first, first.replace("item", "x".repeat(1001))),
            source.replace(key, first.replace("item", "other")),
            descriptor("reads: [$key], writes: [" + key.replace("zone", "alternate") + "]"),
            descriptor("reads: [$key], writes: [{resource: area, parameter: zone, scopeParameter: alternate}]"),
            source.replace("first: {type: map", "first: {type: any"),
            source.replace("first: {type: map", "first: {type: text"),
            source.replace("zone: {type: text", "zone: {type: map"),
            source.replace("target: {type: text", "target: {type: secret"),
            source.replace("target: {type: text", "target: {default: channel, type: text"),
            source.replace("zone: {type: text", "zone: {sensitive: true, type: text"),
            source.replace("first: {type: map, required: true", "first: {type: map, required: false"),
            source.replace("device: {input: {}}", "device: {input: {zone: {type: text}}}"),
            source.replace("    output: {}", "    output: {}\n    secrets: [target]")
        )
        for (text in invalid) {
            assertNotEquals(source, text)
            assertFailsWith<CanonicalModuleLoader.ContractException>(text) { CanonicalModuleLoader.loadText(text) }
        }
    }

    @Test fun invalidShapesCannotBeDroppedOrDowngradedToUnboundLabels() {
        for (text in listOf(
            descriptor("reads: [$first], deletes: null"),
            descriptor("reads: [item], updates: null"),
            descriptor("reads: [item]").replace("destructive: false", "destructive: true, requires: [safety]"),
            descriptor("reads: [], writes: []"),
            descriptor("reads: [$first], deletes: [$key]").replace("destructive: false", "destructive: true"),
            descriptor("reads: [item]").replace("safety: {destructive: false}", "safety: {destructive: false, requires: null}"),
            descriptor().replace("required: true}", "required: true, sensitive: null}")
        )) assertFailsWith<CanonicalModuleLoader.ContractException>(text) { CanonicalModuleLoader.loadText(text) }
    }

    @Test fun directProjectionAndCatalogRejectTheSameContradictoryRoles() {
        val module = CanonicalModuleLoader.loadText(descriptor())
        val action = module.actions.getValue("fold")
        val write = action.effects.resourceBindings.single { it.bucket == ModuleEffectBucket.WRITES }
        val read = write.copy(bucket = ModuleEffectBucket.READS)
        fun reject(effects: Effects) {
            assertFailsWith<IllegalArgumentException> { ModuleEffectCanonicalizer.canonicalize(effects) }
            assertFailsWith<ModuleCatalogException> {
                ModuleCatalogIndex.fromModules(listOf(module.copy(actions = mapOf("fold" to action.copy(effects = effects)))))
            }
        }
        for (other in listOf(
            read.copy(resource = "different"),
            read.copy(binding = ResourceOperandBinding("target", "alternate")),
            read.copy(binding = ResourceOperandBinding("zone", "alternate")),
            read.copy(binding = ResourceOperandBinding("alternate", "target")),
            write
        )) reject(Effects.bound(listOf(write, other)))
        for (resource in listOf(" item", "x\u0000y", "x".repeat(1001)))
            reject(Effects.bound(listOf(write.copy(resource = resource))))
        // One operand may legitimately be both read and updated.
        val valid = Effects.bound(listOf(write, read))
        assertEquals(listOf(EffectOperation.READ, EffectOperation.UPSERT),
            ModuleEffectCanonicalizer.canonicalize(valid).map { it.operation })
    }

    @Test fun directCatalogsCannotBypassCoverageOrMutateRetainedRoles() {
        val module = CanonicalModuleLoader.loadText(descriptor())
        val action = module.actions.getValue("fold")
        val effects = action.effects
        val roles = effects.resourceBindings
        fun catalog(candidate: ModuleActionContract) = ModuleCatalogIndex.fromModules(
            listOf(module.copy(actions = mapOf("fold" to candidate))))
        for (candidate in listOf(
            action.copy(operation = null),
            action.copy(effects = Effects(reads = listOf(" "))),
            action.copy(effects = Effects(reads = listOf("unbound", "unbound"))),
            action.copy(effects = Effects(reads = listOf("item")), safety = SafetyContract(
                destructive = true, requiresSafety = true)),
            action.copy(effects = Effects(reads = listOf("item")), requiredCapabilities = listOf("")),
            action.copy(effects = Effects(reads = listOf("item")), secrets = listOf(" ")),
            action.copy(effects = effects.copy(resourceBindings = roles.drop(1))),
            action.copy(effects = effects.copy(deletes = listOf("unbound"))),
            action.copy(effects = Effects.bound(roles + roles.first())),
            action.copy(effects = Effects.bound(listOf(ModuleResourceEffect(
                ModuleEffectBucket.DELETES, "item", ResourceOperandBinding("first"))))),
            action.copy(input = action.input - "target"),
            action.copy(input = action.input + ("zone" to SchemaField(SchemaType.TEXT, required = true, sensitive = true)))
        )) {
            assertFailsWith<ModuleCatalogException> { catalog(candidate) }
        }
        assertFailsWith<ModuleCatalogException> {
            ModuleCatalogIndex.fromModules(listOf(module.copy(actions = mapOf("fold.other" to action.copy(name = "fold.other")))))
        }
        val mutableRoles = roles.toMutableList()
        val mutableReads = effects.reads.toMutableList()
        val captured = catalog(action.copy(effects = effects.copy(resourceBindings = mutableRoles, reads = mutableReads)))
            .findAction("sampler", "fold")!!.effects
        mutableRoles.clear()
        mutableReads.clear()
        assertEquals(effects, captured)
        assertFailsWith<UnsupportedOperationException> { (captured.resourceBindings as MutableList<*>).clear() }
    }
}
