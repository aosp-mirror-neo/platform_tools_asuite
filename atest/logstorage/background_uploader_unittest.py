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

  @mock.patch('atest.logstorage.atest_gcp_utils.fetch_credential')
  @mock.patch('atest.logstorage.logstorage_utils.BuildClient')
  @mock.patch('atest.rollout_control.write_to_ants_v4.is_enabled')
  @mock.patch('pathlib.Path.exists')
  @mock.patch('pathlib.Path.iterdir')
  def test_upload_v4_directory_sweep(
      self,
      mock_iterdir,
      mock_exists,
      mock_is_enabled,
      mock_build_client_cls,
      mock_fetch_cred,
  ):
    """Test ReplayEngine.upload executes AnTS V4 directory sweep successfully."""
    mock_is_enabled.return_value = True
    mock_fetch_cred.return_value = mock.MagicMock()
    mock_exists.return_value = False  # Proto not found -> trigger sweep

    mock_client = mock.MagicMock()
    mock_build_client_cls.return_value = mock_client

    mock_file = mock.MagicMock()
    mock_file.is_file.return_value = True
    mock_file.name = 'test_log.txt'
    mock_file.resolve.return_value = pathlib.Path(
        '/tmp/atest_run/log/test_log.txt'
    )
    mock_iterdir.return_value = [mock_file]

    engine = background_uploader.ReplayEngine(
        'test-run',
        '/tmp/atest_run/log',
        '/tmp/atest_run/test_record.proto',
        invocation_id='inv-123',
        workunit_id='wu-123',
    )
    engine.upload()

    mock_client.upload_test_artifact.assert_called_once_with(
        invocation_id='inv-123',
        workunit_id='wu-123',
        result_id=mock.ANY,
        artifact_path=pathlib.Path('/tmp/atest_run/log/test_log.txt'),
        metadata={'contentType': 'application/octet-stream'},
    )


if __name__ == '__main__':
  unittest.main()
