// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import groovy.json.JsonOutput
import groovy.json.JsonSlurper
import hudson.init.InitMilestone
import hudson.model.ParametersAction
import hudson.model.ParametersDefinitionProperty
import hudson.model.TextParameterDefinition
import jenkins.model.Jenkins
import org.jenkinsci.plugins.workflow.cps.CpsFlowDefinition
import org.jenkinsci.plugins.workflow.job.WorkflowJob
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

// Runs only inside a disposable, network-isolated CI controller.
Thread.start('native-regression') {
    def evidenceDir = new File(System.getenv('FLOW_EVIDENCE') ?: '/evidence')
    def evidence = new File(evidenceDir, 'runtime.json')
    def save = { Map result ->
        def pending = new File(evidenceDir, 'runtime.tmp')
        pending.setText(JsonOutput.toJson(result), 'UTF-8')
        if (!pending.renameTo(evidence)) throw new IllegalStateException('Cannot publish runtime evidence')
    }
    def rows = []
    try {
        def jenkins = Jenkins.get()
        long deadline = System.nanoTime() + TimeUnit.MINUTES.toNanos(3)
        while (jenkins.getInitLevel() != InitMilestone.COMPLETED) {
            if (System.nanoTime() > deadline) throw new IllegalStateException('Controller startup timeout')
            Thread.sleep(100)
        }
        jenkins.setNumExecutors(2)
        def command = { List<String> args, File cwd ->
            def process = new ProcessBuilder(args.collect { it.toString() }).directory(cwd).redirectErrorStream(true).start()
            def content = new StringBuffer()
            def stdout = process.consumeProcessOutputStream(content)
            def stderr = process.consumeProcessErrorStream(content)
            if (!process.waitFor(30, TimeUnit.SECONDS)) { process.destroyForcibly(); throw new IllegalStateException('Fixture command timeout') }
            stdout.join(); stderr.join()
            if (process.exitValue() != 0) throw new IllegalStateException("Fixture command failed: $args: $content")
            content.toString()
        }
        def fixture = new File(System.getenv('FLOW_FIXTURE') ?: '/fixture')
        def definitions = new JsonSlurper().parse(new File(fixture, 'worlds.json'))
        def source = new File(fixture, 'Jenkinsfile').getText('UTF-8')
        def testJob = jenkins.createProject(WorkflowJob, 'gateway-smoke')
        testJob.addProperty(new ParametersDefinitionProperty(new TextParameterDefinition('input', '', 'Rendered manifest')))
        def notifyJob = jenkins.createProject(WorkflowJob, 'helm-maintainers')
        notifyJob.addProperty(new ParametersDefinitionProperty(
            new TextParameterDefinition('subject', '', 'Subject'), new TextParameterDefinition('body', '', 'Body')))
        notifyJob.setDefinition(new CpsFlowDefinition("echo 'Recorded CI fixture notification'", true))
        definitions.each { world ->
            def remote = new File(fixture, world.id)
            // Bind-mounted fixtures belong to the host user. The local Git transport's
            // upload-pack process reads protected global configuration, not the caller's
            // GIT_CONFIG_* overrides. Trust only these known read-only fixture paths.
            [remote.absolutePath, new File(remote, '.git').absolutePath].each { path ->
                command(['git', 'config', '--global', '--add', 'safe.directory', path], fixture)
            }
            command(['git', 'config', '--global', '--replace-all',
                "url.file://${remote.absolutePath}/.insteadOf", 'https://github.com/horistum-example/infra-charts.git'], fixture)
            def priorTests = testJob.getNextBuildNumber()
            def priorNotices = notifyJob.getNextBuildNumber()
            testJob.setDefinition(new CpsFlowDefinition("""
                if (!params.input.contains('kind: ConfigMap') || !params.input.contains('environment: pilot')) {
                    error('Regression received an invalid rendered manifest')
                }
                ${world.fault == 'test' ? "error('Injected regression failure')" : "echo 'Regression passed'"}
            """, true))
            def job = jenkins.createProject(WorkflowJob, "regression-${world.id}")
            // The exported artifact is supplied byte for byte. No pipeline wrappers or substitutions.
            job.setDefinition(new CpsFlowDefinition(source, true))
            def future = job.scheduleBuild2(0)
            if (future == null) throw new IllegalStateException('Pipeline was not scheduled')
            def build = future.get(180, TimeUnit.SECONDS)
            def testRuns = testJob.getBuilds().findAll { it.number >= priorTests }
            def noticeRuns = notifyJob.getBuilds().findAll { it.number >= priorNotices }
            def inputs = testRuns.collect { it.getAction(ParametersAction)?.getParameter('input')?.value }
            def oracle = world.fault in ['checkout', 'render'] ? null : command(
                ['helm', 'template', '--values', 'env/pilot.yaml', '--', 'charts/gateway'], remote)
            new File(evidenceDir, "${world.id}.log").setText(build.getLog(10000).join('\n'), 'UTF-8')
            rows << [id: world.id, result: build.getResult().toString(), inputs: inputs,
                     expectedManifest: oracle, testResults: testRuns.collect { it.result.toString() },
                     notifications: noticeRuns.collect { [job: it.parent.name, result: it.result.toString()] }]
            command(['git', 'config', '--global', '--remove-section', "url.file://${remote.absolutePath}/"], fixture)
        }
        save([artifactSha256: MessageDigest.getInstance('SHA-256')
            .digest(new File(fixture, 'Jenkinsfile').bytes).encodeHex().toString(), worlds: rows])
    } catch (Throwable failure) {
        save([error: failure.toString(), worlds: rows])
        failure.printStackTrace()
    }
}
