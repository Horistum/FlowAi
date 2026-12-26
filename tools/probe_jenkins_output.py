# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Run an unchanged exported regression pipeline in a disposable Jenkins controller with real Helm and Git."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from authoring_host.contracts import HostError, canonical, digest, loads, require
from probe_outcome import expect_outcome

ROOT = Path(__file__).resolve().parents[1]
WORLDS = [dict(id='first-revision', fault=None), dict(id='second-revision', fault=None),
          dict(id='missing-branch', fault='checkout'), dict(id='invalid-chart', fault='render'),
          dict(id='regression-failed', fault='test')]


def command(*args, cwd=None, timeout=60):
    return subprocess.run(list(map(str, args)), cwd=cwd, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=timeout).stdout


def prepare(root, artifact):
    (root / 'Jenkinsfile').write_bytes(artifact)
    (root / 'worlds.json').write_bytes(canonical(WORLDS))
    for world in WORLDS:
        repo = root / world['id']; repo.mkdir()
        command('git', 'init', '--quiet', '--initial-branch=main', cwd=repo)
        (repo / 'charts/gateway/templates').mkdir(parents=True)
        (repo / 'env').mkdir()
        (repo / 'charts/gateway/Chart.yaml').write_text('apiVersion: v2\nname: gateway\nversion: 1.0.0\n')
        template = repo / 'charts/gateway/templates/config.yaml'
        template.write_text('apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: gateway-{{ .Values.revision }}\ndata:\n  environment: {{ .Values.environment }}\n')
        (repo / 'env/pilot.yaml').write_text('environment: wrong-default-branch\nrevision: wrong\n')
        command('git', 'add', '.', cwd=repo)
        commit = ['git', '-c', 'user.name=CI fixture', '-c', 'user.email=ci@example.invalid', 'commit', '--quiet', '-m', 'Fixture revision']
        command(*commit, cwd=repo)
        if world['fault'] != 'checkout':
            command('git', 'checkout', '-qb', 'release/harbor', cwd=repo)
            (repo / 'env/pilot.yaml').write_text('environment: pilot\nrevision: ' + world['id'] + '\n')
            if world['fault'] == 'render':
                template.write_text('{{ fail "Injected render failure" }}\n')
            command('git', 'add', '.', cwd=repo); command(*commit, cwd=repo)
        command('git', 'config', 'core.sharedRepository', 'all', cwd=repo)


def assess(artifact, observed):
    import yaml
    require(isinstance(observed, dict), 'Invalid Jenkins observation')
    require('error' not in observed, 'Jenkins runtime failed: ' + str(observed.get('error')))
    require(observed.get('artifactSha256') == digest(artifact), 'Jenkins did not execute the exported bytes')
    rows = observed.get('worlds')
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows) and [r.get('id') for r in rows] == [w['id'] for w in WORLDS], 'Incomplete Jenkins worlds')
    # Validate all worlds and the independent renderer before assigning any
    # semantic failure. A later corrupt row must invalidate the entire probe.
    for world, row in zip(WORLDS, rows):
        results = ('SUCCESS', 'FAILURE', 'UNSTABLE')
        require(all(isinstance(row.get(key), list) for key in ('inputs', 'testResults', 'notifications')) and
                row.get('result') in results and all(isinstance(value, str) for value in row['inputs']) and
                all(value in results for value in row['testResults']) and
                all(isinstance(item, dict) and isinstance(item.get('job'), str) and item.get('result') in results
                    for item in row['notifications']), f"{world['id']}: invalid runtime observation")
        if world['fault'] in ('checkout', 'render'):
            require('expectedManifest' in row and row['expectedManifest'] is None, 'Unexpected reference manifest')
            continue
        require(isinstance(row.get('expectedManifest'), str), 'Missing reference manifest')
        try:
            docs = list(yaml.safe_load_all(row['expectedManifest']))
        except yaml.YAMLError as error:
            raise HostError('Invalid reference YAML') from error
        doc = docs[0] if len(docs) == 1 and isinstance(docs[0], dict) else {}
        require(doc.get('kind') == 'ConfigMap' and isinstance(doc.get('metadata'), dict) and
                doc['metadata'].get('name') == 'gateway-' + world['id'] and isinstance(doc.get('data'), dict) and
                doc['data'].get('environment') == 'pilot', f"{world['id']}: wrong chart or source revision")

    for world, row in zip(WORLDS, rows):
        fault = world['fault']
        expect_outcome(row['result'] == ('FAILURE' if fault else 'SUCCESS'), f"{world['id']}: incorrect final result")
        expected_calls = 0 if fault in ('checkout', 'render') else 1
        expect_outcome(len(row['inputs']) == expected_calls and len(row['testResults']) == expected_calls,
                       f"{world['id']}: incorrect regression invocation count")
        if expected_calls:
            expect_outcome(row['inputs'] == [row['expectedManifest']],
                           f"{world['id']}: regression did not receive exact rendered bytes")
            expect_outcome(row['testResults'] == [('FAILURE' if fault == 'test' else 'SUCCESS')],
                           'Incorrect regression result')
        expect_outcome(row['notifications'] == ([dict(job='helm-maintainers', result='SUCCESS')] if fault else []),
                       f"{world['id']}: incorrect failure notification")
    return observed


