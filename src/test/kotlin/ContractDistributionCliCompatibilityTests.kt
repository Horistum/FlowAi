// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import kotlin.test.*
import org.flowlang.cli.Json
import org.flowlang.verification.executeVerificationCli

class ContractDistributionCliCompatibilityTests {
    @Test fun packagedAndExplicitRepositoryContractsPreserveBothHostTargetOutcomes() {
        for (execute in listOf<(Array<String>) -> CliExecutionResult>(::executeCli, ::executeVerificationCli)) {
            for (target in listOf("jenkins", "github-actions", "tekton")) {
                val args = arrayOf("intent", "examples/intent/checkout-build-image.intent.yaml", "--target", target, "--render")
                val packaged = assertIs<CliExecutionResult.Targeted>(execute(args))
                val external = assertIs<CliExecutionResult.Targeted>(execute(args + arrayOf("--contracts", File(".").absolutePath)))
                assertEquals(Json.mapper.writeValueAsString(external.evidence), Json.mapper.writeValueAsString(packaged.evidence))
                assertEquals(external.artifacts, packaged.artifacts)
                assertEquals(if (target == "tekton") 3 else 0, packaged.exitCode)
                assertEquals(external.exitCode, packaged.exitCode)
                if (target == "tekton") {
                    assertEquals(CliTargetEvidenceOutcome.REVIEW_ONLY, packaged.evidence.outcome)
                    assertTrue(packaged.artifacts.none { it.role == CliArtifactRole.RENDERED_TARGET })
                } else {
                    val file = if (target == "jenkins") "Jenkinsfile" else "github-actions.yml"
                    assertEquals(CliTargetEvidenceOutcome.EXECUTABLE, packaged.evidence.outcome)
                    assertTrue(packaged.artifacts.any { it.name == file && it.role == CliArtifactRole.RENDERED_TARGET })
                }
            }
        }
    }
}
