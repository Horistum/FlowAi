// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

plugins { kotlin("jvm"); `java-library`; distribution }

group = rootProject.group
version = rootProject.version
extra["allowedProductionProjects"] = listOf(":flow-semantic-kernel", ":flow-module-contracts", ":flow-compiler", ":flow-frontends", ":flow-adapter-contracts", ":flow-adapter-runtime", ":flow-adapter-evidence", ":flow-standard-artifacts", ":flow-reference-distribution")
// The reference distribution loads the concrete implementations at runtime.
extra["runtimeOnlyProductionProjects"] = listOf(":flow-adapter-jenkins", ":flow-adapter-github-actions", ":flow-adapter-tekton")
extra["allowedProductionLibraries"] = listOf("com.fasterxml.jackson.core:jackson-annotations", "com.fasterxml.jackson.core:jackson-core", "com.fasterxml.jackson.core:jackson-databind", "com.fasterxml.jackson.dataformat:jackson-dataformat-yaml", "com.fasterxml.jackson.module:jackson-module-kotlin", "org.yaml:snakeyaml", "org.jetbrains.kotlin:kotlin-reflect")
apply(from = rootProject.file("gradle/production-module.gradle.kts"))

extra["cliApplicationName"] = "flow-core"
extra["cliMainClass"] = "org.flowlang.cli.honest.HonestFlowCliKt"
extra["cliRunTaskName"] = "runProduct"
apply(from = rootProject.file("gradle/cli-application.gradle.kts"))
dependencies {
    api(project(":flow-compiler"))
    api(project(":flow-frontends"))
    api(project(":flow-adapter-runtime"))
    api(project(":flow-adapter-evidence"))
    api(project(":flow-standard-artifacts"))
    implementation(project(":flow-module-contracts"))
    implementation(project(":flow-adapter-contracts"))
    implementation(project(":flow-reference-distribution"))
    implementation("com.fasterxml.jackson.module:jackson-module-kotlin:2.17.2")
    testImplementation(kotlin("test"))
    testImplementation(project(":flow-adapter-jenkins"))
}

tasks.test { workingDir(rootProject.projectDir) }

// The external host proposes actions. The installed JVM compiler validates every proposal.
val authoringHostSources = rootProject.file("gradle/authoring-host-sources.txt").readLines()
distributions.named("main") {
    contents {
        from(rootProject.file("tools/flow-author")) {
            into("bin")
            filePermissions { unix("rwxr-xr-x") }
        }
        from(rootProject.file("tools")) {
            into("bin")
            include(authoringHostSources)
        }
    }
}
