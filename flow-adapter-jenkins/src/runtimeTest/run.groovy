// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import groovy.json.JsonOutput
import com.cloudbees.plugins.credentials.CredentialsScope
import com.cloudbees.plugins.credentials.SystemCredentialsProvider
import com.cloudbees.plugins.credentials.domains.Domain
import hudson.util.Secret
import org.jenkinsci.plugins.plaincredentials.impl.StringCredentialsImpl
import org.jenkinsci.plugins.structs.describable.UninstantiatedDescribable
import org.jenkinsci.plugins.credentialsbinding.impl.StringBinding
import hudson.init.InitMilestone
import jenkins.model.Jenkins
import org.jenkinsci.plugins.workflow.cps.CpsFlowDefinition
import org.jenkinsci.plugins.workflow.job.WorkflowJob
import org.jenkinsci.plugins.workflow.cps.nodes.StepAtomNode
import org.jenkinsci.plugins.workflow.graph.FlowGraphWalker
import org.jenkinsci.plugins.workflow.graph.FlowNode
import org.jenkinsci.plugins.workflow.graph.BlockEndNode
import org.jenkinsci.plugins.workflow.cps.nodes.StepStartNode
import org.jenkinsci.plugins.workflow.actions.ThreadNameAction
import org.jenkinsci.plugins.workflow.actions.ArgumentsAction
import org.jenkinsci.plugins.workflow.actions.ErrorAction
import org.jenkinsci.plugins.workflow.support.steps.input.InputAction
import org.jenkinsci.plugins.workflow.support.actions.PauseAction
import org.jenkinsci.plugins.workflow.steps.FlowInterruptedException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

