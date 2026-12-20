// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

plugins { kotlin("jvm"); `java-library`; `java-test-fixtures` }

group = rootProject.group
version = rootProject.version

extra["allowedProductionProjects"] = listOf(":flow-semantic-kernel", ":flow-module-contracts", ":flow-compiler", ":flow-frontends", ":flow-adapter-contracts")
extra["allowedProductionLibraries"] = listOf("com.fasterxml.jackson.core:jackson-annotations", "com.fasterxml.jackson.core:jackson-core", "com.fasterxml.jackson.core:jackson-databind", "com.fasterxml.jackson.dataformat:jackson-dataformat-yaml", "com.fasterxml.jackson.module:jackson-module-kotlin", "org.yaml:snakeyaml", "org.jetbrains.kotlin:kotlin-reflect")
apply(from = rootProject.file("gradle/production-module.gradle.kts"))

dependencies {
    api(project(":flow-semantic-kernel"))
    api(project(":flow-module-contracts"))
    api(project(":flow-compiler"))
    api(project(":flow-frontends"))
    api(project(":flow-adapter-contracts"))
    testImplementation(kotlin("test"))
}

tasks.test { workingDir(rootProject.projectDir) }

// Tests and fixtures build compatibility requests directly; production sources must not opt in.
listOf("compileTestKotlin", "compileTestFixturesKotlin").forEach { name ->
    tasks.named<org.jetbrains.kotlin.gradle.tasks.KotlinCompile>(name) {
        compilerOptions.optIn.add("org.flowlang.compiler.CompatibilityPlanIngress")
    }
}
