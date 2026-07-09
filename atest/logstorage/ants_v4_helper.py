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

  from atest.logstorage import converters
  from atest.proto.antsv4 import ants_common_pb2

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

