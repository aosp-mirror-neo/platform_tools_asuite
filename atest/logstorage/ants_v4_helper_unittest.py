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

"""Unit tests for ants_v4_helper."""

import unittest
from unittest import mock
from atest.logstorage import ants_v4_helper


class AntsV4HelperTest(unittest.TestCase):

  @mock.patch('logging.info')
  @mock.patch('logging.warning')
  def test_compare_invocation_responses_matched(
      self, mock_warn, mock_info
  ):
    v3_res = {
        'invocationId': 'inv-1',
        'schedulerState': 'RUNNING',
        'status': 'completePass',
        'runner': 'atest',
        'primaryBuild': {
            'buildId': '123',
            'buildTarget': 'target',
            'branch': 'main',
        },
        'users': ['user@google.com'],
    }
    v4_res = dict(v3_res)

    ants_v4_helper.compare_invocation_responses('inv-1', v3_res, v4_res)

    mock_info.assert_called_once()
    mock_warn.assert_not_called()

  @mock.patch('logging.info')
  @mock.patch('logging.warning')
  def test_compare_invocation_responses_mismatch(
      self, mock_warn, mock_info
  ):
    v3_res = {
        'invocationId': 'inv-1',
        'schedulerState': 'RUNNING',
        'status': 'completePass',
    }
    v4_res = {
        'invocationId': 'inv-1',
        'schedulerState': 'COMPLETED',
        'status': 'completePass',
    }

    ants_v4_helper.compare_invocation_responses('inv-1', v3_res, v4_res)

    mock_warn.assert_called_once()
    mock_info.assert_not_called()

  @mock.patch('logging.warning')
  def test_compare_invocation_list_responses_count_mismatch(self, mock_warn):
    ants_v4_helper.compare_invocation_list_responses('inv-1', [{'a': 1}], [])
    mock_warn.assert_called_once()


if __name__ == '__main__':
  unittest.main()
