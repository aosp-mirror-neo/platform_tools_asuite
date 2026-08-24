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

  def test_workunit_update_includes_id_and_workunit_id(self):
    """Test that workunit update payloads include both 'id' and 'workUnitId'."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    mock_client = mock.Mock()
    worker.client = mock_client
    worker.current_run_name = 'test'
    worker.current_workunit_id = 'WU_TEST_123'
    worker.current_run_body = {'name': 'test'}
    worker._process_event('TEST_RUN_ENDED {}', 'I123', 'WU_ROOT')
    self.assertEqual(len(worker.pending_completed_workunits), 1)
    wu_id, called_body = worker.pending_completed_workunits[0]
    self.assertEqual(wu_id, 'WU_TEST_123')
    self.assertEqual(called_body.get('id'), 'WU_TEST_123')
    self.assertEqual(called_body.get('workUnitId'), 'WU_TEST_123')

  def test_flush_test_results_batch_wraps_entries(self):
    """Test that _flush_test_results_batch wraps results in testResult and token."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    mock_client = mock.Mock()
    worker.client = mock_client
    worker.executor = mock.Mock()
    worker.test_results_buffer = [{
        'invocationId': 'I123',
        'workUnitId': 'WU123',
        'testStatus': 'PASS',
    }]
    worker._flush_test_results_batch()
    worker.executor.submit.assert_called_once()
    _, submitted_body, _ = worker.executor.submit.call_args[0]
    self.assertIn('testResults', submitted_body)
    self.assertEqual(len(submitted_body['testResults']), 1)
    entry = submitted_body['testResults'][0]
    self.assertEqual(entry.get('token'), '0')
    self.assertIn('testResult', entry)
    self.assertEqual(entry['testResult'].get('testStatus'), 'PASS')

  def test_process_event_module_name_grouping(self):
    """Test that testIdentifier['module'] uses current_module_name."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'

    event_json = json.dumps(
        {'className': 'com.android.adb.APacketReader', 'testName': 'testRead'}
    )
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)
    tr = worker.test_results_buffer[0]
    self.assertEqual(tr['testIdentifier']['module'], 'adb_test')
    self.assertEqual(
        tr['testIdentifier']['testClass'], 'com.android.adb.APacketReader'
    )

  def test_process_event_ignored_test_status(self):
    """Test that TEST_IGNORED maps testStatus to IGNORED."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'

    event_json = json.dumps(
        {'className': 'APacketReader', 'testName': 'testIgnored'}
    )
    worker._process_event(f'TEST_IGNORED {event_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)
    tr = worker.test_results_buffer[0]
    self.assertEqual(tr['testStatus'], 'IGNORED')
    self.assertIsNone(worker.current_test_status)

  def test_process_event_assumption_failure_status(self):
    """Test that TEST_ASSUMPTION_FAILURE maps testStatus to ASSUMPTION_FAILURE."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'

    event_json = json.dumps(
        {'className': 'APacketReader', 'testName': 'testAssumption'}
    )
    worker._process_event(
        f'TEST_ASSUMPTION_FAILURE {event_json}', 'I123', 'WU_ROOT'
    )
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)
    tr = worker.test_results_buffer[0]
    self.assertEqual(tr['testStatus'], 'ASSUMPTION_FAILURE')

  def test_process_event_test_ended_deduplication(self):
    """Test that duplicate TEST_ENDED events within the same run are deduplicated."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'
    worker.current_run_name = 'adb_test'

    event_json = json.dumps(
        {'className': 'com.android.adb.APacketReader', 'testName': 'testRead'}
    )
    # First socket sends TEST_ENDED
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')
    # Second socket sends duplicate TEST_ENDED
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)

  def test_dual_socket_interleaved_test_status_leak(self):
    """Test that duplicate trailing TEST_IGNORED does not leak into next passing test."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'
    worker.current_run_name = 'adb_test'

    test1_json = json.dumps(
        {'className': 'socket_spec', 'testName': 'testIgnored'}
    )
    test2_json = json.dumps(
        {'className': 'socket_spec', 'testName': 'testPassing'}
    )

    # Socket 1 processes Test 1 (Ignored)
    worker._process_event(f'TEST_IGNORED {test1_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {test1_json}', 'I123', 'WU_ROOT')

    # Socket 2 sends duplicate trailing events for Test 1
    worker._process_event(f'TEST_IGNORED {test1_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {test1_json}', 'I123', 'WU_ROOT')

    # Socket 1 processes Test 2 (Passing)
    worker._process_event(f'TEST_STARTED {test2_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {test2_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 2)
    self.assertEqual(worker.test_results_buffer[0]['testStatus'], 'IGNORED')
    self.assertEqual(worker.test_results_buffer[1]['testStatus'], 'PASS')

  def test_process_event_module_ended_preserves_last_module_name(self):
    """Test that trailing TEST_ENDED after TEST_MODULE_ENDED uses last_module_name."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_workunit_id = 'WU_MOD_1'
    worker.current_module_name = 'adb_test'
    worker.current_module_body = {'name': 'adb_test'}

    worker._process_event('TEST_MODULE_ENDED {}', 'I123', 'WU_ROOT')
    self.assertIsNone(worker.current_module_name)
    self.assertEqual(worker.last_module_name, 'adb_test')

    event_json = json.dumps({
        'className': 'com.android.adb.APacketReader',
        'testName': 'testTrailing',
    })
    worker._process_event(f'TEST_ENDED {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)
    tr = worker.test_results_buffer[0]
    self.assertEqual(tr['testIdentifier']['module'], 'adb_test')

  @mock.patch('os.path.exists', return_value=True)
  def test_process_event_log_association_deduplication(self, mock_exists):
    """Test that duplicate LOG_ASSOCIATION events for the same file are deduplicated."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.executor = mock.Mock()

    event_json = json.dumps({'loggedFile': '/tmp/test_log.txt'})
    # First socket sends LOG_ASSOCIATION
    worker._process_event(f'LOG_ASSOCIATION {event_json}', 'I123', 'WU_ROOT')
    # Second socket sends duplicate LOG_ASSOCIATION
    worker._process_event(f'LOG_ASSOCIATION {event_json}', 'I123', 'WU_ROOT')

    self.assertEqual(worker.executor.submit.call_count, 1)
    self.assertTrue(mock_exists.called)

  def test_create_resource_id_preserves_extension(self):
    """Test that _create_resource_id preserves file extensions at the end."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    res_id1 = worker._create_resource_id('test_file.log')
    res_id2 = worker._create_resource_id('test_file.log')
    self.assertTrue(res_id1.endswith('.log'))
    self.assertTrue(res_id1.startswith('test_file_'))
    self.assertNotEqual(res_id1, res_id2)

  def test_ser_file_filtering(self):
    """Test that .ser Java serialization files are ignored during upload."""
    mock_client = mock.Mock()
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.client = mock_client
    worker._upload_artifact_safe(
        'res123', 'I123', '/tmp/serial-util.ser', 'WU1'
    )
    mock_client.upload_artifact.assert_not_called()

  def test_sweep_and_upload_remaining_artifacts_workunit_assignment(self):
    """Test that directory sweeps assign module outputs, stdout, and stderr to module WorkUnit."""
    mock_client = mock.Mock()
    mock_daemon = mock.Mock()
    mock_daemon.results_dir = str(self.results_dir)
    worker = background_upload_daemon.MetadataWorker(mock_daemon)
    worker.client = mock_client
    worker._register_module_workunit('adb_test', 'WU_ADB')
    worker._register_module_workunit('x86_64 libbase_test', 'WU_LIBBASE')

    adb_dir = self.results_dir / 'adb_test'
    adb_dir.mkdir()
    adb_output = adb_dir / 'adb_test-output_123.txt'
    adb_output.write_text('adb output', encoding='utf-8')
    adb_cfg = adb_dir / 'module-configuration_111.xml'
    adb_cfg.write_text('<config/>', encoding='utf-8')

    libbase_dir = self.results_dir / 'libbase_test'
    libbase_dir.mkdir()
    libbase_output = libbase_dir / 'libbase_test64-output_456.txt'
    libbase_output.write_text('libbase output', encoding='utf-8')
    libbase_cfg = libbase_dir / 'module-configuration_222.xml'
    libbase_cfg.write_text('<config/>', encoding='utf-8')

    root_cfg = self.results_dir / 'tradefed-expanded-config_999.xml'
    root_cfg.write_text('<config/>', encoding='utf-8')
    state_file = self.results_dir / 'atest_upload_state.json'
    state_file.write_text('{}', encoding='utf-8')

    with mock.patch.object(worker.executor, 'submit') as mock_submit:
      worker._sweep_and_upload_remaining_artifacts('I123', 'WU_ROOT')
      call_map = {}
      for call_args in mock_submit.call_args_list:
        file_path = call_args[0][3]
        target_wu = call_args[0][4]
        call_map[pathlib.Path(file_path).name] = target_wu

      self.assertNotIn(str(state_file), call_map)
      self.assertEqual(call_map.get('adb_test-output_123.txt'), 'WU_ADB')
      self.assertEqual(call_map.get('module-configuration_111.xml'), 'WU_ADB')
      self.assertEqual(
          call_map.get('libbase_test64-output_456.txt'), 'WU_LIBBASE'
      )
      self.assertEqual(
          call_map.get('module-configuration_222.xml'), 'WU_LIBBASE'
      )
      self.assertEqual(
          call_map.get('tradefed-expanded-config_999.xml'), 'WU_ROOT'
      )

  def test_flush_test_results_batch(self):
    """Test that _flush_test_results_batch flushes buffered items."""
    mock_client = mock.Mock()
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.client = mock_client
    worker.test_results_buffer = [{'testId': 'test-1'}, {'testId': 'test-2'}]
    worker._flush_test_results_batch()
    self.assertEqual(len(worker.test_results_buffer), 0)
    worker.executor.shutdown(wait=True)
    mock_client.batch_insert_test_results.assert_called_once()

  def test_process_event_test_failed_preserves_stack_trace(self):
    """Test that TEST_FAILED captures trace and attaches to TestResult debugInfo."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_name = 'adb_test'
    worker.current_run_name = 'adb_test'

    fail_json = json.dumps({
        'className': 'LocalSocketTest',
        'testName': 'close_socket',
        'trace': 'Failure at line 106: expected -1 vs 0',
    })
    end_json = json.dumps({
        'className': 'LocalSocketTest',
        'testName': 'close_socket',
    })
    worker._process_event(f'TEST_FAILED {fail_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {end_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 1)
    tr = worker.test_results_buffer[0]
    self.assertEqual(tr['testStatus'], 'FAIL')
    self.assertIn('debugInfo', tr)
    self.assertEqual(
        tr['debugInfo']['trace'], 'Failure at line 106: expected -1 vs 0'
    )

  def test_process_event_test_run_failed_marks_workunit_error(self):
    """Test that TEST_RUN_FAILED marks TF_TEST_RUN work unit with ERROR state and debugInfo."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.current_workunit_id = 'WU_RUN_1'
    worker.current_module_workunit_id = 'WU_MOD_1'
    worker.current_module_name = 'adb_test'
    worker.current_run_name = 'adb_test'
    worker.current_run_body = {'name': 'adb_test', 'type': 'TF_TEST_RUN'}
    worker.current_module_body = {'name': 'adb_test', 'type': 'TF_MODULE'}

    run_fail_json = json.dumps(
        {'reason': 'Test run incomplete. Expected 142 tests, received 65'}
    )
    worker._process_event(f'TEST_RUN_FAILED {run_fail_json}', 'I123', 'WU_ROOT')
    worker._process_event('TEST_RUN_ENDED {}', 'I123', 'WU_ROOT')
    worker._process_event('TEST_MODULE_ENDED {}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.pending_completed_workunits), 2)
    run_wu_id, run_wu = worker.pending_completed_workunits[0]
    self.assertEqual(run_wu_id, 'WU_RUN_1')
    self.assertEqual(run_wu['state'], 'ERROR')
    self.assertIn('debugInfo', run_wu)
    self.assertEqual(
        run_wu['debugInfo']['trace'],
        'Test run incomplete. Expected 142 tests, received 65',
    )

    mod_wu_id, mod_wu = worker.pending_completed_workunits[1]
    self.assertEqual(mod_wu_id, 'WU_MOD_1')
    self.assertEqual(mod_wu['state'], 'ERROR')

  def test_find_target_workunit_module_routing(self):
    """Test that _find_target_workunit resolves module WorkUnits from directory and filename."""
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker._register_module_workunit('adb_test', 'WU_ADB')
    worker._register_module_workunit('x86_64 libbase_test', 'WU_LIBBASE')

    # Match by directory
    self.assertEqual(
        worker._find_target_workunit(
            '/tmp/log/adb_test/module-configuration.xml', 'WU_ROOT'
        ),
        'WU_ADB',
    )
    # Match by filename
    self.assertEqual(
        worker._find_target_workunit(
            '/tmp/log/libbase_test64-output_123.txt', 'WU_ROOT'
        ),
        'WU_LIBBASE',
    )
    # Fallback to root
    self.assertEqual(
        worker._find_target_workunit(
            '/tmp/log/tradefed-expanded-config.xml', 'WU_ROOT'
        ),
        'WU_ROOT',
    )

  def test_process_event_multi_module_isolation_and_deduplication(self):
    """Test that tests in multi-module runs route to their respective WorkUnits and deduplicate."""
    mock_client = mock.Mock()
    mock_client.insert_work_unit.side_effect = [
        {'id': 'WU_MOD_ADB'},
        {'id': 'WU_RUN_ADB'},
        {'id': 'WU_MOD_HELLO'},
        {'id': 'WU_RUN_HELLO'},
    ]
    worker = background_upload_daemon.MetadataWorker(mock.Mock())
    worker.client = mock_client

    # Module 1 (adb_test) starts and finishes its runner
    worker._process_event(
        'TEST_RUN_STARTED {"runName": "x86_64 adb_test"}', 'I123', 'WU_ROOT'
    )
    worker._process_event('TEST_RUN_ENDED {}', 'I123', 'WU_ROOT')
    worker._process_event('TEST_MODULE_ENDED {}', 'I123', 'WU_ROOT')

    # Module 2 (hello_world_test) starts and finishes its runner
    worker._process_event(
        'TEST_RUN_STARTED {"runName": "x86_64 hello_world_test"}',
        'I123',
        'WU_ROOT',
    )
    worker._process_event('TEST_RUN_ENDED {}', 'I123', 'WU_ROOT')
    worker._process_event('TEST_MODULE_ENDED {}', 'I123', 'WU_ROOT')

    # Delayed test from Module 1 arrives with explicit moduleName and runName
    adb_test_json = json.dumps({
        'moduleName': 'x86_64 adb_test',
        'runName': 'x86_64 adb_test',
        'className': 'LocalSocketTest',
        'testName': 'test_socket',
    })
    worker._process_event(f'TEST_STARTED {adb_test_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {adb_test_json}', 'I123', 'WU_ROOT')

    # Test from Module 2 arrives
    hello_test_json = json.dumps({
        'moduleName': 'x86_64 hello_world_test',
        'runName': 'x86_64 hello_world_test',
        'className': 'HelloWorldTest',
        'testName': 'test_print',
    })
    worker._process_event(f'TEST_STARTED {hello_test_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {hello_test_json}', 'I123', 'WU_ROOT')

    # Duplicate emission of Module 1 test arrives
    worker._process_event(f'TEST_STARTED {adb_test_json}', 'I123', 'WU_ROOT')
    worker._process_event(f'TEST_ENDED {adb_test_json}', 'I123', 'WU_ROOT')

    self.assertEqual(len(worker.test_results_buffer), 2)
    adb_result = worker.test_results_buffer[0]
    self.assertEqual(adb_result['workUnitId'], 'WU_RUN_ADB')
    self.assertEqual(adb_result['testIdentifier']['module'], 'x86_64 adb_test')

    hello_result = worker.test_results_buffer[1]
    self.assertEqual(hello_result['workUnitId'], 'WU_RUN_HELLO')
    self.assertEqual(
        hello_result['testIdentifier']['module'], 'x86_64 hello_world_test'
    )


if __name__ == '__main__':
  unittest.main()
