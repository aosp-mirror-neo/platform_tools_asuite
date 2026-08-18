# Copyright 2026, The Android Open Source Project
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Unit tests for AnTS V3 to V4 converters."""

import unittest
from atest.logstorage import converters

# Note: These imports will succeed when running via Soong/Atest as they are
# generated.
# pylint: disable=g-import-not-at-top
try:
  from atest.proto.antsv4 import ants_common_pb2
except ImportError:
  # Fallback/mock structure if run in environment without built protos
  class MockProto:

    def __getattr__(self, name):
      return lambda *args, **kwargs: None

  invocation_pb2 = MockProto()
  work_unit_pb2 = MockProto()
  test_result_pb2 = MockProto()
  test_artifact_pb2 = MockProto()
  ants_common_pb2 = MockProto()


class ConvertersTest(unittest.TestCase):

  def test_convert_invocation(self):
    v3_invocation = {
        'invocationId': 'inv-123',
        'primaryBuild': {
            'buildId': 'build-123',
            'buildTarget': 'target-123',
            'branch': 'branch-123',
        },
        'schedulerState': 'running',
        'runner': 'atest',
        'scheduler': 'atest',
        'users': ['user@google.com'],
        'properties': [
            {'name': 'key1', 'value': 'value1'},
        ],
    }

    v4_proto = converters.to_v4_invocation(v3_invocation)

    self.assertEqual(v4_proto.invocation_id, 'inv-123')
    self.assertEqual(v4_proto.runner, 'atest')
    self.assertEqual(v4_proto.scheduler, 'atest')
    self.assertEqual(list(v4_proto.users), ['user@google.com'])
    self.assertEqual(v4_proto.scheduler_state, ants_common_pb2.RUNNING)
    self.assertEqual(v4_proto.primary_build.build_id, 'build-123')
    self.assertEqual(v4_proto.primary_build.build_target, 'target-123')
    self.assertEqual(v4_proto.primary_build.branch, 'branch-123')
    self.assertEqual(len(v4_proto.properties), 1)
    self.assertEqual(v4_proto.properties[0].name, 'key1')
    self.assertEqual(v4_proto.properties[0].value, 'value1')

  def test_convert_work_unit(self):
    v3_wu = {
        'id': 'wu-123',
        'invocationId': 'inv-123',
        'parentId': 'parent-123',
        'description': 'Module: my_module',
        'type': 'TF_MODULE',
        'schedulerState': 'completed',
    }

    v4_proto = converters.to_v4_work_unit(v3_wu)

    self.assertEqual(v4_proto.id, 'wu-123')
    self.assertEqual(v4_proto.invocation_id, 'inv-123')
    self.assertEqual(v4_proto.parent_id, 'parent-123')
    self.assertEqual(v4_proto.name, 'Module: my_module')
    self.assertEqual(v4_proto.type, 'TF_MODULE')
    self.assertEqual(v4_proto.state, ants_common_pb2.COMPLETED)

  def test_convert_work_unit_with_debug_info(self):
    v3_wu = {
        'id': 'wu-123',
        'invocationId': 'inv-123',
        'type': 'TF_TEST_RUN',
        'state': 'ERROR',
        'debugInfo': {
            'errorMessage': 'Test run incomplete',
            'trace': 'Test run incomplete. Expected 142 tests, received 65',
        },
    }

    v4_proto = converters.to_v4_work_unit(v3_wu)

    self.assertEqual(v4_proto.state, ants_common_pb2.ERROR)
    self.assertEqual(v4_proto.debug_info.error_message, 'Test run incomplete')
    self.assertEqual(
        v4_proto.debug_info.trace,
        'Test run incomplete. Expected 142 tests, received 65',
    )

  def test_convert_test_result(self):
    v3_tr = {
        'invocationId': 'inv-123',
        'workUnitId': 'wu-123',
        'testStatus': 'pass',
        'testIdentifier': {
            'module': 'my_module',
            'testClass': 'MyClass',
            'method': 'myMethod',
            'moduleParameters': [
                {'name': 'param1', 'value': 'val1'},
            ],
        },
        'debugInfo': {
            'trace': 'my stacktrace',
        },
    }

    v4_proto = converters.to_v4_test_result(v3_tr)

    self.assertEqual(v4_proto.invocation_id, 'inv-123')
    self.assertEqual(v4_proto.work_unit_id, 'wu-123')
    self.assertEqual(v4_proto.test_status, ants_common_pb2.PASS)
    self.assertEqual(v4_proto.test_identifier.module, 'my_module')
    self.assertEqual(v4_proto.test_identifier.test_class, 'MyClass')
    self.assertEqual(v4_proto.test_identifier.method, 'myMethod')
    self.assertEqual(len(v4_proto.test_identifier.module_parameters), 1)
    self.assertEqual(
        v4_proto.test_identifier.module_parameters[0].name, 'param1'
    )
    self.assertEqual(
        v4_proto.test_identifier.module_parameters[0].value, 'val1'
    )
    self.assertEqual(v4_proto.debug_info.trace, 'my stacktrace')

  def test_to_v4_test_result_camelcase_status(self):
    tr_pass = {'status': 'pass'}
    v4_pass = converters.to_v4_test_result(tr_pass)
    self.assertEqual(v4_pass.test_status, ants_common_pb2.PASS)

    tr_fail = {'status': 'fail'}
    v4_fail = converters.to_v4_test_result(tr_fail)
    self.assertEqual(v4_fail.test_status, ants_common_pb2.FAIL)

    tr_assumption = {'testStatus': 'assumptionFailure'}
    v4_assump = converters.to_v4_test_result(tr_assumption)
    self.assertEqual(v4_assump.test_status, ants_common_pb2.ASSUMPTION_FAILURE)

  def test_to_v4_test_result_none_status(self):
    tr_none = {'invocationId': None, 'testStatus': None}
    v4_none = converters.to_v4_test_result(tr_none)
    self.assertEqual(v4_none.invocation_id, '')

  def test_to_v4_invocation_dict(self):
    v3_inv = {'invocationId': 'inv-123', 'runner': 'atest'}
    v4_dict = converters.to_v4_invocation_dict(v3_inv)
    self.assertIn('invocationId', v4_dict)
    self.assertEqual(v4_dict['invocationId'], 'inv-123')
    self.assertEqual(v4_dict.get('runner'), 'atest')

  def test_to_v3_invocation_dict(self):
    v4_dict_snake = {'invocation_id': 'inv-456'}
    v3_normalized = converters.to_v3_invocation_dict(v4_dict_snake)
    self.assertEqual(v3_normalized.get('invocationId'), 'inv-456')
    self.assertEqual(v3_normalized.get('invocation_id'), 'inv-456')

    v4_dict_camel = {'invocationId': 'inv-789'}
    v3_normalized_camel = converters.to_v3_invocation_dict(v4_dict_camel)
    self.assertEqual(v3_normalized_camel.get('invocationId'), 'inv-789')

  def test_to_v4_work_unit_dict(self):
    v3_wu = {'id': 'wu-123', 'invocationId': 'inv-123', 'parentId': 'p-123'}
    v4_dict = converters.to_v4_work_unit_dict(v3_wu)
    self.assertIn('id', v4_dict)
    self.assertEqual(v4_dict['id'], 'wu-123')
    self.assertEqual(v4_dict.get('invocationId'), 'inv-123')

  def test_to_v3_work_unit_dict(self):
    v4_dict_snake = {'invocation_id': 'inv-123', 'parent_id': 'p-123'}
    v3_normalized = converters.to_v3_work_unit_dict(v4_dict_snake)
    self.assertEqual(v3_normalized.get('invocationId'), 'inv-123')
    self.assertEqual(v3_normalized.get('parentId'), 'p-123')

  def test_to_v4_work_unit_preserves_revision(self):
    v3_wu = {
        'id': 'wu-123',
        'invocationId': 'inv-123',
        'revision': 'rev-token-999',
        'state': 'COMPLETED',
    }
    v4_dict = converters.to_v4_work_unit_dict(v3_wu)
    self.assertEqual(v4_dict.get('revision'), 'rev-token-999')

  def test_to_v4_batch_test_results_dict_with_wrapped_entries(self):
    batch = [{
        'token': '0',
        'testResult': {
            'invocationId': 'inv-123',
            'workUnitId': 'wu-123',
            'testStatus': 'pass',
        },
    }]
    res = converters.to_v4_batch_test_results_dict({'testResults': batch})
    self.assertEqual(len(res['testResults']), 1)
    self.assertEqual(res['testResults'][0]['token'], '0')
    self.assertIn('testResult', res['testResults'][0])
    self.assertEqual(
        res['testResults'][0]['testResult'].get('invocationId'), 'inv-123'
    )

  def test_to_v4_batch_test_results_dict_with_unwrapped_entries(self):
    batch = [{
        'invocationId': 'inv-123',
        'workUnitId': 'wu-123',
        'testStatus': 'pass',
    }]
    res = converters.to_v4_batch_test_results_dict(batch)
    self.assertEqual(len(res['testResults']), 1)
    self.assertEqual(res['testResults'][0]['token'], '0')
    self.assertIn('testResult', res['testResults'][0])
    self.assertEqual(
        res['testResults'][0]['testResult'].get('invocationId'), 'inv-123'
    )

  def test_to_v4_test_result_with_wrapped_dict(self):
    wrapped_tr = {
        'token': '0',
        'testResult': {
            'invocationId': 'inv-123',
            'workUnitId': 'wu-123',
            'testStatus': 'pass',
        },
    }
    proto = converters.to_v4_test_result(wrapped_tr)
    self.assertEqual(proto.invocation_id, 'inv-123')

  def test_to_v4_test_artifact_populates_metadata_fields(self):
    v3_meta = {
        'name': 'test.log',
        'artifactType': 'HOST_LOG',
        'contentType': 'text/plain',
        'invocationId': 'inv-123',
        'workUnitId': 'wu-456',
        'size': 1024,
    }
    proto = converters.to_v4_test_artifact(v3_meta)
    self.assertEqual(proto.name, 'test.log')
    self.assertEqual(proto.artifact_type, 'HOST_LOG')
    self.assertEqual(proto.content_type, 'text/plain')
    self.assertEqual(proto.invocation_id, 'inv-123')
    self.assertEqual(proto.work_unit_id, 'wu-456')
    self.assertEqual(proto.size, 1024)

    v4_dict = converters.to_v4_test_artifact_dict(v3_meta)
    self.assertEqual(v4_dict.get('name'), 'test.log')
    self.assertEqual(v4_dict.get('artifactType'), 'HOST_LOG')


if __name__ == '__main__':
  unittest.main()
