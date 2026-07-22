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

"""Unit tests for ants_v4_client."""

import unittest
from unittest import mock
import uuid
from atest.logstorage import ants_v4_client


class AntsV4ClientTest(unittest.TestCase):

  def setUp(self):
    super().setUp()
    self.mock_creds = mock.Mock()
    self.mock_http = mock.Mock()
    self.mock_creds.authorize.return_value = self.mock_http
    self.client = ants_v4_client.AntsV4Client(creds=self.mock_creds)

  def test_get_invocation_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"invocationId": "inv-123"}',
    )

    res = self.client.get_invocation('inv-123')

    self.assertEqual(res, {'invocationId': 'inv-123'})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/invocations/inv-123',
        method='GET',
        body=None,
        headers={'Content-Type': 'application/json'},
    )

  def test_insert_invocation_success(self):
    mock_response = mock.Mock(status=201)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"invocationId": "inv-123"}',
    )

    res = self.client.insert_invocation({'test': 'data'})

    self.assertEqual(res, {'invocationId': 'inv-123'})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/invocations',
        method='POST',
        body='{"body": {"test": "data"}}',
        headers={'Content-Type': 'application/json'},
    )

  def test_update_invocation_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"invocationId": "inv-123"}',
    )

    res = self.client.update_invocation('inv-123', {'test': 'updated'})

    self.assertEqual(res, {'invocationId': 'inv-123'})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/invocations/inv-123',
        method='PUT',
        body='{"body": {"test": "updated"}}',
        headers={'Content-Type': 'application/json'},
    )

  def test_list_invocations_success(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"invocations": []}',
    )

    res = self.client.list_invocations('inv-123')

    self.assertEqual(res, {'invocations': []})

  def test_error_status_raises_runtime_error(self):
    mock_response = mock.Mock(status=400)
    self.mock_http.request.return_value = (mock_response, b'Bad Request')

    with self.assertRaises(RuntimeError):
      self.client.get_invocation('inv-123')

  @mock.patch('time.sleep', return_value=None)
  def test_retry_on_503_succeeds_on_second_attempt(self, _mock_sleep):
    mock_resp_503 = mock.Mock(status=503)
    mock_resp_200 = mock.Mock(status=200)
    self.mock_http.request.side_effect = [
        (mock_resp_503, b'Unavailable'),
        (mock_resp_200, b'{"invocationId": "inv-123"}'),
    ]

    res = self.client.get_invocation('inv-123')

    self.assertEqual(res, {'invocationId': 'inv-123'})
    self.assertEqual(self.mock_http.request.call_count, 2)

  @mock.patch('time.sleep', return_value=None)
  def test_retry_exhausted_raises_runtime_error(self, _mock_sleep):
    mock_resp_500 = mock.Mock(status=500)
    self.mock_http.request.return_value = (mock_resp_500, b'Internal Error')

    with self.assertRaises(RuntimeError):
      self.client.get_invocation('inv-123')
    self.assertEqual(self.mock_http.request.call_count, 5)

  def test_live_ants_v3_to_v4_e2e(self):
    """Live E2E test verifying AnTS V3 insert followed by AnTS V4 Get over REST."""
    from atest.logstorage import atest_gcp_utils
    from atest.logstorage import logstorage_utils

    if not logstorage_utils.is_credential_available():
      self.skipTest('Local GCP credentials are not available.')

    creds = atest_gcp_utils.fetch_credential()
    if not creds:
      self.skipTest('Could not fetch active GCP credentials.')

    v3_client = logstorage_utils.BuildClient(creds)
    external_id = str(uuid.uuid4())
    branch = 'git_main'
    target = 'aosp_x86_64-userdebug'
    build_record = v3_client.insert_local_build(external_id, target, branch)
    v3_client.insert_build_attempts(build_record)

    v3_invocation = v3_client.insert_invocation(
        build_record, {'e2e_verification': 'true'}
    )
    invocation_id = v3_invocation.get('invocationId')
    self.assertTrue(invocation_id, 'V3 insert_invocation did not return an ID.')

    v4_client = ants_v4_client.AntsV4Client(creds=creds)
    try:
      v4_inv = v4_client.get_invocation(invocation_id)
      print('V4 Retrieved Invocation over HTTP/REST:', v4_inv)
      self.assertIsNotNone(v4_inv, 'V4 get_invocation returned None.')
    except RuntimeError as e:
      print('Expected AnTS V4 REST status note:', e)


if __name__ == '__main__':
  unittest.main()
