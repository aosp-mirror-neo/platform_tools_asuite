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

"""Unit tests for build_v4_client."""

import unittest
from unittest import mock
from atest.logstorage import build_v4_client


class BuildV4ClientTest(unittest.TestCase):

  def setUp(self):
    super().setUp()
    self.mock_creds = mock.Mock()
    self.mock_http = mock.Mock()
    self.mock_creds.authorize.return_value = self.mock_http
    self.client = build_v4_client.BuildV4Client(
        creds=self.mock_creds, user_project='test-project'
    )

  def test_list_branches_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"branches": [{"name": "git_main"}]}',
    )

    res = self.client.list_branches(page_size=10)

    self.assertEqual(res, {'branches': [{'name': 'git_main'}]})
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/branches?pageSize=10',
        method='GET',
        body=None,
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_list_all_branches_paginated(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.side_effect = [
        (
            mock_response,
            b'{"branches": [{"name": "b1"}], "nextPageToken": "token1"}',
        ),
        (mock_response, b'{"branches": [{"name": "b2"}]}'),
    ]

    res = self.client.list_all_branches(page_size=1)

    self.assertEqual(
        res,
        {
            'branches': [
                {'name': 'b1', 'branch': 'b1'},
                {'name': 'b2', 'branch': 'b2'},
            ]
        },
    )
    self.assertEqual(self.mock_http.request.call_count, 2)

  def test_get_branch_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"name": "git_main"}',
    )

    res = self.client.get_branch('git_main')

    self.assertEqual(res, {'name': 'git_main'})
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/branches/git_main',
        method='GET',
        body=None,
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_list_targets_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"targets": [{"name": "target1"}]}',
    )

    res = self.client.list_targets('git_main', page_size=10)

    self.assertEqual(res, {'targets': [{'name': 'target1'}]})
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/branches/git_main/targets?pageSize=10',
        method='GET',
        body=None,
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_list_all_targets_paginated_and_normalized(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.side_effect = [
        (
            mock_response,
            b'{"targets": [{"name": "t1"}], "nextPageToken": "tok"}',
        ),
        (mock_response, b'{"targets": [{"name": "t2"}]}'),
    ]

    res = self.client.list_all_targets('git_main', page_size=1)

    self.assertEqual(
        res,
        {
            'targets': [
                {'name': 't1', 'target': 't1'},
                {'name': 't2', 'target': 't2'},
            ]
        },
    )
    self.assertEqual(self.mock_http.request.call_count, 2)

  def test_get_target_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"name": "target1"}',
    )

    res = self.client.get_target('git_main', 'target1')

    self.assertEqual(res, {'name': 'target1'})
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/branches/git_main/targets/target1',
        method='GET',
        body=None,
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_insert_local_build_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"build": {"buildId": "L12345"}}',
    )

    res = self.client.insert_local_build(
        external_id='ext-1', target='target1', branch='git_main'
    )

    self.assertEqual(
        res,
        {
            'build': {'buildId': 'L12345'},
            'buildId': 'L12345',
            'target': {'name': 'target1', 'target': 'target1'},
            'branch': 'git_main',
        },
    )
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/builds?buildType=LOCAL',
        method='POST',
        body=(
            '{"externalId": "ext-1", "branch": "git_main", "target": {"name":'
            ' "target1", "target": "target1"}, "buildAttemptStatus":'
            ' "complete"}'
        ),
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_insert_build_attempts_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"buildAttempt": {"status": "complete", "successful": true}}',
    )

    build_record = {
        'buildId': 'L12345',
        'target': {'name': 'target1', 'target': 'target1'},
    }
    res = self.client.insert_build_attempts(build_record)

    self.assertEqual(
        res, {'buildAttempt': {'status': 'complete', 'successful': True}}
    )
    self.mock_http.request.assert_called_once_with(
        'https://androidbuild-pa.googleapis.com/v4/builds/L12345/target1/attempts',
        method='POST',
        body='{"buildAttempt": {"status": "complete", "successful": true}}',
        headers={
            'Content-Type': 'application/json',
            'X-Goog-User-Project': 'test-project',
        },
    )

  def test_error_status_raises_runtime_error(self):
    mock_response = mock.Mock(status=403)
    self.mock_http.request.return_value = (mock_response, b'Forbidden')

    with self.assertRaises(RuntimeError):
      self.client.get_branch('git_main')


if __name__ == '__main__':
  unittest.main()
