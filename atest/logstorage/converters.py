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

from atest.proto.antsv4 import ants_common_pb2
from atest.proto.antsv4 import invocation_pb2
from atest.proto.antsv4 import test_result_pb2
from atest.proto.antsv4 import work_unit_pb2


def to_v4_invocation(v3_dict):
  """Convert V3 invocation dictionary to V4 Invocation proto message."""
  proto = invocation_pb2.Invocation()
  proto.invocation_id = v3_dict.get('invocationId', '')
  proto.runner = v3_dict.get('runner', '')
  proto.scheduler = v3_dict.get('scheduler', '')

  for user in v3_dict.get('users', []):
    proto.users.append(user)

  state_str = v3_dict.get('schedulerState', '').upper()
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

  if 'primaryBuild' in v3_dict:
    pb = v3_dict['primaryBuild']
    proto.primary_build.build_id = pb.get('buildId', '')
    proto.primary_build.build_target = pb.get('buildTarget', '')
    proto.primary_build.branch = pb.get('branch', '')
    proto.primary_build.build_provider = pb.get('buildProvider', '')

  for prop in v3_dict.get('properties', []):
    p = proto.properties.add()
    p.name = prop.get('name', '')
    p.value = prop.get('value', '')

  return proto


def to_v4_work_unit(v3_dict):
  """Convert V3 work unit dictionary to V4 WorkUnit proto message."""
  proto = work_unit_pb2.WorkUnit()
  proto.id = v3_dict.get('id', '')
  proto.invocation_id = v3_dict.get('invocationId', '')
  proto.parent_id = v3_dict.get('parentId', '')
  proto.name = v3_dict.get('description', '') or v3_dict.get('name', '')
  proto.type = v3_dict.get('type', '')

  state_str = v3_dict.get('schedulerState', '').upper()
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

  return proto


def to_v4_test_result(v3_dict):
  """Convert V3 test result dictionary to V4 TestResult proto message."""
  proto = test_result_pb2.TestResult()
  proto.invocation_id = v3_dict.get('invocationId', '')
  proto.work_unit_id = v3_dict.get('workUnitId', '')

  status_str = v3_dict.get('testStatus', '').upper()
  if status_str == 'PASS':
    proto.test_status = ants_common_pb2.PASS
  elif status_str == 'FAIL':
    proto.test_status = ants_common_pb2.FAIL
  elif status_str == 'IGNORED':
    proto.test_status = ants_common_pb2.IGNORED
  elif status_str == 'ASSUMPTION_FAILURE':
    proto.test_status = ants_common_pb2.ASSUMPTION_FAILURE
  elif status_str == 'TEST_ERROR':
    proto.test_status = ants_common_pb2.TEST_ERROR
  elif status_str == 'TEST_SKIPPED':
    proto.test_status = ants_common_pb2.TEST_SKIPPED

  if 'testIdentifier' in v3_dict:
    ti = v3_dict['testIdentifier']
    proto.test_identifier.module = ti.get('module', '')
    proto.test_identifier.test_class = ti.get('testClass', '')
    proto.test_identifier.method = ti.get('method', '')

    for param in ti.get('moduleParameters', []):
      p = proto.test_identifier.module_parameters.add()
      p.name = param.get('name', '')
      p.value = param.get('value', '')

  if 'debugInfo' in v3_dict:
    di = v3_dict['debugInfo']
    proto.debug_info.error_message = di.get('errorMessage', '')
    proto.debug_info.trace = di.get('trace', '')

  return proto
