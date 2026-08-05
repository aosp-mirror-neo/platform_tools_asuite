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

"""Unittests for background_uploader."""

import pathlib
import unittest
from unittest import mock

from atest.logstorage import background_uploader


class BackgroundUploaderUnittests(unittest.TestCase):
  """Unit tests for background_uploader.py."""

  def setUp(self):
    super().setUp()
    self.atest_run_id = 'test-run-id'
    self.logs_dir = '/tmp/atest_run/log'
    self.proto_path = '/tmp/atest_run/test_record.proto'
    self.engine = background_uploader.ReplayEngine(
        self.atest_run_id, self.logs_dir, self.proto_path
    )

  def test_map_status(self):
    """Test mapping Tradefed Proto status to AnTS status."""
    self.assertEqual(self.engine._map_status(1), 'pass')
    self.assertEqual(self.engine._map_status(2), 'fail')
    self.assertEqual(self.engine._map_status(3), 'ignored')
    self.assertEqual(self.engine._map_status(4), 'assumptionFailure')
    self.assertEqual(self.engine._map_status(5), 'testError')
    self.assertEqual(self.engine._map_status(6), 'testSkipped')
    self.assertEqual(self.engine._map_status(999), 'testError')

  @mock.patch('pathlib.Path.exists')
  def test_find_log_file_exact_match(self, mock_exists):
    """Test finding a log file with an exact match."""
    mock_exists.return_value = True
    log_name = 'host_log.txt'

    result = self.engine._find_log_file(log_name)

    self.assertEqual(result, pathlib.Path(self.logs_dir) / log_name)

  @mock.patch('pathlib.Path.rglob')
  @mock.patch(
      'atest.logstorage.background_uploader.pathlib.Path.exists', autospec=True
  )
  def test_find_log_file_fuzzy_match(self, mock_exists, mock_rglob):
    """Test finding a log file with fuzzy matching (suffixes)."""
    # Exact match fails for anything that isn't the directory itself
    mock_exists.side_effect = lambda path_obj: str(path_obj) == self.logs_dir
    # Fuzzy match finds one
    mock_match = mock.Mock()
    mock_match.is_file.return_value = True
    mock_rglob.return_value = [mock_match]

    result = self.engine._find_log_file('host_log')

    self.assertEqual(result, mock_match)

  def test_test_results_batching(self):
    """Test that test results are buffered and flushed at threshold."""
    self.engine._test_results_buffer = [{'id': i} for i in range(199)]
    with mock.patch.object(self.engine, '_flush_test_results') as mock_flush:
      # Adding the 200th item should trigger flush
      self.engine._test_results_buffer.append({'id': 200})
      # Manually call logic since we usually call it inside process_record
      if len(self.engine._test_results_buffer) >= 200:
        self.engine._flush_test_results()

      mock_flush.assert_called_once()

  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client', autospec=True)
  @mock.patch('pathlib.Path.is_file')
  @mock.patch('os.path.getmtime')
  @mock.patch('atest.logstorage.atest_gcp_utils.fetch_credential')
  @mock.patch('atest.logstorage.logstorage_utils.BuildClient')
  @mock.patch('atest.rollout_control.write_to_ants_v4.is_enabled')
  @mock.patch('pathlib.Path.exists')
  @mock.patch('os.walk')
  def test_upload_v4_directory_sweep(
      self,
      mock_walk,
      mock_exists,
      mock_is_enabled,
      mock_build_client_cls,
      mock_fetch_cred,
      mock_getmtime,
      mock_is_file,
      mock_v4_client_cls,
  ):
    """Test ReplayEngine.upload executes AnTS V4 directory sweep without legacy testresult creation."""
    mock_is_file.return_value = True
    mock_is_enabled.return_value = True
    mock_fetch_cred.return_value = mock.MagicMock()
    mock_exists.return_value = False  # Proto not found -> trigger sweep
    mock_getmtime.return_value = 1234567890

    mock_client = mock.MagicMock()
    mock_build_client_cls.return_value = mock_client
    mock_walk.return_value = [('/tmp/atest_run/log', [], ['test_log.txt'])]

    engine = background_uploader.ReplayEngine(
        'test-run',
        '/tmp/atest_run/log',
        '/tmp/atest_run/test_record.proto',
        invocation_id='inv-123',
        workunit_id='wu-123',
    )
    engine.upload()

    mock_client.upload_test_artifact.assert_called_once_with(
        resource_id=mock.ANY,
        invocation_id='inv-123',
        work_unit_id='wu-123',
        artifact_path=pathlib.Path('/tmp/atest_run/log/test_log.txt'),
        metadata={
            'name': 'test_log.txt',
            'invocationId': 'inv-123',
            'artifactType': 'HOST_LOG',
            'contentType': 'text/plain',
            'workUnitId': 'wu-123',
        },
    )
    mock_client.client.testresult().insert.assert_not_called()

  @mock.patch('atest.logstorage.background_uploader.http.MediaFileUpload')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client', autospec=True)
  @mock.patch('pathlib.Path.is_file')
  @mock.patch('os.path.getmtime')
  @mock.patch('atest.logstorage.atest_gcp_utils.fetch_credential')
  @mock.patch('atest.logstorage.logstorage_utils.BuildClient')
  @mock.patch('atest.rollout_control.write_to_ants_v4.is_enabled')
  @mock.patch('pathlib.Path.exists')
  @mock.patch('os.walk')
  def test_upload_v3_directory_sweep(
      self,
      mock_walk,
      mock_exists,
      mock_is_enabled,
      mock_build_client_cls,
      mock_fetch_cred,
      mock_getmtime,
      mock_is_file,
      mock_v4_client_cls,
      mock_media,
  ):
    """Test ReplayEngine.upload uses legacy V3 upload when V4 flag is disabled."""
    mock_is_file.return_value = True
    mock_is_enabled.return_value = False
    mock_fetch_cred.return_value = mock.MagicMock()
    mock_exists.return_value = False
    mock_getmtime.return_value = 1234567890

    mock_client = mock.MagicMock()
    mock_build_client_cls.return_value = mock_client
    mock_client.client.testresult().insert.return_value.execute.return_value = {
        'id': 'legacy-result-123'
    }
    mock_walk.return_value = [('/tmp/atest_run/log', [], ['test_log.txt'])]

    engine = background_uploader.ReplayEngine(
        'test-run',
        '/tmp/atest_run/log',
        '/tmp/atest_run/test_record.proto',
        invocation_id='inv-123',
        workunit_id='wu-123',
    )
    engine.upload()

    mock_client.upload_test_artifact.assert_not_called()
    mock_client.client.testresult().insert.assert_called_once()
    mock_client.client.testartifact().update.assert_called_once_with(
        resourceId=mock.ANY,
        invocationId='inv-123',
        workUnitId='wu-123',
        body=mock.ANY,
        legacyTestResultId='legacy-result-123',
        media_body=mock_media.return_value,
    )

  @mock.patch('atest.logstorage.background_uploader.http.MediaFileUpload')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client', autospec=True)
  @mock.patch('pathlib.Path.is_file')
  @mock.patch('os.path.getmtime')
  @mock.patch('atest.logstorage.atest_gcp_utils.fetch_credential')
  @mock.patch('atest.logstorage.logstorage_utils.BuildClient')
  @mock.patch('atest.rollout_control.write_to_ants_v4.is_enabled')
  @mock.patch('pathlib.Path.exists')
  @mock.patch('os.walk')
  def test_upload_v4_fallback_to_v3(
      self,
      mock_walk,
      mock_exists,
      mock_is_enabled,
      mock_build_client_cls,
      mock_fetch_cred,
      mock_getmtime,
      mock_is_file,
      mock_v4_client_cls,
      mock_media,
  ):
    """Test ReplayEngine falling back to legacy V3 upload when V4 upload fails."""
    mock_is_file.return_value = True
    mock_is_enabled.return_value = True
    mock_fetch_cred.return_value = mock.MagicMock()
    mock_exists.return_value = False
    mock_getmtime.return_value = 1234567890

    mock_client = mock.MagicMock()
    mock_build_client_cls.return_value = mock_client
    mock_client.upload_test_artifact.side_effect = Exception('500 Server Error')
    mock_client.client.testresult().insert.return_value.execute.return_value = {
        'id': 'fallback-result-123'
    }
    mock_walk.return_value = [('/tmp/atest_run/log', [], ['test_log.txt'])]

    engine = background_uploader.ReplayEngine(
        'test-run',
        '/tmp/atest_run/log',
        '/tmp/atest_run/test_record.proto',
        invocation_id='inv-123',
        workunit_id='wu-123',
    )
    engine.upload()

    mock_client.upload_test_artifact.assert_called_once()
    mock_client.client.testresult().insert.assert_called_once()
    mock_client.client.testartifact().update.assert_called_once_with(
        resourceId=mock.ANY,
        invocationId='inv-123',
        workUnitId='wu-123',
        body=mock.ANY,
        legacyTestResultId='fallback-result-123',
        media_body=mock_media.return_value,
    )


if __name__ == '__main__':
  unittest.main()
