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

"""Unit tests for atest.logstorage.records."""

import unittest
from atest.logstorage import records


class RecordsTest(unittest.TestCase):

  def test_invocation_record_from_v3_dict(self):
    v3_dict = {
        'invocationId': 'inv-123',
        'revision': 'rev-2',
        'status': 'PASS',
        'schedulerState': 'COMPLETED',
        'primaryBuild': {
            'buildId': 'build-1',
            'buildTarget': 'target-1',
            'branch': 'branch-1',
        },
    }

    record = records.InvocationRecord.from_v3_dict(v3_dict)

    self.assertEqual(record.invocation_id, 'inv-123')
    self.assertEqual(record.revision, 'rev-2')
    self.assertEqual(record.status, 'PASS')
    self.assertEqual(record.scheduler_state, 'COMPLETED')
    self.assertEqual(record.build_id, 'build-1')
    self.assertEqual(record.build_target, 'target-1')
    self.assertEqual(record.branch, 'branch-1')
    self.assertEqual(record.to_dict()['invocationId'], 'inv-123')

  def test_invocation_record_from_v4_dict(self):
    v4_dict = {
        'invocation_id': 'inv-456',
        'revision': 'rev-3',
        'state': 'FAIL',
        'scheduler_state': 'ERROR',
        'primary_build': {
            'build_id': 'build-2',
            'build_target': 'target-2',
            'branch': 'branch-2',
        },
    }

    record = records.InvocationRecord.from_v4_dict(v4_dict)

    self.assertEqual(record.invocation_id, 'inv-456')
    self.assertEqual(record.revision, 'rev-3')
    self.assertEqual(record.status, 'FAIL')
    self.assertEqual(record.scheduler_state, 'ERROR')
    self.assertEqual(record.build_id, 'build-2')
    self.assertEqual(record.build_target, 'target-2')
    self.assertEqual(record.branch, 'branch-2')

  def test_work_unit_record_from_v3_dict(self):
    v3_dict = {
        'id': 'wu-1',
        'invocationId': 'inv-123',
        'parentId': 'wu-root',
        'description': 'test run 1',
        'type': 'TF_TEST_RUN',
    }

    record = records.WorkUnitRecord.from_v3_dict(v3_dict)

    self.assertEqual(record.work_unit_id, 'wu-1')
    self.assertEqual(record.invocation_id, 'inv-123')
    self.assertEqual(record.parent_id, 'wu-root')
    self.assertEqual(record.name, 'test run 1')
    self.assertEqual(record.type, 'TF_TEST_RUN')

  def test_work_unit_record_from_v4_dict(self):
    v4_dict = {
        'work_unit_id': 'wu-2',
        'invocation_id': 'inv-456',
        'parent_id': 'wu-root',
        'name': 'test run 2',
        'type': 'TF_MODULE',
    }

    record = records.WorkUnitRecord.from_v4_dict(v4_dict)

    self.assertEqual(record.work_unit_id, 'wu-2')
    self.assertEqual(record.invocation_id, 'inv-456')
    self.assertEqual(record.parent_id, 'wu-root')
    self.assertEqual(record.name, 'test run 2')
    self.assertEqual(record.type, 'TF_MODULE')

  def test_record_dict_access(self):
    inv = records.InvocationRecord(invocation_id='inv-1')
    self.assertEqual(inv['invocationId'], 'inv-1')
    self.assertEqual(inv.get('invocationId'), 'inv-1')
    inv['revision'] = 'rev-10'
    self.assertEqual(inv.revision, 'rev-10')

    wu = records.WorkUnitRecord(work_unit_id='wu-1', invocation_id='inv-1')
    self.assertEqual(wu['id'], 'wu-1')
    self.assertEqual(wu['workUnitId'], 'wu-1')
    wu['id'] = 'wu-99'
    self.assertEqual(wu.work_unit_id, 'wu-99')

  def test_attribute_mutation_updates_to_dict_and_getitem(self):
    inv = records.InvocationRecord.from_dict({
        'invocationId': 'inv-1',
        'revision': 'rev-1',
        'status': 'PASS',
    })
    inv.revision = 'rev-2'
    inv.status = 'COMPLETE'
    self.assertEqual(inv['revision'], 'rev-2')
    self.assertEqual(inv['status'], 'COMPLETE')
    self.assertEqual(inv.to_dict()['revision'], 'rev-2')
    self.assertEqual(inv.to_dict()['status'], 'COMPLETE')

    wu = records.WorkUnitRecord.from_dict({
        'id': 'wu-1',
        'parentId': 'wu-root',
    })
    wu.parent_id = 'wu-new-root'
    self.assertEqual(wu['parentId'], 'wu-new-root')
    self.assertEqual(wu.to_dict()['parentId'], 'wu-new-root')


if __name__ == '__main__':
  unittest.main()
