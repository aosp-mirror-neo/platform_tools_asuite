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

"""Helper functions for AnTS V4 dual read comparisons and operations."""

# TODO: b/489256377 - Remove this module/helper once the AnTS V4
# migration is complete.

import logging
from atest import atest_enum
from atest.logstorage import converters
from atest.metrics import metrics
from atest.proto.antsv4 import ants_common_pb2
from atest.proto.antsv4 import invocation_pb2
from atest.proto.antsv4 import test_artifact_pb2
from atest.proto.antsv4 import test_result_pb2
from atest.proto.antsv4 import work_unit_pb2


def compare_invocation_responses(invocation_id, v3_res, v4_res):
  """Compares V3 and V4 get_invocation responses and logs any differences.

  Args:
      invocation_id: The ID of the invocation being compared.
      v3_res: Dictionary response from AnTS V3 API.
      v4_res: Dictionary response from AnTS V4 API.
  """
  if v4_res is None:
    logging.warning(
        '[AnTS Dual Read] Invocation %s: V4 returned None while V3 returned %s',
        invocation_id,
        v3_res is not None,
    )
    return
  if v3_res is None:
    logging.warning(
        '[AnTS Dual Read] Invocation %s: V3 returned None while V4 returned %s',
        invocation_id,
        v4_res is not None,
    )
    return

  v3_proto = converters.to_v4_invocation(v3_res)

  mismatches = []
  if v3_proto.invocation_id != v4_res.get('invocationId', ''):
    mismatches.append(
        f'invocationId: v3_conv={v3_proto.invocation_id!r} vs'
        f' v4={v4_res.get("invocationId")!r}'
    )
  if v3_proto.runner != v4_res.get('runner', ''):
    mismatches.append(
        f'runner: v3_conv={v3_proto.runner!r} vs v4={v4_res.get("runner")!r}'
    )

  v3_state_name = ants_common_pb2.SchedulerState.Name(v3_proto.scheduler_state)
  v4_state_str = str(v4_res.get('schedulerState', '')).upper()
  if (
      v3_state_name != 'SCHEDULER_STATE_UNSPECIFIED' and v4_state_str
  ) and v3_state_name != v4_state_str:
    mismatches.append(
        f'schedulerState: v3_conv={v3_state_name!r} vs v4={v4_state_str!r}'
    )

  v4_build = v4_res.get('primaryBuild') or {}
  for field_name, v4_key in (
      ('build_id', 'buildId'),
      ('build_target', 'buildTarget'),
      ('branch', 'branch'),
  ):
    v3_val = getattr(v3_proto.primary_build, field_name, '')
    v4_val = v4_build.get(v4_key, '')
    if v3_val != v4_val:
      mismatches.append(
          f'primaryBuild.{v4_key}: v3_conv={v3_val!r} vs v4={v4_val!r}'
      )

  v3_users = list(v3_proto.users)
  v4_users = v4_res.get('users') or []
  if v3_users != v4_users:
    mismatches.append(f'users: v3_conv={v3_users!r} vs v4={v4_users!r}')

  if mismatches:
    logging.warning(
        '[AnTS Dual Read Mismatch] Invocation %s differences: %s',
        invocation_id,
        '; '.join(mismatches),
    )
    metrics.LocalDetectEvent(
        detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_READ_MISMATCH,
        result=1,
    )
  else:
    logging.info(
        '[AnTS Dual Read OK] Invocation %s matched between V3 and V4',
        invocation_id,
    )


def compare_invocation_list_responses(invocation_id, v3_list, v4_list):
  """Compares V3 and V4 list_invocations responses and logs any differences."""
  v3_items = v3_list or []
  v4_items = v4_list or []
  if len(v3_items) != len(v4_items):
    logging.warning(
        '[AnTS Dual Read Mismatch] Invocation.List %s count difference: v3=%d'
        ' vs v4=%d',
        invocation_id,
        len(v3_items),
        len(v4_items),
    )
    metrics.LocalDetectEvent(
        detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_READ_MISMATCH,
        result=2,
    )
    return

  v4_by_key = {
      (item.get('invocationId', ''), item.get('revision', '')): item
      for item in v4_items
  }

  for i, v3_item in enumerate(v3_items):
    key = (v3_item.get('invocationId', ''), v3_item.get('revision', ''))
    v4_item = v4_by_key.get(key)
    if not v4_item and i < len(v4_items):
      v4_item = v4_items[i]
    compare_invocation_responses(
        f'{invocation_id}[{i}]', v3_item, v4_item or {}
    )


