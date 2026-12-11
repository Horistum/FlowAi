"""Independently reject incomplete or contradictory Jenkins observations."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from authoring_host.contracts import HostError, digest
from probe_jenkins_output import WORLDS, assess, probe


class JenkinsRegressionProbeTests(unittest.TestCase):
    def observation(self):
        rows = []
        for world in WORLDS:
            fault = world['fault']; tested = fault not in ('checkout', 'render')
            text = f"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: gateway-{world['id']}\ndata:\n  environment: pilot\n"
            rows.append(dict(id=world['id'], result='FAILURE' if fault else 'SUCCESS',
                             inputs=[text] if tested else [], expectedManifest=text if tested else None,
                             testResults=['FAILURE' if fault == 'test' else 'SUCCESS'] if tested else [],
                             notifications=[dict(job='helm-maintainers', result='SUCCESS')] if fault else []))
        return dict(artifactSha256=digest(b'pipeline'), worlds=rows)

    def test_distinct_revisions_and_all_failure_paths_are_required(self):
        self.assertEqual(5, len(assess(b'pipeline', self.observation())['worlds']))
        for field, value, index in [('result', 'SUCCESS', 4), ('notifications', [], 2),
                                    ('notifications', [dict(job='helm-maintainers', result='SUCCESS')], 0),
                                    ('inputs', ['a cached manifest'], 1), ('testResults', ['SUCCESS'], 2),
                                    ('notifications', [dict(job='wrong-channel', result='SUCCESS')], 3)]:
            with self.subTest(field=field, index=index), self.assertRaises(HostError):
                changed = self.observation(); changed['worlds'][index][field] = value; assess(b'pipeline', changed)

    def test_omitted_world_and_changed_pipeline_cannot_count_as_native_verification(self):
        observed = self.observation(); observed['worlds'].pop()
        with self.assertRaises(HostError): assess(b'pipeline', observed)
        with self.assertRaises(HostError): assess(b'modified pipeline', self.observation())

    def test_matching_but_wrong_oracle_and_test_data_are_still_rejected(self):
        observed = self.observation(); row = observed['worlds'][1]
        row['inputs'] = observed['worlds'][0]['inputs']
        row['expectedManifest'] = row['inputs'][0]
        with self.assertRaises(HostError): assess(b'pipeline', observed)

    def test_incomplete_or_malformed_observations_fail_closed(self):
        for malformed in [None, [], {}, {'worlds': [None]}]:
            with self.subTest(observation=malformed), self.assertRaises(HostError):
                assess(b'pipeline', malformed)
        for text in ['[', 'null', '[]', 'kind: ConfigMap\nmetadata: null']:
            observed = self.observation(); row = observed['worlds'][0]
            row['inputs'] = [text]; row['expectedManifest'] = text
            with self.subTest(manifest=text), self.assertRaises(HostError):
                assess(b'pipeline', observed)
        observed = self.observation(); del observed['worlds'][0]['inputs']
        with self.assertRaises(HostError): assess(b'pipeline', observed)

    def test_a_previous_runtime_record_cannot_short_circuit_a_new_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'runtime.json').write_text('{}')
            with patch('probe_jenkins_output.shutil.which', return_value='/usr/bin/docker'), \
                    patch('probe_jenkins_output.command') as command, \
                    self.assertRaisesRegex(HostError, 'empty evidence directory'):
                probe(b'pipeline', directory)
            command.assert_not_called()
