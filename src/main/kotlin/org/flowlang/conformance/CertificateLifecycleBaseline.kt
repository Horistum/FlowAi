// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

import java.io.File
import org.flowlang.io.FlowRepository
import org.flowlang.serialization.FlowYaml
import org.flowlang.serialization.FlowYamlException

data class CertificateLifecycleBaselineFact(
    val caseId: String,
    val factId: String,
    val observationRef: String,
    val requirement: CertificateLifecycleRequirement,
    val initialOutcome: ExternalFalsificationOutcome
)

data class CertificateLifecycleBaseline(
    val kind: String,
    val version: String,
    val facts: List<CertificateLifecycleBaselineFact>
)

data class CertificateLifecycleBaselineVerification(
    val status: String,
    val errors: List<String>
)

/**
 * Verifies the EF-05 certificate-lifecycle falsification snapshot.
 *
 * While EF-05 is active or validating, the baseline is an exact immutable snapshot of the live
 * evaluator. After closure, historical REPRESENTABLE findings may never regress while a MODEL_GAP
 * may improve only because a later independently authorized semantic correction changes Core.
 */
class CertificateLifecycleBaselineVerifier(
    private val rootDir: File = FlowRepository.root(),
    private val evaluator: CertificateLifecycleFalsification = CertificateLifecycleFalsification(rootDir)
) {
    fun verify(
        current: CertificateLifecycleFalsificationReport = evaluator.evaluate()
    ): CertificateLifecycleBaselineVerification {
        val errors = mutableListOf<String>()
        val baseline = runCatching { loadBaseline() }.getOrElse { error ->
            return failed(error)
        }
        val lifecycleStatus = runCatching { loadLifecycleStatus() }.getOrElse { error ->
            return failed(error)
        }

        if (baseline.kind != KIND || baseline.version != VERSION) {
            errors += "EF-05 baseline must use $KIND version $VERSION."
        }
        if (baseline.facts.isEmpty()) {
            errors += "EF-05 baseline must record at least one historical fact."
        }

        val baselineKeys = baseline.facts.map(::key)
        if (baselineKeys.distinct().size != baselineKeys.size) {
            errors += "EF-05 baseline contains duplicate case/fact identities."
        }
        val initialOutcomes = baseline.facts.map { it.initialOutcome }.toSet()
        if (ExternalFalsificationOutcome.REPRESENTABLE !in initialOutcomes ||
            ExternalFalsificationOutcome.MODEL_GAP !in initialOutcomes
        ) {
            errors += "EF-05 baseline must preserve the mixed initial falsification result rather than a manufactured all-green or all-gap snapshot."
        }

        val currentByKey = current.findings.associateBy(::key)
        val baselineKeySet = baselineKeys.toSet()
        val currentKeySet = currentByKey.keys
        if (baselineKeySet != currentKeySet) {
            val missing = (baselineKeySet - currentKeySet).sorted()
            val unexpected = (currentKeySet - baselineKeySet).sorted()
            if (missing.isNotEmpty()) {
                errors += "EF-05 current evaluation is missing baseline facts: ${missing.joinToString()}."
            }
            if (unexpected.isNotEmpty()) {
                errors += "EF-05 current evaluation contains unbaselined facts: ${unexpected.joinToString()}."
            }
        }

        baseline.facts.forEach { historical ->
            val currentFinding = currentByKey[key(historical)] ?: return@forEach
            if (historical.observationRef != currentFinding.observationRef) {
                errors += "EF-05 fact '${key(historical)}' observation identity drifted: baseline=${historical.observationRef} current=${currentFinding.observationRef}."
            }
            if (historical.requirement != currentFinding.requirement) {
                errors += "EF-05 fact '${key(historical)}' typed requirement drifted: baseline=${historical.requirement} current=${currentFinding.requirement}."
            }

            when {
                lifecycleStatus != COMPLETE_STATUS && historical.initialOutcome != currentFinding.outcome ->
                    errors += "EF-05 initial snapshot mismatch for '${key(historical)}': baseline=${historical.initialOutcome} current=${currentFinding.outcome}; active/validating baseline recording must exactly match live evaluation."
                lifecycleStatus == COMPLETE_STATUS &&
                    historical.initialOutcome == ExternalFalsificationOutcome.REPRESENTABLE &&
                    currentFinding.outcome != ExternalFalsificationOutcome.REPRESENTABLE ->
                    errors += "EF-05 representability regression for '${key(historical)}': the historical REPRESENTABLE fact is now ${currentFinding.outcome}."
            }
        }

        return CertificateLifecycleBaselineVerification(
            status = if (errors.isEmpty()) "PASS" else "FAIL",
            errors = errors
        )
    }

    private fun loadBaseline(): CertificateLifecycleBaseline {
        val file = File(rootDir, BASELINE_PATH)
        require(file.isFile) { "Missing EF-05 falsification baseline: ${file.path}" }
        return try {
            FlowYaml.readStrict(file, CertificateLifecycleBaseline::class.java)
        } catch (error: FlowYamlException) {
            throw IllegalArgumentException(
                "Invalid EF-05 falsification baseline '${file.path}': ${error.message ?: error.javaClass.simpleName}",
                error
            )
        }
    }

    private fun loadLifecycleStatus(): String {
        val file = File(rootDir, WORK_PACKAGE_PATH)
        require(file.isFile) { "Missing EF-05 work package: ${file.path}" }
        val document = runCatching { FlowYaml.readMap(file) }.getOrElse { error ->
            throw IllegalArgumentException(
                "Invalid EF-05 work package '${file.path}': ${error.message ?: error.javaClass.simpleName}",
                error
            )
        }
        val status = document["status"]?.toString()?.trim().orEmpty()
        require(status in LIFECYCLE_STATUSES) {
            "EF-05 work package status must be one of ${LIFECYCLE_STATUSES.sorted().joinToString()}, got '$status'."
        }
        return status
    }

    private fun failed(error: Throwable) = CertificateLifecycleBaselineVerification(
        status = "FAIL",
        errors = listOf(error.message ?: error.javaClass.simpleName)
    )

    private fun key(fact: CertificateLifecycleBaselineFact): String = "${fact.caseId}::${fact.factId}"
    private fun key(finding: CertificateLifecycleFinding): String = "${finding.caseId}::${finding.factId}"

    companion object {
        const val BASELINE_PATH = "conformance/corpus/external/baselines/certificate-lifecycle.yaml"
        const val WORK_PACKAGE_PATH = ".flow-agent/work-packages/certificate-lifecycle-falsification.yaml"
        const val KIND = "FlowCertificateLifecycleFalsificationBaseline"
        const val VERSION = "1.0"
        private const val COMPLETE_STATUS = "complete"
        private val LIFECYCLE_STATUSES = setOf("active", "validating", COMPLETE_STATUS)
    }
}

class CertificateLifecycleConformanceRunner(private val rootDir: File = FlowRepository.root()) {
    fun checks(): List<ConformanceCheck> {
        val evaluation = runCatching { CertificateLifecycleFalsification(rootDir).evaluate() }
        val report = evaluation.getOrNull()
        val evaluationCheck = ConformanceCheck(
            EVALUATION_CHECK,
            report != null,
            evaluation.exceptionOrNull()?.let { it.message ?: it.javaClass.simpleName }
        )
        if (report == null) {
            return listOf(
                evaluationCheck,
                ConformanceCheck(BASELINE_CHECK, false, "EF-05 baseline cannot be verified because domain evaluation failed.")
            )
        }

        val verification = CertificateLifecycleBaselineVerifier(rootDir).verify(report)
        return listOf(
            evaluationCheck,
            ConformanceCheck(
                BASELINE_CHECK,
                verification.status == "PASS",
                verification.errors.takeIf { it.isNotEmpty() }?.joinToString(" | ")
            )
        )
    }

    companion object {
        const val EVALUATION_CHECK = "conformance.ef-05.certificate-lifecycle-evaluation"
        const val BASELINE_CHECK = "conformance.ef-05.certificate-lifecycle-baseline"
    }
}
