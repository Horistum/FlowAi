// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

plugins { kotlin("jvm"); `java-library`; `java-test-fixtures` }

group = rootProject.group
version = rootProject.version

extra["allowedProductionProjects"] = listOf(":flow-semantic-kernel", ":flow-module-contracts")
extra["allowedProductionLibraries"] = listOf<String>()
apply(from = rootProject.file("gradle/production-module.gradle.kts"))

dependencies {
    api(project(":flow-semantic-kernel"))
    api(project(":flow-module-contracts"))
    testImplementation(kotlin("test"))
}

// Tests exercise compatibility-plan authorization directly; production sources must not opt in.
tasks.named<org.jetbrains.kotlin.gradle.tasks.KotlinCompile>("compileTestKotlin") {
    compilerOptions.optIn.add("org.flowlang.compiler.CompatibilityPlanIngress")
}
