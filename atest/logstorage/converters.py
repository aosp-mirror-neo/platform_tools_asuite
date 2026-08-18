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

"""Converters for translating AnTS V3 API payloads to AnTS V4 Protos."""

from typing import Any
from atest.proto.antsv4 import ants_common_pb2
from atest.proto.antsv4 import invocation_pb2
from atest.proto.antsv4 import test_artifact_pb2
from atest.proto.antsv4 import test_result_pb2
from atest.proto.antsv4 import work_unit_pb2
from google.protobuf import json_format


def to_v4_invocation(v3_dict):
  """Convert V3 invocation dictionary to V4 Invocation proto message."""
  proto = invocation_pb2.Invocation()
  proto.invocation_id = str(v3_dict.get('invocationId') or '')
  proto.runner = str(v3_dict.get('runner') or '')
  proto.scheduler = str(v3_dict.get('scheduler') or '')
  if 'revision' in v3_dict and v3_dict['revision']:
    proto.revision = str(v3_dict['revision'])

  for user in v3_dict.get('users', []):
    proto.users.append(str(user))

  state_str = str(
      v3_dict.get('schedulerState') or v3_dict.get('state') or ''
  ).upper()
  if state_str == 'RUNNING':
    proto.scheduler_state = ants_common_pb2.RUNNING
  elif state_str == 'COMPLETED':
    proto.scheduler_state = ants_common_pb2.COMPLETED
  elif state_str == 'QUEUED':
    proto.scheduler_state = ants_common_pb2.QUEUED
  elif state_str == 'ERROR':
    proto.scheduler_state = ants_common_pb2.ERROR
  elif state_str == 'CANCELLED':
    proto.scheduler_state = ants_common_pb2.CANCELLED
  elif state_str == 'PENDING':
    proto.scheduler_state = ants_common_pb2.PENDING
  elif state_str == 'SKIPPED':
    proto.scheduler_state = ants_common_pb2.SKIPPED

  pb = v3_dict.get('primaryBuild') or v3_dict.get('primary_build') or {}
  if pb:
    proto.primary_build.build_id = str(
        pb.get('buildId') or pb.get('build_id') or ''
    )
    proto.primary_build.build_target = str(
        pb.get('buildTarget')
        or pb.get('build_target')
        or pb.get('target')
        or ''
    )
    proto.primary_build.branch = str(pb.get('branch') or '')
    proto.primary_build.build_provider = str(
        pb.get('buildProvider') or pb.get('build_provider') or ''
    )

  if not proto.primary_build.build_id:
    proto.primary_build.build_id = str(
        v3_dict.get('buildId') or v3_dict.get('build_id') or ''
    )
  if not proto.primary_build.build_target:
    proto.primary_build.build_target = str(
        v3_dict.get('buildTarget')
        or v3_dict.get('target')
        or v3_dict.get('build_target')
        or ''
    )
  if not proto.primary_build.branch:
    proto.primary_build.branch = str(v3_dict.get('branch') or '')

  for prop in v3_dict.get('properties', []):
    p = proto.properties.add()
    p.name = str(prop.get('name') or prop.get('key') or '')
    p.value = str(prop.get('value') or '')

  return proto


def to_v4_work_unit(v3_dict):
  """Convert V3 work unit dictionary to V4 WorkUnit proto message."""
  proto = work_unit_pb2.WorkUnit()
  proto.id = str(v3_dict.get('id') or '')
  proto.invocation_id = str(v3_dict.get('invocationId') or '')
  proto.parent_id = str(v3_dict.get('parentId') or '')
  proto.name = str(v3_dict.get('description') or v3_dict.get('name') or '')
  proto.type = str(v3_dict.get('type') or '')
  if 'revision' in v3_dict and v3_dict['revision']:
    proto.revision = str(v3_dict['revision'])

  state_str = str(
      v3_dict.get('schedulerState') or v3_dict.get('state') or ''
  ).upper()
  if state_str == 'RUNNING':
    proto.state = ants_common_pb2.RUNNING
  elif state_str == 'COMPLETED':
    proto.state = ants_common_pb2.COMPLETED
  elif state_str == 'QUEUED':
    proto.state = ants_common_pb2.QUEUED
  elif state_str == 'ERROR':
    proto.state = ants_common_pb2.ERROR
  elif state_str == 'CANCELLED':
    proto.state = ants_common_pb2.CANCELLED
  elif state_str == 'PENDING':
    proto.state = ants_common_pb2.PENDING
  elif state_str == 'SKIPPED':
    proto.state = ants_common_pb2.SKIPPED

  if 'debugInfo' in v3_dict and v3_dict['debugInfo']:
    di = v3_dict['debugInfo']
    proto.debug_info.error_message = str(di.get('errorMessage') or '')
    proto.debug_info.trace = str(di.get('trace') or '')
  elif 'debug_info' in v3_dict and v3_dict['debug_info']:
    di = v3_dict['debug_info']
    proto.debug_info.error_message = str(
        di.get('error_message') or di.get('errorMessage') or ''
    )
    proto.debug_info.trace = str(di.get('trace') or '')

  for prop in v3_dict.get('properties', []):
    p = proto.properties.add()
    p.name = str(prop.get('name') or prop.get('key') or '')
    p.value = str(prop.get('value') or '')

  return proto


