# Copyright (C) 2026 The Android Open Source Project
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

"""Unittests for background_upload_daemon."""

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from atest import constants
from atest.logstorage import background_upload_daemon


class BackgroundUploadDaemonUnittests(unittest.TestCase):
  """Unit tests for background_upload_daemon.py."""

  def setUp(self):
    super().setUp()
    self.temp_dir = tempfile.TemporaryDirectory()
    self.results_dir = pathlib.Path(self.temp_dir.name)
    self.atest_run_id = 'test-run-123'

  def tearDown(self):
    self.temp_dir.cleanup()
    super().tearDown()

  def test_atomic_state_file_write(self):
    """Test that _write_state_file writes atomically and produces valid JSON."""
    ants_url = 'http://ab/I12345'
    invocation_id = 'I12345'
    workunit_id = 'W67890'

    state_file = background_upload_daemon.AuthThread._write_state_file(
        self.results_dir,
        self.atest_run_id,
        ants_url,
        invocation_id,
        workunit_id,
    )

    self.assertTrue(state_file.exists())
    self.assertEqual(state_file.name, background_upload_daemon.STATE_FILE_NAME)

    with open(state_file, 'r', encoding='utf-8') as f:
      data = json.load(f)

    self.assertEqual(data['atest_run_id'], self.atest_run_id)
    self.assertEqual(data['ants_url'], ants_url)
    self.assertEqual(data['invocation_id'], invocation_id)
    self.assertEqual(data['workunit_id'], workunit_id)

    # Ensure temporary file is cleaned up after atomic rename
    tmp_file = (
        self.results_dir / f'{background_upload_daemon.STATE_FILE_NAME}.tmp'
    )
    self.assertFalse(tmp_file.exists())

  @mock.patch('atest.logstorage.logstorage_utils.do_upload_flow')
  @mock.patch('atest.logstorage.logstorage_utils.is_credential_available')
  def test_auth_thread_success(self, mock_is_cred, mock_upload_flow):
    """Test AuthThread successful execution flow."""
    mock_is_cred.return_value = True

    def side_effect(config, _):
      config[constants.INVOCATION_ID] = 'inv-999'
      config[constants.WORKUNIT_ID] = 'wu-888'
      return mock.Mock(), {}

    mock_upload_flow.side_effect = side_effect

    auth_thread = background_upload_daemon.AuthThread(
        self.atest_run_id, str(self.results_dir)
    )
    auth_thread.run()

    self.assertTrue(auth_thread.auth_ready_event.is_set())
    self.assertEqual(auth_thread.invocation_id, 'inv-999')
    self.assertEqual(auth_thread.ants_url, 'http://ab/inv-999')

    state_file = self.results_dir / background_upload_daemon.STATE_FILE_NAME
    self.assertTrue(state_file.exists())

  def test_bind_ephemeral_port(self):
    """Test that BackgroundUploadDaemon successfully binds to an ephemeral port."""
    daemon = background_upload_daemon.BackgroundUploadDaemon(
        self.atest_run_id, str(self.results_dir)
    )
    port = daemon.bind_ephemeral_port()

    self.assertGreater(port, 0)
    self.assertEqual(daemon.port, port)
    if daemon.server_socket:
      daemon.server_socket.close()

  def test_configure_logging(self):
    """Test that _configure_logging successfully sets up a log file."""
    background_upload_daemon._configure_logging(str(self.results_dir))
    log_file = self.results_dir / 'atest_background_upload_daemon.log'
    self.assertTrue(log_file.exists())

  def test_redirect_stdout_stderr(self):
    """Test that _redirect_stdout_stderr replaces standard streams."""
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    try:
      background_upload_daemon._redirect_stdout_stderr()
      self.assertNotEqual(sys.stdout, original_stdout)
      self.assertNotEqual(sys.stderr, original_stderr)
    finally:
      sys.stdout = original_stdout
      sys.stderr = original_stderr

  @mock.patch('select.select')
  @mock.patch('subprocess.Popen')
  def test_spawn_daemon_success(self, mock_popen, mock_select):
    """Test that spawn_daemon successfully parses port."""
    mock_proc = mock.Mock()
    mock_proc.stdout.readline.return_value = '45727\n'
    mock_popen.return_value = mock_proc
    mock_select.return_value = ([mock_proc.stdout], [], [])

    port = background_upload_daemon.spawn_daemon('test-run-id', '/fake/dir')

    self.assertEqual(port, 45727)
    mock_popen.assert_called_once()
    called_args = mock_popen.call_args[0][0]
    self.assertIn('test-run-id', called_args)

  @mock.patch('select.select')
  @mock.patch('subprocess.Popen')
  def test_spawn_daemon_handles_none_run_id(self, mock_popen, mock_select):
    """Test that spawn_daemon falls back to generated UUID."""
    mock_proc = mock.Mock()
    mock_proc.stdout.readline.return_value = '45727\n'
    mock_popen.return_value = mock_proc
    mock_select.return_value = ([mock_proc.stdout], [], [])

    port = background_upload_daemon.spawn_daemon(None, '/fake/dir')

    self.assertEqual(port, 45727)
    mock_popen.assert_called_once()
    called_args = mock_popen.call_args[0][0]
    atest_run_id_index = called_args.index('--atest-run-id')
    self.assertIsNotNone(called_args[atest_run_id_index + 1])
    self.assertNotEqual(called_args[atest_run_id_index + 1], 'None')

  @mock.patch('select.select')
  @mock.patch('subprocess.Popen')
  def test_spawn_daemon_timeout_terminates_process(
      self, mock_popen, mock_select
  ):
    """Test that spawn_daemon terminates process on 5s timeout."""
    mock_proc = mock.Mock()
    mock_popen.return_value = mock_proc
    mock_select.return_value = ([], [], [])

    port = background_upload_daemon.spawn_daemon('test-run-id', '/fake/dir')

    self.assertIsNone(port)
    mock_proc.terminate.assert_called_once()
    mock_proc.stdout.close.assert_called()


if __name__ == '__main__':
  unittest.main()
