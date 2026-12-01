import com.cloudbees.plugins.credentials.CredentialsScope
import com.cloudbees.plugins.credentials.SecretBytes
import com.cloudbees.plugins.credentials.SystemCredentialsProvider
import com.cloudbees.plugins.credentials.domains.Domain
import hudson.init.InitMilestone
import hudson.plugins.git.GitSCM
import jenkins.model.Jenkins
import org.jenkinsci.plugins.plaincredentials.impl.FileCredentialsImpl
import org.jenkinsci.plugins.workflow.cps.CpsScmFlowDefinition
import org.jenkinsci.plugins.workflow.job.WorkflowJob
import org.jenkinsci.plugins.workflow.support.steps.input.InputAction

// Drive real Pipeline input steps on this disposable loopback-only controller.
Thread.start("release-observer") {
    def evidence = new File('/results')
    try {
        def j = Jenkins.get()
        def waitFor = { Closure test ->
            long deadline = System.currentTimeMillis() + 300000
            while (!test()) {
                if (System.currentTimeMillis() > deadline) throw new IllegalStateException('Observer timed out')
                sleep(500)
            }
        }
        waitFor { j.initLevel == InitMilestone.COMPLETED }
        j.setLabelString('aks-release')
        j.save()
        SystemCredentialsProvider.getInstance().getStore().addCredentials(Domain.global(),
            new FileCredentialsImpl(CredentialsScope.GLOBAL, 'aks-sbom-signing-key', 'fixture only',
                'sign.pem', SecretBytes.fromBytes(new File('/fixture/sign.pem').bytes)))
        ['approve', 'reject', 'drift', 'probe'].each { id ->
            def job = j.createProject(WorkflowJob, id)
            job.setDefinition(new CpsScmFlowDefinition(new GitSCM("file:///fixture/" + id), 'Jenkinsfile'))
            def task = job.scheduleBuild2(0)
            waitFor { job.lastBuild != null }
            def build = job.lastBuild
            waitFor { task.isDone() || build.getAction(InputAction)?.executions }
            def pending = build.getAction(InputAction)?.executions
            if (pending) {
                assert pending.size() == 1
                def step = pending[0]
                new File(evidence, id + '.pending').text = step.input.message
                def decision = new File(evidence, id + '.decision')
                waitFor { decision.exists() }
                if (decision.text.trim() == 'approve') step.doProceedEmpty() else step.doAbort()
            }
            waitFor { task.isDone() }
            new File(evidence, id + '.log').text = build.getLog(2000).join('\n')
            def report = new File(build.artifactsDir, 'evidence')
            if (report.isDirectory()) {
                report.listFiles().each { f -> new File(evidence, id + '-' + f.name).bytes = f.bytes }
            }
            new File(evidence, id + '.result').text = build.result.toString()
        }
        new File(evidence, 'complete').text = 'done'
    } catch (Throwable failure) {
        new File(evidence, 'error').text = failure.toString() + '\n' + failure.stackTrace.join('\n')
    }
}
