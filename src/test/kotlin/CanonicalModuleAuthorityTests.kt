// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.modules.CanonicalModuleLoader
import org.flowlang.modules.ModuleRegistry
import org.flowlang.modules.ModuleYamlLoader
import org.flowlang.modules.SchemaField
import org.flowlang.modules.SchemaType

class CanonicalModuleAuthorityTests {
    @Test
    fun productionRegistryMatchesCanonicalDescriptorDirectory() {
        val canonical = CanonicalModuleLoader.loadDirectory(File("modules")).associateBy { it.name }
        val registry = ModuleRegistry().allModules().associateBy { it.name }

        assertEquals(canonical, registry)
        assertEquals(canonical, ModuleRegistry.defaultModules().associateBy { it.name })
        assertTrue(registry.values.all { it.version.isNotBlank() && it.description.isNotBlank() })
    }

    @Test
    fun legacyIncludeDefaultsFlagCannotFillDescriptorGaps() {
        val registry = ModuleRegistry.fromDescriptors(
            listOf(validDescriptor(name = "custom")),
            includeDefaults = true
        )

        assertEquals(setOf("custom"), registry.allModules().map { it.name }.toSet())
        assertFalse(registry.allModules().any { it.name == "git" })
    }

    @Test
    fun wrongSchemaShapeFailsInsteadOfBecomingEmpty() {
        val malformed = validDescriptor().replaceFirst("input: {}", "input: []")

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun stringBooleanFailsInsteadOfBecomingFalse() {
        val malformed = validDescriptor().replace("required: true", "required: \"true\"")

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun publicYamlLoaderCannotBypassCanonicalValidation() {
        val malformed = validDescriptor().replace(
            "    effects: {}",
            "    effects: {}\n    inventedSemanticDefault: true"
        )

        assertFailsWith<ModuleYamlLoader.LoadException> {
            ModuleYamlLoader.loadText(malformed)
        }
    }

    @Test
    fun unknownSchemaFieldFailsClosed() {
        val malformed = validDescriptor().replace(
            "        required: true",
            "        required: true\n        requiredByConvention: true"
        )

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun unknownSchemaTypeFailsThroughEveryPublicLoader() {
        val malformed = validDescriptor().replace("type: text", "type: string")

        val canonical = assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
        assertTrue(canonical.message.orEmpty().contains("must be one of"))
        assertFailsWith<ModuleYamlLoader.LoadException> {
            ModuleYamlLoader.loadText(malformed)
        }
    }

    @Test
    fun descriptorDefaultMustMatchDeclaredSchemaType() {
        val malformed = validDescriptor().replace(
            "        type: text\n        required: true",
            "        type: number\n        required: true\n        default: \"forty-two\""
        )

        val failure = assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
        assertTrue(failure.message.orEmpty().contains("default"))
        assertTrue(failure.message.orEmpty().contains("number"))
        assertTrue(failure.message.orEmpty().contains("text"))
    }

    @Test
    fun explicitNullDefaultFailsInsteadOfBecomingNoDefault() {
        val malformed = validDescriptor().replace(
            "        required: true",
            "        required: true\n        default: null"
        )

        val failure = assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
        assertTrue(failure.message.orEmpty().contains("must not be null"))
    }

    @Test
    fun validDefaultPreservesClosedSchemaType() {
        val descriptor = validDescriptor().replace(
            "        type: text\n        required: true",
            "        type: number\n        required: true\n        default: 42"
        )

        val field = CanonicalModuleLoader.loadText(descriptor).actions.getValue("perform").input.getValue("value")
        assertEquals(SchemaType.NUMBER, field.type)
        assertTrue(field.defaultValue is Number)
    }

    @Test
    fun programmaticDefaultsUseTheSameCompatibilityAuthority() {
        assertFailsWith<IllegalArgumentException> {
            SchemaField(type = SchemaType.NUMBER, defaultValue = "42")
        }
        assertEquals(null, SchemaType.fromWireName("invented"))
        assertEquals(SchemaType.BOOLEAN, SchemaField(type = SchemaType.BOOLEAN, defaultValue = true).type)
    }

    @Test
    fun unsupportedRetryDefaultsFailInsteadOfDisappearing() {
        val malformed = validDescriptor().replace(
            "    safety:",
            "    retry:\n      supported: true\n      default:\n        max: 3\n    safety:"
        )

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun actionCannotTargetUndeclaredSystemType() {
        val malformed = validDescriptor().replace("      - custom", "      - missing")

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun destructiveActionMustDeclareSafetyRequirement() {
        val malformed = validDescriptor().replace(
            "      requires:\n        - safety\n        - approval",
            "      requires:\n        - approval"
        )

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun adapterImplicationsAreRejectedFromCoreModuleDescriptors() {
        val malformed = validDescriptor().replace(
            "    effects: {}",
            "    effects: {}\n    targetImplications:\n      jenkins:\n        support: supported"
        )

        assertFailsWith<CanonicalModuleLoader.ContractException> {
            CanonicalModuleLoader.loadText(malformed)
        }
    }

    @Test
    fun approvalRequirementIsPreservedByEveryPublicLoadPath() {
        val canonical = CanonicalModuleLoader.loadText(validDescriptor())
        val publicLoader = ModuleYamlLoader.loadText(validDescriptor())

        listOf(canonical, publicLoader).forEach { module ->
            val action = module.actions.getValue("perform")
            assertTrue(action.safety.requiresApproval)
            assertTrue(action.safety.requiresSafety)
            assertTrue(action.safety.destructive)
        }
    }

    @Test
    fun duplicateModuleIdsFailForDirectoryAuthority() {
        val root = Files.createTempDirectory("flow-module-authority").toFile()
        try {
            File(root, "one.yaml").writeText(validDescriptor(name = "duplicate"))
            File(root, "two.yaml").writeText(validDescriptor(name = "duplicate"))

            assertFailsWith<CanonicalModuleLoader.ContractException> {
                ModuleRegistry.fromDirectory(root)
            }
        } finally {
            root.deleteRecursively()
        }
    }

    private fun validDescriptor(name: String = "custom"): String =
        """
        kind: FlowModule
        name: $name
        version: "1.0"
        description: "Synthetic canonical module"
        systemTypes:
          $name:
            input: {}
        actions:
          perform:
            kind: action
            targetTypes:
              - $name
            input:
              value:
                type: text
                required: true
            output:
              ok:
                type: boolean
            effects: {}
            safety:
              destructive: true
              requires:
                - safety
                - approval
        """.trimIndent()
}