def log_shadow_invocation_insert(v3_dict):
  """Shadow logs AnTS V4 request for Invocation.Insert."""
  try:
    v4_proto = invocation_pb2.InvocationInsertRequest(
        body=converters.to_v4_invocation(v3_dict)
    )
    logging.info('[AnTS V4 Shadow] Invocation.Insert request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] Invocation.Insert failed: %s', e)


def log_shadow_invocation_update(v3_dict):
  """Shadow logs AnTS V4 request for Invocation.Update."""
  try:
    inv = converters.to_v4_invocation(v3_dict)
    v4_proto = invocation_pb2.InvocationUpdateRequest(
        body=inv,
        resource_id=inv.invocation_id,
    )
    logging.info('[AnTS V4 Shadow] Invocation.Update request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] Invocation.Update failed: %s', e)


def log_shadow_workunit_insert(v3_dict):
  """Shadow logs AnTS V4 request for WorkUnit.Insert."""
  try:
    v4_proto = work_unit_pb2.WorkUnitInsertRequest(
        body=converters.to_v4_work_unit(v3_dict)
    )
    logging.info('[AnTS V4 Shadow] WorkUnit.Insert request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] WorkUnit.Insert failed: %s', e)


def log_shadow_workunit_update(v3_dict):
  """Shadow logs AnTS V4 request for WorkUnit.Update."""
  try:
    v4_proto = work_unit_pb2.WorkUnitUpdateRequest(
        body=converters.to_v4_work_unit(v3_dict)
    )
    logging.info('[AnTS V4 Shadow] WorkUnit.Update request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] WorkUnit.Update failed: %s', e)


def log_shadow_testresult_insert(v3_dict):
  """Shadow logs AnTS V4 request for TestResult.Insert."""
  try:
    v4_proto = test_result_pb2.TestResultInsertRequest(
        body=converters.to_v4_test_result(v3_dict)
    )
    logging.info('[AnTS V4 Shadow] TestResult.Insert request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] TestResult.Insert failed: %s', e)


def log_shadow_testresult_batchinsert(v3_list):
  """Shadow logs AnTS V4 request for TestResult.BatchInsert."""
  try:
    entries = [
        test_result_pb2.BatchInsertEntry(
            test_result=converters.to_v4_test_result(item)
        )
        for item in v3_list or []
    ]
    body = test_result_pb2.TestResultBatchInsertRequestBody(
        test_results=entries
    )
    v4_proto = test_result_pb2.TestResultBatchInsertRequest(body=body)
    logging.info(
        '[AnTS V4 Shadow] TestResult.BatchInsert request (%d items): %s',
        len(entries),
        v4_proto,
    )
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning(
        '[AnTS V4 Shadow Error] TestResult.BatchInsert failed: %s', e
    )


def log_shadow_testresult_bulkinsert(v3_list, invocation_id=None):
  """Shadow logs AnTS V4 request for TestResult.BulkInsert."""
  try:
    results = [converters.to_v4_test_result(item) for item in v3_list or []]
    body = test_result_pb2.TestResultBulkInsertRequestBody(test_results=results)
    kwargs = {'body': body}
    if invocation_id:
      kwargs['invocation_id'] = str(invocation_id)
    v4_proto = test_result_pb2.TestResultBulkInsertRequest(**kwargs)
    logging.info(
        '[AnTS V4 Shadow] TestResult.BulkInsert request (%d items): %s',
        len(results),
        v4_proto,
    )
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning(
        '[AnTS V4 Shadow Error] TestResult.BulkInsert failed: %s', e
    )


def log_shadow_testartifact_update(resource_id=None, artifact_dict=None):
  """Shadow logs AnTS V4 request for TestArtifact.Update."""
  try:
    d = artifact_dict or {}
    v4_proto = test_artifact_pb2.TestArtifactUpdateRequest(
        resource_id=str(resource_id or ''),
        invocation_id=d.get('invocationId', ''),
        work_unit_id=d.get('workUnitId', ''),
        result_id=d.get('resultId', ''),
        google_file_pointer=d.get('googleFilePointer', ''),
    )
    logging.info('[AnTS V4 Shadow] TestArtifact.Update request: %s', v4_proto)
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('[AnTS V4 Shadow Error] TestArtifact.Update failed: %s', e)
