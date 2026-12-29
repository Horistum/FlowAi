// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.ai.normalization.OperationScopeHint
import org.flowlang.cli.Json
import org.flowlang.intent.StandardCapability

// These historical request fixtures name particular outputs. Supply their
// dependencies locally, without installing them in the generic reader.
internal val exampleTargets = SourceTargetCatalog.of(
    listOf("jenkins", "github-actions", "tekton"),
    mapOf("jenkins" to "Jenkinsfile")
)

class SourceGoalContractTests {
    private val url = "https://example.org/Stone/Watershed.git"
    private val branch = "Release/Ridge-32"
    private val goal = "Write a Jenkinsfile to fetch branch $branch from $url."

    @Test fun exactNamedFieldsComposeWithoutActionSpecificVerbRules() {
        val operands = listOf(
            "data_transform mapping=North-3" to StandardCapability.DATA_TRANSFORM,
            "policy check policy=žluťoučký" to StandardCapability.POLICY_CHECK,
            "NOTIFY subject=東京" to StandardCapability.NOTIFY,
            "validate operation=Šaldova" to StandardCapability.VALIDATE,
            "sync source=E3 destination=Åland" to StandardCapability.SYNC
        )
        for (rows in listOf(operands, operands.reversed(), operands.drop(2) + operands.take(2))) {
            val text = rows.joinToString(", then ") { it.first } + ". Never certificate renew."
            val contract = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(text)))
            assertEquals(rows.map { it.second }, contract.operations.map { it.capability })
            assertEquals(StandardCapability.CERTIFICATE_RENEW, contract.requirements.requirements
                .map { it.check }.filterIsInstance<ForbiddenCapability>().single().capability)
            assertTrue(RequestRequirementsReader.fromSource(contract).isSourceDefined())
        }
    }

    @Test fun namedAndConversationalOperandsHaveTheSameConstraints() {
        fun operations(source: String) = assertIs<SourceGoalContract.Sequence>(
            SourceGoalContract.parse(AiIntentRequest(source))).operations
        assertEquals(
            operations("Fetch branch East from $url, then build image river/reeds:v7 from directory chart."),
            operations("CHECKOUT url=$url branch=East, then BUILD_IMAGE image=river/reeds:v7 path=chart."))
        for (invalid in listOf("checkout url=$url", "checkout url=$url branch=HEAD", "build image path=chart",
                "database migrate database=yard dryRun=yes", "certificate renew certificate=web secret=literal")) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(invalid)), invalid)
        }
    }

    @Test fun malformedOrTypedPortableInputsRemainUnresolved() {
        for (text in listOf(
            "sync source=North", "notify subject=North channel=@1.value", "verify resource=expr:input",
            "NOTIFY subject=secret:value", "notify subject=one Subject=two", "verify resource=North maybe",
            "test suite=red tool=unavailable", "build image image=box:v3 push=yes", "verify resource=true",
            "build image image=box:v3 path=../other", "checkout url=unknown branch=main",
            "run command command=anything", "verify resource=North, then verify resource=North",
            "notify system=abc", "verify resource=7", "verify resource=East. Never notify more"
        )) {
            val result = SourceGoalContract.inspect(AiIntentRequest(text))
            assertNull(result.contract, text)
            assertTrue(result.partial, text)
        }
    }

    @Test fun unrelatedFieldEvidenceCannotClaimAnOperationBeforeScopeReview() {
        val request = AiIntentRequest("Use method=POST path=/active. Otherwise use method=GET path=/deferred.")
        val result = SourceGoalContract.inspect(request)
        assertFalse(result.partial)
        assertNull(result.contract)
        assertTrue(result.embeddedOperand)
        val context = AiIntentContext(operationScope = OperationScopeHint("Night", "channel"))
        val hint = SourceGoalContract.inspect(request.copy(context = context))
        assertEquals("channel", hint.infrastructure?.implementation)
        assertNull(hint.contract)
        assertNull(SourceGoalContract.inspect(AiIntentRequest("VERIFY resource=foo extra=x", context)).infrastructure)
    }

    @Test fun placementSelectsTypedInputsEvenWhenTheNameIsPortable() {
        val request = AiIntentRequest("Run sensor on the existing Lab to verify resource=北, " +
            "then run sensor on the existing Lab to data_transform mapping=@1.result count=2 keep=false.")
        val contract = assertIs<SourceGoalContract.Scoped>(SourceGoalContract.parse(request))
        val operations = contract.requirements.requirements.map { it.check }.filterIsInstance<OperationOccurrence>()
        assertEquals("北", operations.first().inputs["resource"])
        assertEquals(OccurrenceOutput(1, "result"), operations.last().valueFrom["mapping"])
        assertEquals(2, operations.last().inputs["count"])
        assertEquals(false, operations.last().inputs["keep"])
    }

    @Test fun theWholeSentenceDeterminesTargetScopeAndCaseSensitiveLiterals() {
        for ((text, target) in listOf(
            goal to "jenkins",
            "Create a GitHub Actions workflow containing one Git checkout. The branch is $branch and the source is $url." to "github-actions",
            "Check out $url on branch $branch." to null
        )) {
            val contract = assertIs<SourceGoalContract.Checkout>(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets))
            assertEquals(target, contract.target)
            assertEquals(mapOf("branch" to branch, "url" to url), contract.operation.parameters)
            assertEquals(listOf("checkout-scope", "checkout-url", "checkout-branch"), contract.requirements.requirements.map { it.id })
            assertTrue(contract.requirements.requirements.all { it.sourceQuote in text })
        }
    }

    @Test fun incompleteAmbiguousOrQualifiedGoalsRemainUnassessed() {
        for (text in listOf("$goal Then deploy to staging.", "Do not $goal", goal.replace(branch, "bad..ref"),
            goal.replace(branch, "stable/.lock"), goal.replace("example.org", "user@example.org"),
            goal.replace("https:", "ssh:"), goal.replace("Jenkinsfile", "deployment report"), "Create a pipeline for AKS with Terraform", goal + " ".repeat(4096))) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets), text)
        }
        assertNull(SourceGoalContract.parse(AiIntentRequest(goal, AiIntentContext(repositoryUrl = "other")), exampleTargets))
        assertNull(SourceGoalContract.parse(AiIntentRequest(goal, mode = NormalizationMode.EXPLAIN), exampleTargets))
    }

    @Test fun repeatedCapabilitiesAreIdentifiedByLiteralsAndEdgesAreIndependentOfCandidateIds() {
        val text = "Prepare a Jenkinsfile to fetch branch Canary-8 from $url, then fetch branch Upper/Then from $url. Never deploy."
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets))
        val (first, second) = sequence.operations
        assertEquals("Canary-8", first.parameters["branch"])
        assertEquals("Upper/Then", second.parameters["branch"])
        val requirements = sequence.requirements
        assertEquals(7, requirements.formatVersion)
        assertTrue(requirements.requirements.all { it.sourceQuote in text })
        val edge = requirements.requirements.single { it.id == "order-1-2" }
        assertEquals(RequiredOrdering(first, second), edge.check)
        assertTrue(edge.sourceQuote.startsWith(", then "))
        assertIs<ForbiddenCapability>(requirements.requirements.last().check)
        fun decode(doc: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(doc), exampleTargets)
        assertEquals(requirements, decode(requirements))
        assertFailsWith<RequestRequirementsException> { decode(requirements.copy(requirements = requirements.requirements.dropLast(1))) }
        assertFailsWith<RequestRequirementsException> { decode(requirements.copy(formatVersion = 6)) }
    }

    @Test fun coveragePreservesUnconsumedTextAndNeverQuotesNormalizedWhitespace() {
        val prefix = "Verify  resource Basin-8"
        val backup = "back up Basin-8 to Vault-9"
        val request = AiIntentRequest("$prefix, then $backup. Do not deploy.")
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(request, exampleTargets))
        assertEquals(listOf("VERIFY", "BACKUP"), sequence.operations.map { it.capability.name })
        assertTrue(sequence.requirements.requirements.all { it.sourceQuote in request.userText })
        for (unknown in listOf("unless the owner objects", "only if the backup fails", "do not deploy except on Fridays")) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest("$prefix, then $unknown, then $backup."), exampleTargets)
            assertNull(coverage.contract)
            assertTrue(coverage.partial)
            assertEquals(listOf(unknown), coverage.unconsumedClauses)
        }
        for (text in listOf("$prefix, then $prefix.", "$prefix. Never deploy, then $backup.",
                "$prefix or $backup.", "$prefix, then build image test:rc from directory ../outside.",
                "$prefix, then build image invalid/../name:rc.", "$prefix, then build image Upper/Image:rc.")) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets), text)
        }
    }

    @Test fun numberedReleaseTicketsPreserveLiteralsAndReportUnreviewedInstructions() {
        val goal = """
            Create a GitHub Actions workflow for this release check:
            1. Check out $url on branch $branch.
            2. Build image registry.dev.example:5000/ops/log-router:RC.12 from directory ./services/log.router.
            3. Do not push the image.
        """.trimIndent()
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(goal), exampleTargets))
        assertEquals("github-actions", sequence.target)
        assertEquals(mapOf("image" to "registry.dev.example:5000/ops/log-router:RC.12", "path" to "./services/log.router"),
            sequence.operations.last().parameters)
        assertTrue(sequence.requirements.requirements.all { it.sourceQuote in goal })
        val approval = "Obtain release approval"
        for (text in listOf("$goal\n4. $approval.", goal.replace("2. ", "1. "), goal.replace("3. ", "4. "),
                goal.replace("5000", "99999"), goal.replace("./services", "../services"),
                goal.replace("this release check", "deployment to production"))) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(text), exampleTargets)
            assertTrue(coverage.partial, text)
            assertNull(coverage.contract, text)
            if (approval in text) assertEquals(listOf(approval), coverage.unconsumedClauses)
        }
        for (qualified in listOf(AiIntentRequest(goal, AiIntentContext(defaultEnvironment = "qa")),
                AiIntentRequest(goal, mode = NormalizationMode.REPAIR))) {
            assertTrue(SourceGoalContract.inspect(qualified, exampleTargets).partial)
            assertNull(SourceGoalContract.parse(qualified, exampleTargets))
        }
    }

    @Test fun anExplicitWorkspaceSourceBindsTheFollowingBuildAndDoesNotAuthorizeIndependentWork() {
        val context = "packaging.v2"
        val source = "Use $url at ref $branch"
        val build = "Build lab/thermo:rc2 using $context as build context"
        val text = "This pipeline requires a Jenkinsfile. $source. $build. Keep the image local."
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets))
        val (checkout, image) = sequence.operations
        assertEquals(mapOf("url" to url, "branch" to branch), checkout.parameters)
        assertEquals(mapOf("image" to "lab/thermo:rc2", "path" to context), image.parameters)
        val rules = sequence.requirements.requirements
        assertEquals("$source. $build", rules.single { it.check is RequiredOrdering }.sourceQuote)
        assertTrue(rules.any { it.check is DisabledOption })
        for (request in listOf(text, "Jenkinsfile:\n1. $source.\n2. $build.\n3. Keep the build local.")) {
            val checks = assertNotNull(SourceGoalContract.parse(AiIntentRequest(request), exampleTargets)).requirements.requirements
            assertTrue(checks.all { it.sourceQuote in request })
        }
        for (qualified in listOf(text.replace(source, "$source only as an example"),
                text.replace(source, "Do not $source"), text.replace(".git", ".tar.gz"), text.replace(build, "Verify resource thermo"),
                text.replace("local.", "local and publish it tomorrow."))) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(qualified), exampleTargets), qualified)
        }
    }

    @Test fun sentencePunctuationCannotTurnAParentPathIntoTheWorkspaceRoot() {
        for (ending in listOf("", "; Never deploy.")) {
            val prefix = "Verify resource orders, then build image ops/orders:v4 from directory "
            assertNull(SourceGoalContract.parse(AiIntentRequest(prefix + ".." + ending), exampleTargets))
            assertNull(SourceGoalContract.parse(AiIntentRequest(prefix + "src/.." + ending), exampleTargets))
            assertNull(SourceGoalContract.parse(AiIntentRequest(prefix.trimEnd() + "\t.." + ending), exampleTargets))
            val root = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(prefix + "." + ending), exampleTargets))
            assertEquals(".", root.operations.last().parameters["path"])
        }
    }

    @Test fun sourceProvenanceRequiresTheExactObligationsDerivedFromTheOriginalRequest() {
        val contract = assertNotNull(SourceGoalContract.parse(AiIntentRequest(goal), exampleTargets)).requirements
        fun decode(document: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(document), exampleTargets)
        assertEquals(contract, decode(contract))
        for (weaker in listOf(contract.copy(requirements = contract.requirements.dropLast(1)),
            contract.copy(request = AiIntentRequest(goal.replace(branch, "other"))),
            contract.copy(requirements = contract.requirements.reversed()), contract.copy(reviewerId = "operator"),
            contract.copy(confirmation = RequirementConfirmation.CONFIRMED), contract.copy(formatVersion = 5))) {
            assertFailsWith<RequestRequirementsException> { decode(weaker) }
        }
    }
}