def to_v4_test_result(v3_dict):
  """Convert V3 test result dictionary to V4 TestResult proto message."""
  if isinstance(v3_dict, dict):
    if 'testResult' in v3_dict and isinstance(v3_dict['testResult'], dict):
      v3_dict = v3_dict['testResult']
    elif 'test_result' in v3_dict and isinstance(v3_dict['test_result'], dict):
      v3_dict = v3_dict['test_result']
  proto = test_result_pb2.TestResult()
  proto.invocation_id = str(v3_dict.get('invocationId') or '')
  proto.work_unit_id = str(v3_dict.get('workUnitId') or '')

  status_str = str(
      v3_dict.get('testStatus')
      or v3_dict.get('test_status')
      or v3_dict.get('status')
      or ''
  ).upper()
  status_map = {
      'PASS': ants_common_pb2.PASS,
      'PASSED': ants_common_pb2.PASS,
      'COMPLETEPASS': ants_common_pb2.PASS,
      'FAIL': ants_common_pb2.FAIL,
      'FAILED': ants_common_pb2.FAIL,
      'IGNORED': ants_common_pb2.IGNORED,
      'ASSUMPTIONFAILURE': ants_common_pb2.ASSUMPTION_FAILURE,
      'ASSUMPTION_FAILURE': ants_common_pb2.ASSUMPTION_FAILURE,
      'TESTERROR': ants_common_pb2.TEST_ERROR,
      'TEST_ERROR': ants_common_pb2.TEST_ERROR,
      'TESTSKIPPED': ants_common_pb2.TEST_SKIPPED,
      'TEST_SKIPPED': ants_common_pb2.TEST_SKIPPED,
  }
  if status_str in status_map:
    proto.test_status = status_map[status_str]

  if 'testIdentifier' in v3_dict and v3_dict['testIdentifier']:
    ti = v3_dict['testIdentifier']
    proto.test_identifier.module = str(ti.get('module') or '')
    proto.test_identifier.test_class = str(ti.get('testClass') or '')
    proto.test_identifier.method = str(ti.get('method') or '')

    for param in ti.get('moduleParameters', []):
      p = proto.test_identifier.module_parameters.add()
      p.name = str(param.get('name') or '')
      p.value = str(param.get('value') or '')

  if 'debugInfo' in v3_dict and v3_dict['debugInfo']:
    di = v3_dict['debugInfo']
    proto.debug_info.error_message = str(di.get('errorMessage') or '')
    proto.debug_info.trace = str(di.get('trace') or '')

  return proto


def to_v4_invocation_dict(v3_dict: dict[str, Any]) -> dict[str, Any]:
  """Convert V3 invocation dictionary to V4 Invocation dict for REST API."""
  proto = to_v4_invocation(v3_dict)
  if hasattr(proto, 'to_dict'):
    return proto.to_dict()
  return json_format.MessageToDict(proto, preserving_proto_field_name=False)


def to_v3_invocation_dict(v4_dict: dict[str, Any] | None) -> dict[str, Any]:
  """Normalize V4 invocation response dictionary into V3 format."""
  if not v4_dict:
    return {}
  v3_dict = dict(v4_dict)
  if 'invocation_id' in v4_dict and 'invocationId' not in v3_dict:
    v3_dict['invocationId'] = v4_dict['invocation_id']
  elif 'invocationId' in v4_dict and 'invocation_id' not in v3_dict:
    v3_dict['invocation_id'] = v4_dict['invocationId']
  return v3_dict


def to_v4_work_unit_dict(v3_dict: dict[str, Any]) -> dict[str, Any]:
  """Convert V3 work unit dictionary to V4 WorkUnit dict for REST API."""
  proto = to_v4_work_unit(v3_dict)
  if hasattr(proto, 'to_dict'):
    return proto.to_dict()
  return json_format.MessageToDict(proto, preserving_proto_field_name=False)


def to_v3_work_unit_dict(v4_dict: dict[str, Any] | None) -> dict[str, Any]:
  """Normalize V4 work unit response dictionary into V3 format."""
  if not v4_dict:
    return {}
  v3_dict = dict(v4_dict)
  if 'invocation_id' in v4_dict and 'invocationId' not in v3_dict:
    v3_dict['invocationId'] = v4_dict['invocation_id']
  elif 'invocationId' in v4_dict and 'invocation_id' not in v3_dict:
    v3_dict['invocation_id'] = v4_dict['invocationId']
  if 'parent_id' in v4_dict and 'parentId' not in v3_dict:
    v3_dict['parentId'] = v4_dict['parent_id']
  elif 'parentId' in v4_dict and 'parent_id' not in v3_dict:
    v3_dict['parent_id'] = v4_dict['parentId']
  return v3_dict