def probe(artifact, evidence):
    require(shutil.which('docker'), 'Native Jenkins verification requires Docker')
    evidence = Path(evidence).resolve(); evidence.mkdir(parents=True, exist_ok=True)
    require(not any(evidence.iterdir()), 'Choose an empty evidence directory for a fresh Jenkins execution')
    # Images and plugins are installed before the runtime is isolated from all networks.
    command('docker', 'build', '-t', 'flow-jenkins-runtime:local',
            ROOT / 'flow-adapter-jenkins/src/runtimeTest', timeout=900)
    command('docker', 'build', '-t', 'flow-jenkins-regression:local',
            ROOT / 'conformance/jenkins-regression', timeout=900)
    name = 'flow-regression-' + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='flow-regression-') as directory:
        root = Path(directory); prepare(root, artifact)
        root.chmod(0o755); evidence.chmod(0o777)
        # Test repositories contain no secrets; the Jenkins image runs as its unprivileged user.
        for path in root.rglob('*'):
            path.chmod(0o755 if path.is_dir() else 0o644)
        try:
            command('docker', 'run', '-d', '--name', name, '--network=none', '--memory=2g', '--cpus=2',
                    '--cap-drop=ALL', '--security-opt=no-new-privileges',
                    '-e', 'GIT_CONFIG_NOSYSTEM=1', '-e', 'GIT_ALLOW_PROTOCOL=file',
                    '-v', f'{root}:/fixture:ro', '-v', f'{evidence}:/evidence:rw',
                    '-v', f'{ROOT}/conformance/jenkins-regression/run.groovy:/usr/share/jenkins/ref/init.groovy.d/regression.groovy:ro',
                    'flow-jenkins-regression:local')
            deadline = time.monotonic() + 1200
            while not (evidence / 'runtime.json').exists():
                require(time.monotonic() < deadline, 'Jenkins runtime timed out')
                require(command('docker', 'inspect', '-f', '{{.State.Running}}', name).strip() == b'true', 'Jenkins controller stopped')
                time.sleep(2)
            observed = loads((evidence / 'runtime.json').read_bytes())
            return assess(artifact, observed)
        finally:
            active_error = sys.exception()
            cleanup_errors = []
            try:
                (evidence / 'controller.log').write_bytes(command('docker', 'logs', name))
            except (OSError, subprocess.SubprocessError) as error:
                cleanup_errors.append(error)
            try:
                command('docker', 'rm', '-f', name)
            except (OSError, subprocess.SubprocessError) as error:
                cleanup_errors.append(error)
            if active_error is not None:
                for error in cleanup_errors:
                    active_error.add_note('Jenkins probe cleanup: ' + str(error))
            elif cleanup_errors:
                raise cleanup_errors[-1]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workflow', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.workflow.read_bytes(), args.out), indent=2))
    except (HostError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(4, str(error) + '\n')
