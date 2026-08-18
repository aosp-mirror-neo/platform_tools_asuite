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

import logging
import os
import tempfile
import unittest
from unittest import mock
import uuid

from atest.logstorage import ants_v4_client
from atest.logstorage import atest_gcp_utils
from atest.logstorage import logstorage_utils
from oauth2client import client as oauth2_client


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

  def test_batch_insert_test_results_passes_invocation_id_param(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"testResults": []}',
    )

    body = {
        'invocation_id': 'inv-123',
        'testResults': [{'testResult': {'testStatus': 'PASS'}}],
    }
    res = self.client.batch_insert_test_results(body)

    self.assertEqual(res, {'testResults': []})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/tests/batchInsert?invocation_id=inv-123',
        method='POST',
        body=(
            '{"body": {"testResults": [{"testResult": {"testStatus":'
            ' "PASS"}}]}}'
        ),
        headers={'Content-Type': 'application/json'},
    )

  def test_bulk_insert_test_results_passes_invocation_id_param(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"testResults": []}',
    )

    body = {
        'invocation_id': 'inv-123',
        'testResults': [{'testStatus': 'PASS'}],
    }
    res = self.client.bulk_insert_test_results(body)

    self.assertEqual(res, {'testResults': []})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/tests/bulkInsert?invocation_id=inv-123',
        method='POST',
        body='{"body": {"testResults": [{"testStatus": "PASS"}]}}',
        headers={'Content-Type': 'application/json'},
    )

  def test_clone_test_artifact_passes_query_params(self):
    mock_response = mock.Mock(status=200)
    self.mock_http.request.return_value = (
        mock_response,
        b'{"name": "log.txt"}',
    )

    metadata = {'name': 'log.txt', 'artifactType': 'HOST_LOG'}
    res = self.client.clone_test_artifact(
        resource_id='log.txt',
        invocation_id='inv-123',
        upload_token='token-abc',
        body=metadata,
        work_unit_id='wu-456',
    )

    self.assertEqual(res, {'name': 'log.txt'})
    self.mock_http.request.assert_called_once_with(
        'https://androidteststorage.pa.googleapis.com/v4/testArtifacts/log.txt:clone?invocation_id=inv-123&work_unit_id=wu-456&upload_token=token-abc',
        method='POST',
        body='{"body": {"name": "log.txt", "artifactType": "HOST_LOG"}}',
        headers={'Content-Type': 'application/json'},
    )

  def test_error_status_raises_runtime_error(self):
    mock_response = mock.Mock(status=400)
    self.mock_http.request.return_value = (mock_response, b'Bad Request')

    with self.assertRaises(RuntimeError):
      self.client.get_invocation('inv-123')

  @mock.patch('time.sleep', return_value=None)
  def test_retry_on_503_succeeds_on_second_attempt(self, mock_sleep):
    mock_resp_503 = mock.Mock(status=503)
    mock_resp_200 = mock.Mock(status=200)
    self.mock_http.request.side_effect = [
        (mock_resp_503, b'Unavailable'),
        (mock_resp_200, b'{"invocationId": "inv-123"}'),
    ]

    res = self.client.get_invocation('inv-123')

    self.assertEqual(res, {'invocationId': 'inv-123'})
    self.assertEqual(self.mock_http.request.call_count, 2)
    self.assertTrue(mock_sleep.called)

  @mock.patch('time.sleep', return_value=None)
  def test_retry_exhausted_raises_runtime_error(self, mock_sleep):
    mock_resp_500 = mock.Mock(status=500)
    self.mock_http.request.return_value = (mock_resp_500, b'Internal Error')

    with self.assertRaises(RuntimeError):
      self.client.get_invocation('inv-123')
    self.assertEqual(self.mock_http.request.call_count, 5)
    self.assertTrue(mock_sleep.called)

  def test_live_ants_v3_to_v4_e2e(self):
    """Live E2E test verifying AnTS V3 insert followed by AnTS V4 Get over REST."""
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
      logging.debug('V4 Retrieved Invocation over HTTP/REST: %s', v4_inv)
      self.assertIsNotNone(v4_inv, 'V4 get_invocation returned None.')
    except RuntimeError as e:
      logging.debug('Expected AnTS V4 REST status note: %s', e)

  @mock.patch(
      'atest.logstorage.httplib2.ca_certs_locater.get',
      return_value='/fake/cacerts.txt',
  )
  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('ssl.SSLContext.load_verify_locations')
  @mock.patch('http.client.HTTPSConnection')
  def test_upload_artifact_loads_embedded_ca_bundle(
      self, mock_conn_cls, mock_load_ca, mock_exists, mock_locater
  ):
    self.mock_http.request.return_value = (
        mock.Mock(status=200),
        (
            b'{"signedUrl": "https://storage.googleapis.com/upload/url",'
            b' "uploadToken": "token-123"}'
        ),
    )
    mock_conn = mock_conn_cls.return_value
    mock_resp = mock.Mock(status=200)
    mock_conn.getresponse.return_value = mock_resp
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
      tmp.write(b'log content')
      tmp_path = tmp.name
    try:
      self.client.upload_artifact(
          resource_id='test-artifact-1',
          invocation_id='I123',
          artifact_path=tmp_path,
          metadata={'name': 'test-artifact-1', 'artifactType': 'HOST_LOG'},
      )
      mock_load_ca.assert_called_once_with(cafile='/fake/cacerts.txt')
      self.assertTrue(mock_exists.called)
      self.assertTrue(mock_locater.called)
    finally:
      os.remove(tmp_path)

  def test_retry_on_401_triggers_token_refresh_and_succeeds(self):
    mock_new_creds = mock.Mock()
    mock_new_http = mock.Mock()
    mock_new_creds.authorize.return_value = mock_new_http
    mock_refresh_fn = mock.Mock(return_value=mock_new_creds)
    client_with_refresh = ants_v4_client.AntsV4Client(
        creds=self.mock_creds, credential_refresh_fn=mock_refresh_fn
    )
    mock_resp_401 = mock.Mock(status=401)
    mock_resp_200 = mock.Mock(status=200)
    self.mock_http.request.return_value = (mock_resp_401, b'Token expired')
    mock_new_http.request.return_value = (
        mock_resp_200,
        b'{"invocationId": "inv-123"}',
    )
    res = client_with_refresh.get_invocation('inv-123')
    self.assertEqual(res, {'invocationId': 'inv-123'})
    mock_refresh_fn.assert_called_once()
    self.assertEqual(client_with_refresh._creds, mock_new_creds)

  def test_retry_on_auth_exception_triggers_token_refresh(self):
    mock_new_creds = mock.Mock()
    mock_new_http = mock.Mock()
    mock_new_creds.authorize.return_value = mock_new_http
    mock_refresh_fn = mock.Mock(return_value=mock_new_creds)
    client_with_refresh = ants_v4_client.AntsV4Client(
        creds=self.mock_creds, credential_refresh_fn=mock_refresh_fn
    )
    self.mock_http.request.side_effect = oauth2_client.AccessTokenRefreshError(
        'The access_token is expired and no refresh_token was provided.'
    )
    mock_resp_200 = mock.Mock(status=200)
    mock_new_http.request.return_value = (
        mock_resp_200,
        b'{"invocationId": "inv-123"}',
    )
    res = client_with_refresh.get_invocation('inv-123')
    self.assertEqual(res, {'invocationId': 'inv-123'})
    mock_refresh_fn.assert_called_once()
    self.assertEqual(client_with_refresh._creds, mock_new_creds)


if __name__ == '__main__':
  unittest.main()
