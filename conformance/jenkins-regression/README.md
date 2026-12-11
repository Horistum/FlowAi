# Native Jenkins regression example

This CI example installs `gateway-smoke` and `helm-maintainers` as Jenkins jobs. The public scenario context declares these integrations before authoring. The original goal and independent acceptance properties remain unchanged.

The generic `jenkins.test` action invokes the configured suite job with an `input` text parameter. The generic `jenkins.notify` action invokes the configured channel job with `subject` and `body` text parameters. Both wait for completion and fail when the downstream result is not `SUCCESS`. An actual pipeline interruption propagates unchanged. These actions require installed jobs on the current controller; they do not assume a messaging provider.

`helm.template` requires a POSIX agent with Helm and Git installed. It runs an adapter-owned Helm command with quoted environment values. Its standard output is passed to the test job without trimming or replacing bytes. The bounded continuity contract permits this text output to feed the test input after successful rendering in the same lexical block. Other result fields and cross-block result propagation remain unsupported.

Run the exported artifact with:

```sh
python tools/probe_jenkins_output.py /path/to/export/Jenkinsfile --out /tmp/jenkins-evidence
```

Choose a new or empty evidence directory for each invocation; a previous runtime record is never reused.

The probe builds the pinned Jenkins runtime and Helm image, then runs a controller without network access, host ports, or credentials. A local Git fixture replaces only the repository transport through Git configuration; the exported Jenkinsfile is unchanged. Each world has its own pipeline job and workspace.

The five worlds cover two different source revisions, a missing source branch, a Helm render error, and a failing regression job. The probe compares downstream input bytes with an independent Helm render, validates the resulting ConfigMap and selected revision, counts test invocations and notification jobs, and checks the final build result. Success requires no notification; each operation failure requires one notification and a failed pipeline. A changed artifact, missing world, cached manifest, unexpected test call, or suppressed failure fails verification.

`tools/evaluate_goal_scenarios.py` runs this probe after source fidelity checks, compiled-plan simulation and executable export. It records `native-verified` only after the actual Jenkins observations pass. Public runtime context is sent to the author; private acceptance requirements are not.