// Test controller only: no published host ports, user credentials or production jobs.
// Only the shared immutable checkout scenario gets public Git egress; legacy fixtures stay offline.
Thread.start('checkout-certification') {
    def output = new File('/evidence/runtime.json')
    def daemon = null
    def sha256 = { byte[] bytes -> MessageDigest.getInstance('SHA-256').digest(bytes).encodeHex().toString() }
    try {
        def scenario = System.getenv('FLOW_CERTIFICATION_SCENARIO') ?: 'jenkins-checkout-runtime'
        def workspaceScenario = scenario in ['jenkins-parallel-workspaces-approve-runtime', 'jenkins-parallel-workspaces-reject-runtime',
            'jenkins-parallel-workspaces-fail-fast-approve-runtime', 'jenkins-parallel-workspaces-cancel-runtime', 'jenkins-parallel-workspaces-failure-runtime']
        def secretCondition = scenario == 'jenkins-secret-condition-runtime'
        def checkoutResult = scenario.startsWith('jenkins-checkout-result-')
        def inventories = [
            'jenkins-checkout-result-composition-runtime': ['baseline', 'omitted-first-binding', 'substituted-second-binding', 'omitted-inner-binding'],
            'jenkins-checkout-result-true-runtime': ['baseline', 'omitted-binding', 'substituted-binding'],
            'jenkins-checkout-result-false-runtime': ['baseline', 'substituted-binding', 'bypassed-guard'],
            'jenkins-checkout-result-failure-runtime': ['baseline', 'omitted-failure', 'suppressed-failure'],
            'jenkins-secret-condition-runtime': ['baseline', 'omitted-binding', 'substituted-binding'],
            'jenkins-parallel-workspaces-fail-fast-approve-runtime': ['baseline', 'aliased-workspaces', 'swapped-workspaces', 'omitted-left-checkout', 'early-branch-work', 'early-successor'],
            'jenkins-parallel-workspaces-cancel-runtime': ['baseline', 'disabled-cancellation', 'suppressed-rejection', 'early-branch-work', 'early-successor'],
            'jenkins-parallel-workspaces-failure-runtime': ['baseline', 'disabled-cancellation', 'omitted-failure', 'suppressed-failure', 'early-successor'],
            'jenkins-parallel-workspaces-approve-runtime': ['baseline', 'aliased-workspaces', 'swapped-workspaces', 'omitted-left-checkout', 'early-branch-work', 'early-successor'],
            'jenkins-parallel-workspaces-reject-runtime': ['baseline', 'suppressed-rejection', 'early-branch-work', 'early-successor'],
            'jenkins-parallel-approve-runtime': ['baseline', 'serialized-branches', 'omitted-parallel', 'early-successor'],
            'jenkins-parallel-reject-runtime': ['baseline', 'suppressed-rejection', 'early-successor'],
            'jenkins-parallel-fail-fast-approve-runtime': ['baseline', 'early-successor'],
            'jenkins-parallel-cancel-runtime': ['baseline', 'disabled-cancellation', 'suppressed-rejection', 'early-successor'],
            'jenkins-match-selected-runtime': ['baseline', 'flattened-cases', 'omitted-selected'],
            'jenkins-match-default-runtime': ['baseline', 'substituted-default', 'omitted-default'],
            'jenkins-match-empty-runtime': ['baseline', 'empty-fallthrough', 'omitted-successor'],
            'jenkins-match-failure-runtime': ['baseline', 'omitted-failure', 'suppressed-failure'],
            'jenkins-loop-order-runtime': ['baseline', 'reversed-items', 'deduplicated-items'],
            'jenkins-loop-empty-runtime': ['baseline', 'forced-iteration', 'omitted-successor'],
            'jenkins-loop-failure-runtime': ['baseline', 'omitted-failure', 'suppressed-failure'],
            'jenkins-retry-failure-runtime': ['baseline', 'flattened-retry', 'excess-attempts'],
            'jenkins-retry-success-runtime': ['baseline', 'omitted-body', 'repeated-success'],
            'jenkins-shared-condition-true-runtime': ['baseline', 'omitted-checkout', 'inverted-condition'],
        'jenkins-shared-condition-false-runtime': ['baseline', 'flattened-condition', 'inverted-condition'],
        'jenkins-shared-checkout-runtime': ['baseline', 'omitted-checkout', 'substituted-revision'],
            'jenkins-checkout-runtime': ['baseline', 'omitted-checkout', 'substituted-branch'],
            'jenkins-failure-runtime': ['baseline', 'omitted-failure', 'suppressed-failure'],
            'jenkins-condition-true-runtime': ['baseline', 'flattened-conditions', 'inverted-conditions'],
            'jenkins-condition-false-runtime': ['baseline', 'flattened-conditions', 'inverted-conditions'],
            'jenkins-error-failure-runtime': ['baseline', 'omitted-handler', 'suppressed-propagation'],
            'jenkins-error-success-runtime': ['baseline', 'unconditional-handler', 'omitted-body'],
            'jenkins-recovery-failure-runtime': ['baseline', 'omitted-handler', 'rethrown-failure', 'omitted-continuation'],
            'jenkins-recovery-success-runtime': ['baseline', 'unconditional-handler', 'omitted-continuation'],
            'jenkins-approval-approve-runtime': ['baseline', 'omitted-approval', 'late-approval'],
            'jenkins-approval-reject-runtime': ['baseline', 'omitted-approval', 'late-approval', 'suppressed-rejection']
        ]
        if (!inventories.containsKey(scenario)) throw new IllegalArgumentException('Unknown certification scenario')
        def sharedCheckout = (scenario == 'jenkins-shared-checkout-runtime' || scenario.startsWith('jenkins-shared-condition-'))
        def jenkins = Jenkins.get()
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(120)
        while (jenkins.getInitLevel() != InitMilestone.COMPLETED) {
            if (System.nanoTime() > deadline) throw new IllegalStateException('Controller initialization timed out')
            Thread.sleep(100)
        }
        jenkins.setNumExecutors(1)
        // Values exist only in this disposable controller, never in source, evidence or caller inputs.
        def canaries = secretCondition ? ['fixture-' + UUID.randomUUID(), 'other-' + UUID.randomUUID()] : []
        if (secretCondition) {
            if (canaries[0] == canaries[1]) throw new IllegalStateException('Distinct fixture values required')
            def store = SystemCredentialsProvider.getInstance().getStore()
            [leftToken: canaries[0], rightToken: canaries[0], differentToken: canaries[1]].each { identity, value ->
                if (!store.addCredentials(Domain.global(), new StringCredentialsImpl(CredentialsScope.GLOBAL,
                    identity, 'Disposable conformance fixture', Secret.fromString(value))))
                    throw new IllegalStateException('Cannot provision fixture credentials')
            }
        }
        if (!sharedCheckout) {
            daemon = new ProcessBuilder('git', '-c', 'safe.directory=/fixture/repository.git', 'daemon', '--export-all', '--reuseaddr',
                '--base-path=/fixture', '--listen=127.0.0.1', '--port=9418')
                .redirectErrorStream(true).redirectOutput(new File('/evidence/git-daemon.log')).start()
            // Establish repository availability separately from the behavior under test.
            boolean available = false
            for (int attempt = 0; attempt < 30 && !available; attempt++) {
                def probe = new ProcessBuilder('git', 'ls-remote', 'git://127.0.0.1:9418/repository.git')
                    .redirectErrorStream(true).redirectOutput(new File('/evidence/git-probe.log')).start()
                if (!probe.waitFor(2, TimeUnit.SECONDS)) probe.destroyForcibly()
                else {
                    def refs = new File('/evidence/git-probe.log').getText('UTF-8').readLines()
                    available = probe.exitValue() == 0 &&
                        refs.any { it.endsWith('\trefs/heads/selected') } &&
                        refs.any { it.endsWith('\trefs/heads/alternate') } &&
                        !refs.any { it.endsWith('\trefs/heads/missing-revision') }
                }
                if (!available) Thread.sleep(200)
            }
            if (!available) throw new IllegalStateException('Fixture Git server is unavailable')
        }
        def results = []
        def nativeSteps = { build, name ->
            new FlowGraphWalker(build.getExecution()).findAll {
                it instanceof StepAtomNode && it.getDescriptor()?.getFunctionName() == name
            }.sort { Integer.parseInt(it.getId()) }
        }
        def readMarker = { workspace ->
            def file = workspace.child('marker.txt')
            if (file.exists() && file.length() > 1024) throw new IllegalStateException('Oversized workspace observation')
            file.exists() ? file.readToString() : null
        }
        def branchStart = { node -> node.getEnclosingBlocks().find { it.getAction(ThreadNameAction) != null } }
        def branchComplete = { build, node ->
            def start = branchStart(node)
            start != null && new FlowGraphWalker(build.getExecution()).any {
                it instanceof BlockEndNode && it.getStartNode().getId() == start.getId()
            }
        }
        def workspaceSnapshot = { build, workspace ->
            // Fixed fixture observation locations, independent of generated dir arguments and mutant IDs.
            def rows = nativeSteps(build, 'git').collect { node ->
                def owner = branchStart(node)?.getAction(ThreadNameAction)?.getThreadName()
                def directory = node.getEnclosingBlocks().find {
                    it instanceof StepStartNode && !it.isBody() && it.getDescriptor()?.getFunctionName() == 'dir'
                }
                [branch: ArgumentsAction.getArguments(node).get('branch'), parallelBranch: owner,
                 directory: directory == null ? null : ArgumentsAction.getArguments(directory).get('path')]
            }
            [leftMarker: readMarker(workspace.child('.flow-parallel/parallel_1_branch_1')),
             rightMarker: readMarker(workspace.child('.flow-parallel/parallel_1_branch_2')), checkouts: rows]
        }
        def inputFailure = { error ->
            [type: error.getClass().getName(),
             result: error instanceof FlowInterruptedException ? error.getResult().toString() : null,
             causes: error instanceof FlowInterruptedException ? error.getCauses().collect { it.getClass().getName() } : []]
        }
        inventories[scenario].each { id ->
            def artifact = new File('/artifacts/' + id + '.Jenkinsfile').getText('UTF-8')
            def job = jenkins.createProject(WorkflowJob, id)
            job.setDefinition(new CpsFlowDefinition(artifact, true))
            def future = job.scheduleBuild2(0)
            def pending = null
            def decision = 'none'
            def parallelEvidence = null
            if (scenario.startsWith('jenkins-parallel-')) {
                def started = future.getStartCondition().get(60, TimeUnit.SECONDS)
                def activeInputs = {
                    def action = started.getAction(InputAction)
                    (action == null ? [] : action.getExecutions().findAll { !it.isSettled() })
                        .sort { it.getInput().getMessage() }
                }
                def pausedInputs = { inputs -> inputs.every { PauseAction.isPaused(it.getContext().get(FlowNode)) } }
                def snapshot = { inputs ->
                    if (inputs.isEmpty()) return null
                    if (inputs.size() > 2 || !pausedInputs(inputs)) throw new IllegalStateException('Invalid parallel input inventory')
                    def value = [messages: inputs.collect { it.getInput().getMessage() }, paused: true,
                     checkoutCount: nativeSteps(started, 'git').size(), marker: readMarker(jenkins.getWorkspaceFor(job)),
                     building: started.isBuilding(), complete: started.getExecution().isComplete()]
                    if (workspaceScenario) value.workspaces = workspaceSnapshot(started, jenkins.getWorkspaceFor(job))
                    value
                }
                // A bounded observation window lets serialization complete as a distinguishable mutant.
                // Neither run identity nor generated pipeline instrumentation selects these observations.
                long overlapDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10)
                def inputs = []
                while (!future.isDone()) {
                    inputs = activeInputs()
                    if (pausedInputs(inputs) && (inputs.size() == 2 || !inputs.isEmpty() && System.nanoTime() > overlapDeadline)) break
                    if (System.nanoTime() > overlapDeadline && inputs.isEmpty()) throw new IllegalStateException('Parallel input observation timed out')
                    Thread.sleep(100)
                }
                if (future.isDone()) inputs = []
                parallelEvidence = [initialPending: snapshot(inputs), afterFirst: null, decisions: []]
                if (!inputs.isEmpty()) {
                    def first = inputs[0]
                    def message = first.getInput().getMessage()
                    def cancellation = scenario in ['jenkins-parallel-cancel-runtime', 'jenkins-parallel-workspaces-cancel-runtime', 'jenkins-parallel-workspaces-failure-runtime']
                    def reject = scenario in ['jenkins-parallel-reject-runtime', 'jenkins-parallel-workspaces-reject-runtime',
                        'jenkins-parallel-cancel-runtime', 'jenkins-parallel-workspaces-cancel-runtime']
                    parallelEvidence.decisions.add([message: message, action: reject ? 'reject' : 'approve'])
                    if (reject) first.doAbort() else first.doProceedEmpty()
                    long joinDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(30)
                    // Allow the rejected branch to reach its native error before observing its sibling.
                    while (!future.isDone()) {
                        inputs = activeInputs()
                        def firstNode = nativeSteps(started, 'input').find { ArgumentsAction.getArguments(it).get('message') == message }
                        def settled = first.isSettled() && firstNode != null && !PauseAction.isPaused(firstNode) &&
                            (!reject || firstNode.getError() != null) &&
                            (!workspaceScenario || branchComplete(started, firstNode))
                        // Give native cancellation the entire bounded window. A still-pending sibling
                        // is recorded and released only afterwards, so disabling failFast is falsifiable.
                        if (settled && !inputs.isEmpty() && pausedInputs(inputs) &&
                            (!cancellation || System.nanoTime() > joinDeadline)) break
                        if (System.nanoTime() > joinDeadline) throw new IllegalStateException('Parallel join observation timed out')
                        Thread.sleep(100)
                    }
                    if (future.isDone()) inputs = []
                    parallelEvidence.afterFirst = snapshot(inputs)
                    inputs.each { input ->
                        parallelEvidence.decisions.add([message: input.getInput().getMessage(), action: 'approve'])
                        input.doProceedEmpty()
                    }
                }
            }
            if (scenario.startsWith('jenkins-approval-')) {
                def started = future.getStartCondition().get(60, TimeUnit.SECONDS)
                long inputDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(60)
                while (!future.isDone()) {
                    if (System.nanoTime() > inputDeadline) throw new IllegalStateException('Input observation timed out')
                    def action = started.getAction(InputAction)
                    def inputs = action == null ? [] : action.getExecutions().findAll { !it.isSettled() }
                    if (!inputs.isEmpty()) {
                        if (inputs.size() != 1) throw new IllegalStateException('Unexpected pending input inventory')
                        def input = inputs[0]
                        def inputNodes = nativeSteps(started, 'input')
                        if (inputNodes.size() != 1 || !PauseAction.isPaused(inputNodes[0])) {
                            Thread.sleep(100)
                            continue
                        }
                        // Observe the actual pending input before submitting a test decision.
                        // The generated pipeline is never instrumented or modified by the observer.
                        pending = [message: input.getInput().getMessage(), activeInputs: inputs.size(), paused: true,
                            checkoutCount: nativeSteps(started, 'git').size(), marker: readMarker(jenkins.getWorkspaceFor(job)),
                            building: started.isBuilding(), complete: started.getExecution().isComplete()]
                        if (!pending.building || pending.complete) throw new IllegalStateException('Input is not pending')
                        decision = scenario == 'jenkins-approval-approve-runtime' ? 'approve' : 'reject'
                        if (decision == 'approve') input.doProceedEmpty()
                        else input.doAbort()
                        break
                    }
                    Thread.sleep(100)
                }
            }
            def build = future.get(120, TimeUnit.SECONDS)
            if (build.isBuilding() || !build.getExecution().isComplete()) throw new IllegalStateException('Incomplete pipeline build')
            def workspace = jenkins.getWorkspaceFor(job)
            def marker = workspace.child('marker.txt')
            if (marker.exists() && marker.length() > 1024) throw new IllegalStateException('Oversized workspace observation')
            // Inspect actual executed native steps, including caught errors, without changing pipeline bytes.
            def checkouts = nativeSteps(build, sharedCheckout ? 'checkout' : 'git')
            if (checkouts.collect { it.getId() }.unique().size() != checkouts.size())
                throw new IllegalStateException('Native checkout invocations must have distinct execution identities')
            def errors = checkouts.findAll { it.getError() != null }.collect {
                def error = it.getError().getError()
                [type: error.getClass().getName(), message: error.getMessage()]
            }
            def record = [id: id, result: build.getResult().toString(), finished: true,
                marker: marker.exists() ? marker.readToString() : null,
                checkoutCount: checkouts.size(), checkoutErrors: errors,
                artifactSha256: sha256(job.getDefinition().getScript().getBytes('UTF-8')),
                buildNumber: build.getNumber()]
            // Observe persisted native binding arguments, not generated text or the mutant identity.
            if (secretCondition) {
                def nodes = new FlowGraphWalker(build.getExecution()).findAll {
                    it instanceof StepStartNode && !it.isBody() && it.getDescriptor()?.getFunctionName() == 'withCredentials'
                }
                def bindings = nodes.collectMany { node ->
                    def values = ArgumentsAction.getResolvedArguments(node).get('bindings')
                    if (!(values instanceof List)) throw new IllegalStateException('Missing native binding arguments')
                    values.collect { value ->
                        if (!(value instanceof UninstantiatedDescribable) || value.getModel()?.getType() != StringBinding)
                            throw new IllegalStateException('Expected native string credentials binding')
                        def arguments = value.getArguments()
                        [credentialsId: arguments.get('credentialsId'), variable: arguments.get('variable')]
                    }
                }.sort { it.variable }
                // Read the entire log within a hard budget; do not archive a log containing a canary.
                def bytes = build.getLogInputStream().withCloseable { it.readNBytes(1048577) }
                if (bytes.length > 1048576) throw new IllegalStateException('Secret fixture build log exceeds budget')
                def logText = new String(bytes, 'UTF-8')
                def leaked = canaries.any { logText.contains(it) }
                if (leaked) throw new IllegalStateException('Fixture canary found in build log')
                record.secrets = [bindings: bindings, canaryInBuildLog: false]
            }
            if (workspaceScenario) record.workspaces = workspaceSnapshot(build, workspace)
            if (checkoutResult || scenario.startsWith('jenkins-loop-') || scenario.startsWith('jenkins-match-')) {
                record.checkoutBranches = checkouts.collect { node ->
                    def branch = ArgumentsAction.getArguments(node).get('branch')
                    if (!(branch instanceof String) || branch.length() < 1 || branch.length() > 256)
                        throw new IllegalStateException('Missing or invalid native checkout branch argument')
                    branch
                }
            }
            if (sharedCheckout) {
                // Observe the completed workspace independently; the pipeline bytes are unchanged.
                if (workspace.isRemote()) throw new IllegalStateException('Expected the disposable controller workspace')
                def repository = workspace.child('.git')
                def observed = workspace.child('.flow-agent/work-packages/behavioral-adapter-certification.yaml')
                if (!repository.exists()) {
                    if (workspace.exists() && !workspace.list().isEmpty()) throw new IllegalStateException('Omitted checkout workspace is not empty')
                    record.revision = null
                    record.markerSha256 = null
                } else {
                    if (!repository.isDirectory() || !observed.exists() || observed.length() < 1 || observed.length() > 65536)
                        throw new IllegalStateException('Missing or oversized shared fixture observation')
                    def probeLog = new File('/evidence/' + id + '-revision.log')
                    def probe = new ProcessBuilder('git', '-C', workspace.getRemote(), 'rev-parse', 'HEAD')
                        .redirectErrorStream(true).redirectOutput(probeLog).start()
                    if (!probe.waitFor(30, TimeUnit.SECONDS)) {
                        probe.destroyForcibly()
                        throw new IllegalStateException('Git revision observation timed out')
                    }
                    def revision = probeLog.getText('UTF-8').trim()
                    if (probe.exitValue() != 0 || !(revision ==~ /[0-9a-f]{40}/)) throw new IllegalStateException('Invalid Git revision observation')
                    record.revision = revision
                    record.markerSha256 = observed.read().withCloseable { input -> sha256(input.readAllBytes()) }
                }
            }
            if (scenario.startsWith('jenkins-parallel-')) {
                def inputs = nativeSteps(build, 'input').sort { ArgumentsAction.getArguments(it).get('message') }
                def message = { node -> ArgumentsAction.getArguments(node).get('message') }
                def terminal = build.getExecution().getCauseOfFailure()
                def origin = terminal == null ? null : ErrorAction.findOrigin(terminal, build.getExecution())
                def originInput = inputs.find { it.getId() == origin?.getId() }
                record.parallel = [inputMessages: inputs.collect { message(it) },
                    initialPending: parallelEvidence.initialPending, afterFirst: parallelEvidence.afterFirst,
                    decisions: parallelEvidence.decisions,
                    inputErrors: inputs.findAll { it.getError() != null }.collect {
                        inputFailure(it.getError().getError()) + [inputMessage: message(it)] },
                    terminalError: terminal == null ? null : inputFailure(terminal) + [inputMessage: originInput == null ? null : message(originInput)]]
            }
            if (scenario.startsWith('jenkins-approval-')) {
                def inputs = nativeSteps(build, 'input')
                def terminal = build.getExecution().getCauseOfFailure()
                def origin = terminal == null ? null : ErrorAction.findOrigin(terminal, build.getExecution())
                def inputIndex = origin == null ? -1 : inputs.findIndexOf { it.getId() == origin.getId() }
                record.approval = [inputCount: inputs.size(),
                    inputErrors: inputs.findAll { it.getError() != null }.collect { inputFailure(it.getError().getError()) },
                    pending: pending, decision: decision,
                    terminalError: terminal == null ? null : inputFailure(terminal) + [inputIndex: inputIndex < 0 ? null : inputIndex + 1]]
            }
            if (checkoutResult || scenario in ['jenkins-parallel-workspaces-failure-runtime', 'jenkins-recovery-failure-runtime', 'jenkins-recovery-success-runtime',
                             'jenkins-retry-failure-runtime', 'jenkins-retry-success-runtime',
                             'jenkins-loop-order-runtime', 'jenkins-loop-empty-runtime', 'jenkins-loop-failure-runtime',
                             'jenkins-match-selected-runtime', 'jenkins-match-default-runtime', 'jenkins-match-empty-runtime', 'jenkins-match-failure-runtime']) {
                record.checkoutErrorIndices = checkouts.withIndex().findAll { node, index -> node.getError() != null }
                    .collect { node, index -> index + 1 }
            }
            if (checkoutResult || scenario in ['jenkins-parallel-workspaces-failure-runtime', 'jenkins-error-failure-runtime', 'jenkins-error-success-runtime',
                             'jenkins-recovery-failure-runtime', 'jenkins-recovery-success-runtime',
                             'jenkins-retry-failure-runtime', 'jenkins-retry-success-runtime',
                             'jenkins-loop-order-runtime', 'jenkins-loop-empty-runtime', 'jenkins-loop-failure-runtime',
                             'jenkins-match-selected-runtime', 'jenkins-match-default-runtime', 'jenkins-match-empty-runtime', 'jenkins-match-failure-runtime']) {
                def terminal = build.getExecution().getCauseOfFailure()
                def origin = terminal == null ? null : ErrorAction.findOrigin(terminal, build.getExecution())
                def checkoutIndex = origin == null ? -1 : checkouts.findIndexOf { it.getId() == origin.getId() }
                record.terminalError = terminal == null ? null : [type: terminal.getClass().getName(),
                    message: terminal.getMessage(), checkoutIndex: checkoutIndex < 0 ? null : checkoutIndex + 1]
            }
            results.add(record)
            new File('/evidence/' + id + '.log').setText(build.getLog(2000).join('\n') + '\n', 'UTF-8')
        }
        def plugins = jenkins.pluginManager.plugins.findAll { it.isActive() }
            .collectEntries { [(it.shortName): it.version] }.sort()
        output.setText(JsonOutput.toJson([status: 'completed', jenkins: Jenkins.VERSION,
            java: System.getProperty('java.version'), plugins: plugins, runs: results]) + '\n', 'UTF-8')
        System.exit(0)
    } catch (Throwable failure) {
        output.setText(JsonOutput.toJson([status: 'infrastructure-failure',
            type: failure.class.name, message: failure.message]) + '\n', 'UTF-8')
        failure.printStackTrace()
        System.exit(1)
    } finally {
        if (daemon != null) daemon.destroyForcibly()
    }
}