def to_v4_test_result_dict(v3_dict: dict[str, Any]) -> dict[str, Any]:
  """Convert V3 test result dictionary to V4 TestResult dict for REST API."""
  proto = to_v4_test_result(v3_dict)
  if hasattr(proto, 'to_dict'):
    return proto.to_dict()
  return json_format.MessageToDict(proto, preserving_proto_field_name=False)


def to_v3_test_result_dict(v4_dict: dict[str, Any] | None) -> dict[str, Any]:
  """Normalize V4 test result response dictionary into V3 format."""
  if not v4_dict:
    return {}
  v3_dict = dict(v4_dict)
  if 'invocation_id' in v4_dict and 'invocationId' not in v3_dict:
    v3_dict['invocationId'] = v4_dict['invocation_id']
  elif 'invocationId' in v4_dict and 'invocation_id' not in v3_dict:
    v3_dict['invocation_id'] = v4_dict['invocationId']
  if 'work_unit_id' in v4_dict and 'workUnitId' not in v3_dict:
    v3_dict['workUnitId'] = v4_dict['work_unit_id']
  elif 'workUnitId' in v4_dict and 'work_unit_id' not in v3_dict:
    v3_dict['work_unit_id'] = v4_dict['workUnitId']
  return v3_dict


def to_v4_batch_test_results_dict(
    v3_payload: dict[str, Any] | list[Any],
) -> dict[str, Any]:
  """Convert V3 batch test results payload to V4 batch insert dict."""
  if isinstance(v3_payload, list):
    v3_list = v3_payload
  elif isinstance(v3_payload, dict):
    body = (
        v3_payload.get('body')
        if isinstance(v3_payload.get('body'), dict)
        else v3_payload
    )
    v3_list = body.get('testResults') or body.get('test_results') or []
  else:
    v3_list = []

  v4_entries = []
  for i, item in enumerate(v3_list):
    if isinstance(item, dict) and (
        'testResult' in item or 'test_result' in item
    ):
      tr = item.get('testResult') or item.get('test_result')
      token = item.get('token')
      v4_entries.append({
          'token': str(token) if token is not None else str(i),
          'testResult': to_v4_test_result_dict(tr),
      })
    else:
      v4_entries.append({
          'token': str(i),
          'testResult': to_v4_test_result_dict(item),
      })
  res = {'testResults': v4_entries}
  if isinstance(v3_payload, dict):
    body = (
        v3_payload.get('body')
        if isinstance(v3_payload.get('body'), dict)
        else v3_payload
    )
    inv_id = (
        body.get('invocation_id')
        or body.get('invocationId')
        or v3_payload.get('invocation_id')
        or v3_payload.get('invocationId')
    )
    if inv_id:
      res['invocation_id'] = inv_id
      res['invocationId'] = inv_id
  return res


def to_v4_test_artifact(v3_dict):
  """Convert V3 test artifact metadata to V4 BuildArtifactMetadata proto."""
  proto = test_artifact_pb2.BuildArtifactMetadata()
  name = str(
      v3_dict.get('name')
      or v3_dict.get('resource_id')
      or v3_dict.get('resourceId')
      or ''
  )
  if name:
    proto.name = name

  size = v3_dict.get('size')
  if size is not None:
    try:
      proto.size = int(size)
    except (ValueError, TypeError):
      pass

  artifact_type = str(
      v3_dict.get('artifactType') or v3_dict.get('artifact_type') or ''
  )
  if artifact_type:
    proto.artifact_type = artifact_type

  content_type = str(
      v3_dict.get('contentType') or v3_dict.get('content_type') or ''
  )
  if content_type:
    proto.content_type = content_type

  inv_id = str(
      v3_dict.get('invocationId') or v3_dict.get('invocation_id') or ''
  )
  if inv_id:
    proto.invocation_id = inv_id

  wu_id = str(v3_dict.get('workUnitId') or v3_dict.get('work_unit_id') or '')
  if wu_id:
    proto.work_unit_id = wu_id

  res_id = str(
      v3_dict.get('testResultId')
      or v3_dict.get('test_result_id')
      or v3_dict.get('result_id')
      or ''
  )
  if res_id:
    proto.test_result_id = res_id

  return proto


def to_v4_test_artifact_dict(v3_dict: dict[str, Any]) -> dict[str, Any]:
  """Convert V3 test artifact metadata to V4 dict for REST API."""
  proto = to_v4_test_artifact(v3_dict)
  if hasattr(proto, 'to_dict'):
    return proto.to_dict()
  return json_format.MessageToDict(proto, preserving_proto_field_name=False)
