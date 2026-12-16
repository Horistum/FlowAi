// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import com.cloudbees.plugins.credentials.CredentialsScope
import com.cloudbees.plugins.credentials.SecretBytes
import com.cloudbees.plugins.credentials.SystemCredentialsProvider
import com.cloudbees.plugins.credentials.domains.Domain
import hudson.init.InitMilestone
import hudson.plugins.git.GitSCM
import hudson.model.Failure
import hudson.security.ACL
import hudson.security.HudsonPrivateSecurityRealm
import hudson.security.LegacyAuthorizationStrategy
import jenkins.model.JenkinsLocationConfiguration
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken
import org.springframework.security.core.authority.SimpleGrantedAuthority
import jenkins.model.Jenkins
import org.jenkinsci.plugins.plaincredentials.impl.FileCredentialsImpl
import org.jenkinsci.plugins.workflow.cps.CpsScmFlowDefinition
import org.jenkinsci.plugins.workflow.job.WorkflowJob
import org.jenkinsci.plugins.workflow.support.steps.input.InputAction

// Drive real Pipeline input steps on this disposable loopback-only controller.
Thread.start("release-observer") {
    def evidence = new File('/results')
    // Jenkins starts this observer on a fresh thread. Provision fixture jobs as the controller;
    // individual input submissions below use named, explicitly non-administrative identities.
    def setupContext = ACL.as2(ACL.SYSTEM2)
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
        j.setSecurityRealm(new HudsonPrivateSecurityRealm(false))
        j.setAuthorizationStrategy(new LegacyAuthorizationStrategy())
        JenkinsLocationConfiguration.get().setUrl('http://127.0.0.1:8080/')
        j.setLabelString('aks-release-canary aks-release-promote')
        j.save()
        SystemCredentialsProvider.getInstance().getStore().addCredentials(Domain.global(),
            new FileCredentialsImpl(CredentialsScope.GLOBAL, 'aks-sbom-signing-key', 'fixture only',
                'sign.pem', SecretBytes.fromBytes(new File('/fixture/sign.pem').bytes)))
        def asMember = { name, group, action ->
            def auth = new UsernamePasswordAuthenticationToken(name, '', [new SimpleGrantedAuthority(group)])
            def context = ACL.as2(auth)
            try {
                assert !j.hasPermission(Jenkins.ADMINISTER)
                action()
            } finally {
                context.close()
            }
        }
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
                assert step.input.submitter == 'release-reviewers'
                assert step.input.submitterParameter == 'REVIEWER'
                asMember('reader', 'observers') {
                    try {
                        step.doProceedEmpty()
                        throw new IllegalStateException('Unauthorized review was accepted')
                    } catch (Failure expected) {
                        assert expected.message.contains('release-reviewers')
                        assert !step.isSettled()
                    }
                }
                new File(evidence, id + '.pending').text = step.input.message
                def decision = new File(evidence, id + '.decision')
                waitFor { decision.exists() }
                asMember('engineer', 'release-reviewers') {
                    if (decision.text.trim() == 'approve') step.doProceedEmpty() else step.doAbort()
                }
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
    } finally {
        setupContext.close()
    }
}
