#!/usr/bin/env python3
#
# Copyright 2017, The Android Open Source Project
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

"""Unittests for atest."""

# pylint: disable=invalid-name

import argparse
import datetime
from importlib import reload
import json
import os
import pathlib
import queue
import signal
import subprocess
import tempfile
from typing import List
import unittest
from unittest import mock

from atest import arg_parser
from atest import atest_configs
from atest import atest_main
from atest import atest_utils
from atest import constants
from atest import early_device_check
from atest import module_info
from atest import rollout_control
from atest.atest_enum import DetectType, FastRunSupportStat
from atest.atest_enum import ExitCode
from atest.atest_enum import ModuleInfoAutoRebuildTriggerStat
from atest.metrics import metrics_utils
from atest.test_finders import test_info
from pyfakefs import fake_filesystem_unittest


# pylint: disable=protected-access
class AtestUnittests(unittest.TestCase):
  """Unit tests for atest_main.py"""

  @mock.patch('os.environ.get')
  def test_missing_environment_variables(self, mock_env_get):
    """Test _missing_environment_variables method."""
    test_cases = [
        ('uninitialized', None, True),
        ('initialized', 'out/testcases/', False),
    ]

    for name, return_value, expected in test_cases:
      with self.subTest(name=name):
        mock_env_get.side_effect = lambda key, default=None, val=return_value: (
            val if val is not None else default
        )
        self.assertEqual(
            bool(atest_main._missing_environment_variables()), expected
        )

  @mock.patch.object(atest_main.background_upload_daemon, 'spawn_daemon')
  @mock.patch.object(
      atest_main.logstorage_utils, 'is_upload_enabled', return_value=True
  )
  @mock.patch('os.getenv')
  def test_bypass_upload_daemon_env(
      self, mock_getenv, _mock_upload_enabled, mock_spawn
  ):
    """Test that ATEST_BYPASS_UPLOAD_DAEMON=1 bypasses daemon spawn."""
    mock_getenv.side_effect = lambda k, default=None: (
        '1' if k == constants.ATEST_BYPASS_UPLOAD_DAEMON else default
    )
    main = atest_main._AtestMain(
        ['atest', 'hello_world_test', '--request-upload-result']
    )
    with mock.patch.object(
        atest_main, '_parse_args', return_value=mock.MagicMock()
    ):
      with mock.patch.object(atest_main, '_configure_logging'):
        with mock.patch.object(atest_main, 'parse_steps'):
          with mock.patch.object(atest_main.metrics, 'get_run_id'):
            main._check_envs_and_args()
    mock_spawn.assert_not_called()

  def _assert_args_in_order(self, arg_list: List[str], arg0: str, arg1: str):
    self.assertTrue(
        (arg0, arg1) in zip(arg_list, arg_list[1:]),
        f"'{arg0}' is not immediately followed by '{arg1}' in {arg_list}",
    )

  def test_parse_args_with_tests(self):
    """Test _parse_args with test arguments."""
    # Test out test and custom args are properly retrieved.
    args = [
        'test_name_one',
        'test_name_two',
        '--',
        '--custom_arg',
        'custom_arg_val',
    ]
    parsed_args = atest_main._parse_args(args)
    self.assertEqual(parsed_args.tests, ['test_name_one', 'test_name_two'])
    self._assert_args_in_order(
        parsed_args.custom_args, '--custom_arg', 'custom_arg_val'
    )

  def test_parse_args_and_get_extra_args_fail_fast(self):
    """Test parsing --fail-fast and mapping to extra_args."""
    parsed_args = atest_main._parse_args(['--fail-fast', 'test_name'])
    self.assertTrue(parsed_args.fail_fast)
    extra_args = atest_main.get_extra_args(parsed_args)
    self.assertEqual(extra_args.get(constants.FAIL_FAST), True)

  def test_parse_args_and_get_extra_args_explicit_no_fail_fast(self):
    """Test extra_args does not contain FAIL_FAST when --no-fail-fast is passed."""
    parsed_args = atest_main._parse_args(['--no-fail-fast', 'test_name'])
    self.assertFalse(parsed_args.fail_fast)
    extra_args = atest_main.get_extra_args(parsed_args)
    self.assertNotIn(constants.FAIL_FAST, extra_args)

  def test_parse_args_fail_fast_default(self):
    """Test fail_fast defaults to rollout_control.default_fail_fast.is_enabled()."""
    parsed_args = atest_main._parse_args(['test_name'])
    self.assertEqual(
        parsed_args.fail_fast,
        rollout_control.default_fail_fast.is_enabled(),
    )

  @mock.patch.object(
      rollout_control.default_fail_fast, 'is_enabled', return_value=True
  )
  def test_parse_args_fail_fast_default_enabled(self, mock_is_enabled):
    """Test fail_fast defaults to True when default_fail_fast is enabled."""
    parsed_args = atest_main._parse_args(['test_name'])
    self.assertTrue(parsed_args.fail_fast)
    extra_args = atest_main.get_extra_args(parsed_args)
    self.assertEqual(extra_args.get(constants.FAIL_FAST), True)

  @mock.patch.object(
      rollout_control.default_fail_fast, 'is_enabled', return_value=False
  )
  def test_parse_args_fail_fast_default_disabled(self, mock_is_enabled):
    """Test fail_fast defaults to False when default_fail_fast is disabled."""
    parsed_args = atest_main._parse_args(['test_name'])
    self.assertFalse(parsed_args.fail_fast)
    extra_args = atest_main.get_extra_args(parsed_args)
    self.assertNotIn(constants.FAIL_FAST, extra_args)

  @mock.patch.object(
      atest_main.result_reporter, 'ResultReporter', autospec=True
  )
  def test_execute_fail_fast_exits_early_on_failure(self, mock_reporter_cls):
    """Test _TestModuleExecutionPlan.execute aborts remaining invocations on failure when --fail-fast is enabled."""
    mock_reporter = mock.MagicMock()
    mock_reporter.failed_tests = ['SomeFailedTest']
    mock_reporter.print_summary.return_value = ExitCode.TEST_FAILURE
    mock_reporter_cls.return_value = mock_reporter

    args = atest_main._parse_args(['--fail-fast', 'test_name'])
    atest_configs.GLOBAL_ARGS = args
    extra_args = {constants.FAIL_FAST: True}

    inv1 = mock.MagicMock()
    inv1.run_all_tests.return_value = ExitCode.TEST_FAILURE
    inv2 = mock.MagicMock()
    inv2.run_all_tests.return_value = ExitCode.SUCCESS

    plan = atest_main._TestModuleExecutionPlan(
        args=args,
        extra_args=extra_args,
        test_infos=[],
        test_runner_invocations=[inv1, inv2],
    )
    exit_code = plan.execute()

    inv1.run_all_tests.assert_called_once_with(mock_reporter)
    inv2.run_all_tests.assert_not_called()
    self.assertEqual(exit_code, ExitCode.TEST_FAILURE)

  @mock.patch.object(
      atest_main.result_reporter, 'ResultReporter', autospec=True
  )
  def test_execute_no_fail_fast_runs_all_invocations(self, mock_reporter_cls):
    """Test _TestModuleExecutionPlan.execute runs all invocations when --fail-fast is omitted even if failures occur."""
    mock_reporter = mock.MagicMock()
    mock_reporter.failed_tests = ['SomeFailedTest']
    mock_reporter.print_summary.return_value = ExitCode.TEST_FAILURE
    mock_reporter_cls.return_value = mock_reporter

    args = atest_main._parse_args(['test_name'])
    atest_configs.GLOBAL_ARGS = args
    extra_args = {}

    inv1 = mock.MagicMock()
    inv1.run_all_tests.return_value = ExitCode.TEST_FAILURE
    inv2 = mock.MagicMock()
    inv2.run_all_tests.return_value = ExitCode.SUCCESS

    plan = atest_main._TestModuleExecutionPlan(
        args=args,
        extra_args=extra_args,
        test_infos=[],
        test_runner_invocations=[inv1, inv2],
    )
    exit_code = plan.execute()

    inv1.run_all_tests.assert_called_once_with(mock_reporter)
    inv2.run_all_tests.assert_called_once_with(mock_reporter)
    self.assertEqual(exit_code, ExitCode.TEST_FAILURE)

  def test_parse_args_no_tests(self):
    """Test _parse_args with no test arguments."""
    custom_arg_val = 'custom_arg_val'
    pos_custom_arg = 'pos_custom_arg'

    # Test out custom positional args with no test args.
    args = ['--', pos_custom_arg, custom_arg_val]
    parsed_args = atest_main._parse_args(args)
    self.assertEqual(parsed_args.tests, [])
    self._assert_args_in_order(
        parsed_args.custom_args, pos_custom_arg, custom_arg_val
    )

  def test_has_valid_test_mapping_args(self):
    """Test _has_valid_test_mapping_args method."""
    # Test test mapping related args are not mixed with incompatible args.
    test_cases = [
        (
            'with_test_mapping',
            [
                '--test-mapping',
                '--annotation-filter',
                'androidx.test.filters.SmallTest',
            ],
        ),
        (
            'with_include_subdirs',
            [
                '--include-subdirs',
                '--annotation-filter',
                'androidx.test.filters.SmallTest',
            ],
        ),
    ]

    for name, args in test_cases:
      with self.subTest(name=name):
        parsed_args = atest_main._parse_args(args)
        self.assertFalse(
            atest_main._has_valid_test_mapping_args(parsed_args),
            f'Failed to validate: {args}',
        )

  @mock.patch.object(
      atest_configs, 'GLOBAL_ARGS', mock.MagicMock(wait_for_debugger=False)
  )
  @mock.patch.object(
      atest_main.result_reporter, 'ResultReporter', autospec=True
  )
  def test_test_mapping_execution_plan_fail_fast(self, mock_reporter_cls):
    """Test _TestMappingExecutionPlan aborts remaining invocations on failure when fail-fast is set."""
    mock_reporter = mock.MagicMock(failed_tests=['FailedTest'])
    mock_reporter.print_summary.return_value = ExitCode.TEST_FAILURE
    mock_reporter_cls.return_value = mock_reporter

    inv1 = mock.MagicMock(
        test_infos=['test1'],
        run_all_tests=mock.MagicMock(return_value=ExitCode.TEST_FAILURE),
    )
    inv2 = mock.MagicMock(test_infos=['test2'])

    plan = atest_main._TestMappingExecutionPlan(
        args=atest_configs.GLOBAL_ARGS,
        extra_args={constants.FAIL_FAST: True},
        test_infos=[],
        test_type_to_invocations={'presubmit': [inv1, inv2]},
    )
    self.assertEqual(plan.execute(), ExitCode.TEST_FAILURE)
    inv2.run_all_tests.assert_not_called()

  @mock.patch.object(atest_utils, 'are_all_devices_offline', autospec=True)
  @mock.patch.object(atest_utils, 'get_adb_devices', autospec=True)
  @mock.patch.object(metrics_utils, 'send_exit_event', autospec=True)
  def test_validate_exec_mode(self, _send_exit, _devs, _offline):
    """Test _validate_exec_mode."""
    _devs.return_value = ['127.0.0.1:34556']
    _offline.return_value = False
    no_install_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['JAVA_LIBRARIES'],
        install_locations=set(['device']),
    )
    host_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['host']),
    )
    device_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['device']),
    )
    both_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['host', 'device']),
    )

    # $atest <Both-support>
    parsed_args = atest_main._parse_args([])
    test_infos = [host_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos)
    self.assertFalse(parsed_args.host)

    # $atest <Both-support> with host_tests set to True
    parsed_args = atest_main._parse_args([])
    test_infos = [host_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos, host_tests=True)
    self.assertFalse(parsed_args.host)

    # $atest <Both-support> with host_tests set to False
    parsed_args = atest_main._parse_args([])
    test_infos = [host_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos, host_tests=False)
    self.assertFalse(parsed_args.host)

    # $atest <device-only> with host_tests set to False
    parsed_args = atest_main._parse_args([])
    test_infos = [device_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos, host_tests=False)
    # Make sure the host option is not set.
    self.assertFalse(parsed_args.host)

    # $atest <device-only> with host_tests set to True
    parsed_args = atest_main._parse_args([])
    test_infos = [device_test_info]
    self.assertRaises(
        SystemExit,
        atest_main._validate_exec_mode,
        parsed_args,
        test_infos,
        host_tests=True,
    )

    # $atest <Both-support>
    parsed_args = atest_main._parse_args([])
    test_infos = [both_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos)
    self.assertFalse(parsed_args.host)

    # $atest <no_install_test_info>
    parsed_args = atest_main._parse_args([])
    test_infos = [no_install_test_info]
    atest_main._validate_exec_mode(parsed_args, test_infos)
    self.assertFalse(parsed_args.host)

  @mock.patch.object(atest_utils, 'are_all_devices_offline', autospec=True)
  @mock.patch.object(atest_utils, 'has_command', autospec=True)
  @mock.patch.object(atest_utils, 'get_adb_devices', autospec=True)
  @mock.patch.object(metrics_utils, 'send_exit_event', autospec=True)
  def test_validate_exec_mode_all_devices_offline(
      self, _send_exit, _devs, _has_command, _offline
  ):
    """Test _validate_exec_mode when all devices are offline."""
    _has_command.return_value = True
    _devs.return_value = ['127.0.0.1:34556', '127.0.0.1:34557']
    _offline.return_value = True

    parsed_args = atest_main._parse_args([])
    parsed_args.build_output = atest_utils.BuildOutputMode.STREAMED
    device_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['device']),
    )
    test_infos = [device_test_info]

    atest_main._validate_exec_mode(parsed_args, test_infos)

    self.assertEqual(
        parsed_args.build_output, atest_utils.BuildOutputMode.LOGGED
    )

  @mock.patch.object(atest_utils, 'are_all_devices_offline', autospec=True)
  @mock.patch.object(atest_utils, 'get_adb_devices', autospec=True)
  @mock.patch.object(metrics_utils, 'send_exit_event', autospec=True)
  def test_validate_exec_mode_no_system_exit_with_smart_test_selection(
      self, _send_exit, _devs, _offline
  ):
    """Test _validate_exec_mode."""
    _devs.return_value = ['127.0.0.1:34556']
    _offline.return_value = False
    parsed_args = atest_main._parse_args(['--sts'])
    host_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['host']),
    )
    device_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        data={},
        module_class=['NATIVE_TESTS'],
        install_locations=set(['device']),
    )
    test_infos = [device_test_info, host_test_info]

    atest_main._validate_exec_mode(parsed_args, test_infos)

    self.assertFalse(parsed_args.host)

  def test_make_test_run_dir(self):
    """Test make_test_run_dir."""
    tmp_dir = tempfile.mkdtemp()
    constants.ATEST_RESULT_ROOT = tmp_dir

    work_dir = atest_main.make_test_run_dir()
    folder_name = os.path.basename(work_dir)
    date_time = datetime.datetime.strptime(
        '_'.join(folder_name.split('_')[0:2]), atest_main.TEST_RUN_DIR_PREFIX
    )
    reload(constants)
    self.assertIsNotNone(date_time)

  def test_has_set_sufficient_devices(self):
    """Test has_set_sufficient_devices method."""
    test_cases = [
        ('no_device_no_require', 0, None, True),
        ('equal_required_attached_devices', 2, ['serial1', 'serial2'], True),
        (
            'attached_devices_more_than_required',
            2,
            ['serial1', 'serial2', 'serial3'],
            True,
        ),
        ('not_enough_devices', 2, ['serial1'], False),
    ]

    for name, required_num, attached_devices, expected in test_cases:
      with self.subTest(name=name):
        result = atest_main.has_set_sufficient_devices(
            required_num, attached_devices
        )
        self.assertEqual(result, expected)

  def test_ravenwood_tests_is_deviceless(self):
    ravenwood_test_info = test_info.TestInfo(
        'mod',
        '',
        set(),
        compatibility_suites=[
            test_info.MODULE_COMPATIBILITY_SUITES_RAVENWOOD_TESTS
        ],
    )

    self.assertEqual(
        constants.DEVICELESS_TEST,
        ravenwood_test_info.get_supported_exec_mode(),
        'If compatibility suites contains ravenwood-tests, '
        'the test should be recognized as deviceless.',
    )


class AtestMainUnitTests(unittest.TestCase):

  def test_no_build_ravenwood_runtime_arg(self):
    """Test that --no-build-ravenwood-runtime is correctly parsed."""
    parser = arg_parser.create_atest_arg_parser()
    args = parser.parse_args(['--no-build-ravenwood-runtime'])
    self.assertTrue(args.no_build_ravenwood_runtime)

  @mock.patch.object(atest_utils, 'is_agentic_invocation', return_value=False)
  def test_performance_tests_inject_default_args(self, _mock_agent):
    non_perf_test_info = test_info.TestInfo(
        'some_module',
        'TestRunner',
        set(),
        compatibility_suites=['not-performance'],
    )
    perf_test_info = test_info.TestInfo(
        'some_module',
        'TestRunner',
        set(),
        compatibility_suites=['performance-tests'],
    )
    args_original = atest_main._parse_args([])

    test_cases = [
        (
            'does not inject default args for non-perf tests',
            non_perf_test_info,
            self.assertEqual,
        ),
        (
            'injects default args for perf tests',
            perf_test_info,
            self.assertNotEqual,
        ),
    ]

    for name, t_info, assert_func in test_cases:
      with self.subTest(name=name):
        args = atest_main._parse_args([])
        atest_main._AtestMain._inject_default_arguments_based_on_test_infos(
            [t_info], args
        )
        assert_func(args_original, args)

  @mock.patch('atest.atest_utils.print_and_log_warning')
  def test_inject_default_args_mobly_fail_fast_warning(self, mock_log_warning):
    """Tests that fail-fast with Mobly logs a warning."""
    mobly_tinfo = test_info.TestInfo('mobly_test', 'MoblyTestRunner', set())
    args = argparse.Namespace(fail_fast=True)
    atest_main._AtestMain._inject_default_arguments_based_on_test_infos(
        [mobly_tinfo], args
    )
    mock_log_warning.assert_called_once()

  @mock.patch.object(atest_utils, 'is_agentic_invocation', return_value=True)
  def test_agentic_invocation_defaults_to_fail_fast(self, _mock_agent):
    """Test that agentic invocations default to --fail-fast."""
    parsed_args = atest_main._parse_args(['test_name'])
    atest_main._AtestMain._inject_default_arguments_based_on_test_infos(
        [test_info.TestInfo('test_name', 'runner', set())], parsed_args
    )
    self.assertTrue(parsed_args.fail_fast)

  @mock.patch.object(
      atest_main._AtestMain, '_get_build_targets', return_value=None
  )
  def test_run_build_step_exits_normally_when_no_build_target(
      self, _mock_get_build_targets
  ):
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])

    self.assertIsNone(pseudo_atest_main._run_build_step())

  def test_get_build_targets_fallback(self):
    """Test _get_build_targets when fast run falls back to normal mode."""
    pseudo_atest_main = atest_main._AtestMain(argv=['--fast-run'])
    pseudo_atest_main._args = atest_main._parse_args(argv=['--fast-run'])
    # Simulate fallback by setting instance variable to False while args remains True
    pseudo_atest_main._use_fast_run = False

    mock_plan = mock.MagicMock()
    mock_plan.required_build_targets.return_value = {'normal_mode_target'}
    pseudo_atest_main._test_execution_plan = mock_plan

    targets = pseudo_atest_main._get_build_targets()

    self.assertIn('normal_mode_target', targets)
    self.assertNotIn('adb', targets)

  @mock.patch.object(atest_utils, 'build')
  @mock.patch.object(atest_utils, 'detect_unknown_targets')
  @mock.patch.object(atest_main._AtestMain, '_get_build_targets')
  def test_run_build_step_retries_on_unknown_target(
      self, mock_get_build_targets, mock_detect, mock_build
  ):
    """Test _run_build_step retries when unknown targets are detected."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._results_dir = '/tmp/results'
    pseudo_atest_main._test_infos = [
        test_info.TestInfo('mod', 'Runner', set(), test_finder='INTEGRATION')
    ]

    mock_get_build_targets.return_value = {'target1', 'target2'}

    # First build fails, second succeeds
    mock_build.side_effect = [False, True]
    mock_detect.return_value = {'target1'}

    # Mock environment and file system operations
    with mock.patch.dict('os.environ', {'ANDROID_HOST_OUT': '/tmp/host_out'}):
      with mock.patch('pathlib.Path.is_file', return_value=True):
        with mock.patch('pathlib.Path.unlink') as mock_unlink:

          exit_code = pseudo_atest_main._run_build_step()

          self.assertIsNone(exit_code)
          self.assertEqual(mock_build.call_count, 2)
          self.assertEqual(mock_unlink.call_count, 2)

  @mock.patch.object(atest_utils, 'build')
  @mock.patch.object(atest_utils, 'detect_unknown_targets')
  @mock.patch.object(atest_main._AtestMain, '_get_build_targets')
  def test_run_build_step_deletes_hostdex_jar(
      self, mock_get_build_targets, mock_detect, mock_build
  ):
    """Test _run_build_step deletes hostdex jars."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._results_dir = '/tmp/results'
    pseudo_atest_main._test_infos = [
        test_info.TestInfo('mod', 'Runner', set(), test_finder='INTEGRATION')
    ]

    mock_get_build_targets.return_value = {'target1'}
    mock_detect.return_value = {'target1'}

    with mock.patch.dict('os.environ', {'ANDROID_HOST_OUT': '/tmp/host_out'}):

      # Scenario 1: Only regular jar exists
      with fake_filesystem_unittest.Patcher() as patcher:
        mock_build.side_effect = [False, True]
        patcher.fs.create_file('/tmp/host_out/framework/target1.jar')

        pseudo_atest_main._run_build_step()

        self.assertFalse(os.path.exists('/tmp/host_out/framework/target1.jar'))

      # Scenario 2: Only hostdex jar exists
      with fake_filesystem_unittest.Patcher() as patcher:
        mock_build.side_effect = [False, True]
        patcher.fs.create_file('/tmp/host_out/framework/target1-hostdex.jar')

        pseudo_atest_main._run_build_step()

        self.assertFalse(
            os.path.exists('/tmp/host_out/framework/target1-hostdex.jar')
        )

      # Scenario 3: Both exist
      with fake_filesystem_unittest.Patcher() as patcher:
        mock_build.side_effect = [False, True]
        patcher.fs.create_file('/tmp/host_out/framework/target1.jar')
        patcher.fs.create_file('/tmp/host_out/framework/target1-hostdex.jar')

        pseudo_atest_main._run_build_step()

        self.assertFalse(os.path.exists('/tmp/host_out/framework/target1.jar'))
        self.assertFalse(
            os.path.exists('/tmp/host_out/framework/target1-hostdex.jar')
        )

  @mock.patch('atest.instrumentation_test_fast_run.execute')
  def test__run_fast_instrumentation_tests(self, mock_execute):
    """Test _run_fast_instrumentation_tests method."""
    mock_execute.return_value = 0
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._test_infos = ['test_info1']
    pseudo_atest_main._steps = mock.Mock(install=True)

    exit_code = pseudo_atest_main._run_fast_instrumentation_tests()

    mock_execute.assert_called_once_with(['test_info1'], True)
    self.assertEqual(exit_code, 0)

  @mock.patch(
      'atest.instrumentation_test_fast_run.partition_test_infos_by_fast_run_support'
  )
  @mock.patch(
      'atest.instrumentation_test_fast_run.is_instrumentation_fast_run_supported'
  )
  @mock.patch.object(atest_main._AtestMain, '_run_fast_instrumentation_tests')
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=False
  )
  @mock.patch.object(
      atest_main._AtestMain, '_run_build_step', return_value=None
  )
  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_run_all_steps_fast_run_supported(
      self,
      mock_metrics,
      _mock_run_build,
      _mock_early_check,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      mock_run_fast,
      mock_is_supported,
      mock_partition,
  ):
    """Test _run_all_steps with fast_run enabled and supported tests."""
    mock_is_supported.return_value = True
    mock_run_fast.return_value = 0
    mock_partition.return_value = ([mock.Mock(test_name='test1')], [])

    atest = atest_main._AtestMain(['atest', '--fast-run'])
    atest._args = atest_main._parse_args(argv=['--fast-run'])
    atest._test_infos = [mock.Mock(test_name='test1')]
    atest._steps = mock.Mock(build=True)

    exit_code = atest._run_all_steps()

    mock_run_fast.assert_called_once()
    self.assertEqual(exit_code, 0)
    mock_metrics.assert_called_with(
        detect_type=DetectType.FAST_RUN_SUPPORT_STAT,
        result=FastRunSupportStat.SUPPORTED_AND_REQUESTED,
    )

  @mock.patch(
      'atest.instrumentation_test_fast_run.is_instrumentation_fast_run_supported'
  )
  @mock.patch.object(atest_main._AtestMain, '_run_fast_instrumentation_tests')
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=False
  )
  @mock.patch.object(
      atest_main._AtestMain, '_run_test_step', return_value=ExitCode.SUCCESS
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_acloud_status', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_device_if_requested')
  @mock.patch.object(
      atest_main._AtestMain, '_run_build_step', return_value=None
  )
  @mock.patch('logging.warning')
  def test_run_all_steps_fast_run_not_supported(
      self,
      mock_log_warning,
      _mock_run_build,
      _mock_update_device,
      _mock_check_acloud,
      _mock_run_test,
      _mock_early_check,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      mock_run_fast,
      mock_is_supported,
  ):
    """Test _run_all_steps with fast_run enabled and unsupported tests."""
    mock_is_supported.return_value = False

    atest = atest_main._AtestMain(['atest', '--fast-run'])
    atest._args = atest_main._parse_args(argv=['--fast-run'])
    atest._test_infos = [mock.Mock(test_name='test1')]
    atest._steps = mock.Mock(build=True)

    exit_code = atest._run_all_steps()

    mock_run_fast.assert_not_called()
    mock_log_warning.assert_called_once()
    _mock_run_test.assert_called_once()
    self.assertEqual(exit_code, ExitCode.SUCCESS)

  @mock.patch(
      'atest.instrumentation_test_fast_run.is_instrumentation_fast_run_supported'
  )
  @mock.patch.object(
      rollout_control.fast_run_banner_display, 'is_enabled', return_value=True
  )
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=False
  )
  def test_run_all_steps_banner_displayed(
      self,
      _mock_early_check,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      _mock_banner_enabled,
      mock_is_supported,
  ):
    """Test _run_all_steps with banner displayed."""
    mock_is_supported.return_value = True

    atest = atest_main._AtestMain(['atest'])
    atest._args = atest_main._parse_args(argv=[])
    atest._test_infos = [mock.Mock(test_name='test1')]
    atest._banner_printer = mock.Mock()
    atest._steps = mock.Mock(build=False)
    atest._test_execution_plan = mock.Mock()
    atest._test_execution_plan.requires_device_update.return_value = False

    atest._run_all_steps()

    atest._banner_printer.register.assert_called_once()
    mock_is_supported.assert_called_once()

  @mock.patch(
      'atest.instrumentation_test_fast_run.is_instrumentation_fast_run_supported'
  )
  @mock.patch.object(
      rollout_control.fast_run_banner_display, 'is_enabled', return_value=False
  )
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=False
  )
  def test_run_all_steps_banner_not_displayed(
      self,
      _mock_early_check,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      _mock_banner_enabled,
      mock_is_supported,
  ):
    """Test _run_all_steps with banner not displayed."""
    mock_is_supported.return_value = True

    atest = atest_main._AtestMain(['atest'])
    atest._args = atest_main._parse_args(argv=[])
    atest._test_infos = [mock.Mock(test_name='test1')]
    atest._banner_printer = mock.Mock()
    atest._steps = mock.Mock(build=False)
    atest._test_execution_plan = mock.Mock()
    atest._test_execution_plan.requires_device_update.return_value = False

    atest._run_all_steps()

    atest._banner_printer.register.assert_not_called()
    mock_is_supported.assert_not_called()

  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_smart_test_selection_and_test_refs_specified(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env
  ):
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(
        argv=['--sts', 'SomeTestModule']
    )

    self.assertEqual(
        pseudo_atest_main._check_envs_and_args(),
        ExitCode.INPUT_TEST_REFERENCE_ERROR,
    )

  @mock.patch(
      'subprocess.run',
      return_value=subprocess.CompletedProcess(args=[], returncode=1),
  )
  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_smart_test_selection_not_under_a_repo(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env, _mock_run
  ):
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=['--sts'])

    self.assertEqual(
        pseudo_atest_main._check_envs_and_args(),
        ExitCode.OUTSIDE_REPO,
    )

  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_cross_branch_args_valid_with_bid(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env
  ):
    """Tests cross-branch args are valid with build target and bid."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(
        argv=[
            '--test_build_target',
            'test_suites_arm64',
            '--test_build_id',
            '123456',
        ]
    )

    self.assertIsNone(pseudo_atest_main._check_envs_and_args())

  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_cross_branch_args_valid_with_branch(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env
  ):
    """Tests cross-branch args are valid with build target and branch."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(
        argv=[
            '--test_build_target',
            'test_suites_arm64',
            '--test_branch',
            'git_main',
        ]
    )

    self.assertIsNone(pseudo_atest_main._check_envs_and_args())

  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_cross_branch_args_no_target(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env
  ):
    """Tests cross-branch args are invalid without build target."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(
        argv=[
            '--test_build_id',
            '123456',
            '--test_branch',
            'git_main',
        ]
    )

    self.assertEqual(
        pseudo_atest_main._check_envs_and_args(),
        ExitCode.INVALID_CROSS_BRANCH_ARGS,
    )

  @mock.patch.object(
      atest_main, '_missing_environment_variables', return_value=False
  )
  @mock.patch('os.getenv', return_value='/tmp/my_android_build_root')
  @mock.patch('os.getcwd', return_value='/tmp/my_android_build_root/tools')
  def test_check_envs_and_args_cross_branch_args_no_bid_branch(
      self, _mock_getcwd, _mock_getenv, _mock_missing_env
  ):
    """Tests cross-branch args are invalid without branch and bid."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(
        argv=['--test_build_target', 'test_suites_arm64']
    )

    self.assertEqual(
        pseudo_atest_main._check_envs_and_args(),
        ExitCode.INVALID_CROSS_BRANCH_ARGS,
    )

  @mock.patch.object(
      rollout_control.auto_rebuild_module_info,
      'is_enabled',
      return_value=True,
      autospec=True,
  )
  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  @mock.patch.object(atest_main._AtestMain, '_get_test_infos')
  @mock.patch.object(atest_main._AtestMain, '_start_indexing_if_required')
  @mock.patch.object(
      atest_main._AtestMain, '_inject_default_arguments_based_on_test_infos'
  )
  @mock.patch.object(atest_main, 'get_device_count_config', return_value=0)
  @mock.patch.object(atest_main._TestExecutionPlan, 'create')
  def test_load_test_info_and_execution_plan_test_not_found_auto_rebuilt_not_triggered(
      self,
      _mock_create,
      _mock_device,
      _mock_inject,
      _mock_indexing,
      _mock_get_test_infos,
      mock_metrics,
      _mock_is_enabled,
  ):
    """Tests when test is not found and auto rebuild is not triggered."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._module_info_rebuild_required = True
    pseudo_atest_main._results_dir = ''
    pseudo_atest_main._mod_info = None

    _mock_get_test_infos.return_value = ([], 0)

    pseudo_atest_main._load_test_info_and_execution_plan()

    mock_metrics.assert_called_with(
        detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
        result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_NOT_TRIGGERED,
    )

  @mock.patch.object(
      rollout_control.auto_rebuild_module_info,
      'is_enabled',
      return_value=True,
      autospec=True,
  )
  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  @mock.patch.object(atest_main._AtestMain, '_get_test_infos')
  @mock.patch.object(atest_main._AtestMain, '_start_indexing_if_required')
  @mock.patch.object(
      atest_main._AtestMain, '_inject_default_arguments_based_on_test_infos'
  )
  @mock.patch.object(atest_main, 'get_device_count_config', return_value=0)
  @mock.patch.object(atest_main._TestExecutionPlan, 'create')
  def test_load_test_info_and_execution_plan_test_not_found_auto_rebuilt_triggered(
      self,
      _mock_create,
      _mock_device,
      _mock_inject,
      _mock_indexing,
      _mock_get_test_infos,
      mock_metrics,
      _mock_is_enabled,
  ):
    """Tests when test is not found and auto rebuild is triggered, but user interrupts."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._module_info_rebuild_required = False
    pseudo_atest_main._results_dir = ''
    pseudo_atest_main._mod_info = None

    _mock_get_test_infos.side_effect = [([], 0), KeyboardInterrupt()]

    with self.assertRaises(KeyboardInterrupt):
      pseudo_atest_main._load_test_info_and_execution_plan()

    mock_metrics.assert_called_once_with(
        detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
        result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED,
    )

  @mock.patch.object(
      rollout_control.auto_rebuild_module_info,
      'is_enabled',
      return_value=True,
      autospec=True,
  )
  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  @mock.patch.object(atest_main._AtestMain, '_get_test_infos')
  @mock.patch.object(atest_main._AtestMain, '_start_indexing_if_required')
  @mock.patch.object(
      atest_main._AtestMain, '_inject_default_arguments_based_on_test_infos'
  )
  @mock.patch.object(atest_main, 'get_device_count_config', return_value=0)
  @mock.patch.object(atest_main._TestExecutionPlan, 'create')
  def test_load_test_info_and_execution_plan_test_not_found_auto_rebuilt_triggered_and_test_found(
      self,
      _mock_create,
      _mock_device,
      _mock_inject,
      _mock_indexing,
      _mock_get_test_infos,
      mock_metrics,
      _mock_is_enabled,
  ):
    """Tests when test is not found, auto rebuild is triggered, and retry finds it."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._module_info_rebuild_required = False
    pseudo_atest_main._results_dir = ''
    pseudo_atest_main._mod_info = None

    _mock_get_test_infos.side_effect = [([], 0), (['fake_test_info'], 0)]

    pseudo_atest_main._load_test_info_and_execution_plan()

    mock_metrics.assert_has_calls(
        [
            mock.call(
                detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
                result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED,
            ),
            mock.call(
                detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
                result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED_AND_TEST_FOUND,
            ),
        ],
        any_order=False,
    )

  @mock.patch.object(
      rollout_control.auto_rebuild_module_info,
      'is_enabled',
      return_value=True,
      autospec=True,
  )
  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  @mock.patch.object(atest_main._AtestMain, '_get_test_infos')
  @mock.patch.object(atest_main._AtestMain, '_start_indexing_if_required')
  @mock.patch.object(
      atest_main._AtestMain, '_inject_default_arguments_based_on_test_infos'
  )
  @mock.patch.object(atest_main, 'get_device_count_config', return_value=0)
  @mock.patch.object(atest_main._TestExecutionPlan, 'create')
  def test_load_test_info_and_execution_plan_test_not_found_auto_rebuilt_triggered_still_test_not_found(
      self,
      _mock_create,
      _mock_device,
      _mock_inject,
      _mock_indexing,
      _mock_get_test_infos,
      mock_metrics,
      _mock_is_enabled,
  ):
    """Tests when test is not found, auto rebuild is triggered, and retry still doesn't find it."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._module_info_rebuild_required = False
    pseudo_atest_main._results_dir = ''
    pseudo_atest_main._mod_info = None

    _mock_get_test_infos.return_value = ([], 0)

    pseudo_atest_main._load_test_info_and_execution_plan()

    mock_metrics.assert_has_calls(
        [
            mock.call(
                detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
                result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED,
            ),
            mock.call(
                detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
                result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED_STILL_TEST_NOT_FOUND,
            ),
        ],
        any_order=False,
    )

  @mock.patch.object(
      rollout_control.auto_rebuild_module_info,
      'is_enabled',
      return_value=True,
      autospec=True,
  )
  @mock.patch.object(atest_main._AtestMain, '_get_test_infos')
  @mock.patch.object(atest_main._AtestMain, '_start_indexing_if_required')
  @mock.patch.object(
      atest_main._AtestMain, '_inject_default_arguments_based_on_test_infos'
  )
  @mock.patch.object(atest_main, 'get_device_count_config', return_value=0)
  @mock.patch.object(atest_main._TestExecutionPlan, 'create')
  def test_load_test_info_auto_rebuild_forces_logged_build_output(
      self,
      _mock_create,
      _mock_device,
      _mock_inject,
      _mock_indexing,
      _mock_get_test_infos,
      _mock_is_enabled,
  ):
    """Tests that auto rebuild retry forces LOGGED build output and restores original."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._args.build_output = atest_utils.BuildOutputMode.STREAMED
    pseudo_atest_main._module_info_rebuild_required = False
    pseudo_atest_main._results_dir = ''
    pseudo_atest_main._mod_info = None

    captured_build_output_during_retry = []

    def side_effect_get_test_infos(indexing_thread, force_build=False):
      if force_build:
        captured_build_output_during_retry.append(
            pseudo_atest_main._args.build_output
        )
        return (['fake_test_info'], 0)
      return ([], 0)

    _mock_get_test_infos.side_effect = side_effect_get_test_infos

    pseudo_atest_main._load_test_info_and_execution_plan()

    self.assertEqual(
        captured_build_output_during_retry,
        [atest_utils.BuildOutputMode.LOGGED],
    )
    self.assertEqual(
        pseudo_atest_main._args.build_output,
        atest_utils.BuildOutputMode.STREAMED,
    )

  @mock.patch('os.kill')
  @mock.patch('os.getppid', return_value=1234)
  @mock.patch('atest.early_device_check.perform_early_device_check')
  def test_async_early_device_check_success(
      self, mock_perform, _mock_getppid, mock_kill
  ):
    """Tests that async check does not signal when successful."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = mock.Mock()
    pseudo_atest_main._steps = atest_main.Steps(
        build=True, install=True, test=True
    )
    mock_queue = mock.MagicMock()
    mock_perform.return_value = True

    pseudo_atest_main._async_early_device_check(mock_queue)

    mock_queue.put.assert_called_once_with(True)
    mock_kill.assert_not_called()

  @mock.patch('os.kill')
  @mock.patch('os.getppid', return_value=1234)
  @mock.patch('atest.early_device_check.perform_early_device_check')
  def test_async_early_device_check_failure(
      self, mock_perform, _mock_getppid, mock_kill
  ):
    """Tests that async check signals main process when failing."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = mock.Mock()
    pseudo_atest_main._steps = atest_main.Steps(
        build=True, install=True, test=True
    )
    mock_queue = mock.MagicMock()
    mock_perform.return_value = ExitCode.DEVICE_NOT_FOUND

    pseudo_atest_main._async_early_device_check(mock_queue)

    mock_queue.put.assert_called_once_with(ExitCode.DEVICE_NOT_FOUND)
    mock_kill.assert_called_once_with(1234, signal.SIGINT)

  @mock.patch('os.kill')
  @mock.patch('os.getppid', return_value=1234)
  @mock.patch('atest.early_device_check.perform_early_device_check')
  def test_async_early_device_check_system_exit(
      self, mock_perform, _mock_getppid, mock_kill
  ):
    """Tests that async check signals main process when raising SystemExit."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = mock.Mock()
    pseudo_atest_main._steps = atest_main.Steps(
        build=True, install=True, test=True
    )
    mock_queue = mock.MagicMock()
    mock_perform.side_effect = SystemExit(ExitCode.DEVICE_NOT_FOUND)

    pseudo_atest_main._async_early_device_check(mock_queue)

    mock_queue.put.assert_called_once_with(ExitCode.DEVICE_NOT_FOUND)
    mock_kill.assert_called_once_with(1234, signal.SIGINT)

  @mock.patch('os.kill')
  @mock.patch('os.getppid', return_value=1234)
  @mock.patch('atest.early_device_check.perform_early_device_check')
  def test_async_early_device_check_eof_error(
      self, mock_perform, _mock_getppid, mock_kill
  ):
    """Tests that async check fails silently when raising EOFError."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = mock.Mock()
    pseudo_atest_main._steps = atest_main.Steps(
        build=True, install=True, test=True
    )
    mock_queue = mock.MagicMock()
    mock_perform.side_effect = EOFError()

    pseudo_atest_main._async_early_device_check(mock_queue)

    mock_queue.put.assert_not_called()
    mock_kill.assert_not_called()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch('atest.atest_utils.run_multi_proc')
  @mock.patch('multiprocessing.Queue')
  @mock.patch.object(
      atest_main._AtestMain, '_load_test_info_and_execution_plan'
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  def test_run_all_steps_async_device_check_interrupts(
      self,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      mock_load_test_info,
      mock_queue,
      _mock_run_multi_proc,
      _mock_is_enabled,
  ):
    """Test early device check failure returns exit code quietly without stack trace."""
    mock_queue_instance = mock.MagicMock()
    mock_queue_instance.get.return_value = ExitCode.DEVICE_NOT_FOUND
    mock_queue.return_value = mock_queue_instance

    mock_load_test_info.side_effect = KeyboardInterrupt()

    atest = atest_main._AtestMain(['atest', 'hello_world_test'])
    atest._args = mock.MagicMock()
    atest._steps = mock.MagicMock()

    exit_code = atest._run_all_steps()

    self.assertEqual(exit_code, ExitCode.DEVICE_NOT_FOUND)

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch('atest.atest_utils.run_multi_proc')
  @mock.patch('multiprocessing.Queue')
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  def test_run_all_steps_async_device_check_fast_failure(
      self,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      mock_queue_cls,
      mock_run_multi_proc,
      _mock_is_enabled,
  ):
    """Tests that main process returns fast if queue has item before exception."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._steps = atest_main.parse_steps(pseudo_atest_main._args)

    mock_queue = mock.MagicMock()
    mock_queue_cls.return_value = mock_queue
    mock_queue.empty.side_effect = [False, True]
    mock_queue.get_nowait.return_value = ExitCode.DEVICE_NOT_FOUND

    mock_proc = mock.MagicMock()
    mock_proc.is_alive.return_value = False
    mock_run_multi_proc.return_value = mock_proc

    exit_code = pseudo_atest_main._run_all_steps()

    self.assertEqual(exit_code, ExitCode.DEVICE_NOT_FOUND)
    mock_proc.terminate.assert_not_called()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch('atest.atest_utils.run_multi_proc')
  @mock.patch('multiprocessing.Queue')
  @mock.patch.object(
      atest_main._AtestMain, '_load_test_info_and_execution_plan'
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  def test_run_all_steps_user_keyboard_interrupt(
      self,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      mock_load_test_info,
      mock_queue,
      _mock_run_multi_proc,
      _mock_is_enabled,
  ):
    """Test user KeyboardInterrupt is properly raised and not swallowed."""
    mock_queue_instance = mock.MagicMock()
    mock_queue_instance.get.side_effect = queue.Empty
    mock_queue.return_value = mock_queue_instance

    mock_load_test_info.side_effect = KeyboardInterrupt()

    atest = atest_main._AtestMain(['atest', 'hello_world_test'])
    atest._args = mock.MagicMock()
    atest._steps = mock.MagicMock()

    with self.assertRaises(KeyboardInterrupt):
      atest._run_all_steps()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch('atest.atest_utils.run_multi_proc')
  @mock.patch('multiprocessing.Queue')
  @mock.patch.object(
      atest_main._AtestMain,
      '_load_test_info_and_execution_plan',
      return_value=None,
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_envs_and_args', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_build_env')
  @mock.patch.object(atest_main._AtestMain, '_send_start_event')
  @mock.patch.object(
      atest_main._AtestMain, '_handle_special_commands', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_start_acloud_if_requested')
  @mock.patch.object(
      atest_main._AtestMain, '_run_build_step', return_value=None
  )
  @mock.patch.object(
      atest_main._AtestMain, '_check_acloud_status', return_value=None
  )
  @mock.patch.object(atest_main._AtestMain, '_update_device_if_requested')
  @mock.patch.object(
      atest_main._AtestMain, '_run_test_step', return_value=ExitCode.SUCCESS
  )
  def test_run_all_steps_async_device_check_success_terminates_proc(
      self,
      _mock_run_test,
      _mock_update_device,
      _mock_check_acloud,
      _mock_run_build,
      _mock_start_acloud,
      _mock_handle_special,
      _mock_send_start,
      _mock_update_build,
      _mock_check_envs,
      _mock_load_test_info,
      mock_queue_cls,
      mock_run_multi_proc,
      _mock_is_enabled,
  ):
    """Tests successful run where async check is still alive and gets terminated."""
    pseudo_atest_main = atest_main._AtestMain(argv=[])
    pseudo_atest_main._args = atest_main._parse_args(argv=[])
    pseudo_atest_main._steps = atest_main.parse_steps(pseudo_atest_main._args)

    mock_queue = mock.MagicMock()
    mock_queue_cls.return_value = mock_queue
    mock_queue.empty.return_value = True

    mock_proc = mock.MagicMock()
    mock_proc.is_alive.return_value = True
    mock_run_multi_proc.return_value = mock_proc

    exit_code = pseudo_atest_main._run_all_steps()

    self.assertEqual(exit_code, ExitCode.SUCCESS)
    mock_proc.terminate.assert_called_once()

  @mock.patch('atest.atest_utils.get_cache_root')
  @mock.patch('os.getenv')
  def test_get_last_launch_target_no_cache_root(
      self, _mock_getenv, mock_get_cache_root
  ):
    """Test _get_last_launch_target when cache root is missing."""
    mock_get_cache_root.return_value = ''

    last_launch_target, changed, unchanged = (
        atest_main._get_last_launch_target()
    )
    self.assertFalse(changed)
    self.assertFalse(unchanged)
    self.assertEqual(last_launch_target, '')

  @mock.patch('atest.atest_utils.get_cache_root')
  def test_get_last_launch_target_missing_env(self, mock_get_cache_root):
    """Test _get_last_launch_target when TARGET_PRODUCT or TARGET_BUILD_VARIANT is missing."""
    mock_get_cache_root.return_value = '/tmp/cache'
    with mock.patch.dict('os.environ', {}, clear=True):
      last_launch_target, changed, unchanged = (
          atest_main._get_last_launch_target()
      )
      self.assertFalse(changed)
      self.assertFalse(unchanged)
      self.assertEqual(last_launch_target, '')

  @mock.patch('os.path.exists')
  @mock.patch('atest.atest_utils.get_cache_root')
  @mock.patch('os.getenv')
  def test_get_last_launch_target_file_not_exists(
      self, mock_getenv, mock_get_cache_root, mock_exists
  ):
    """Test _get_last_launch_target when target file does not exist."""
    mock_get_cache_root.return_value = '/tmp/cache'
    mock_getenv.side_effect = (
        lambda key: 'target' if key == 'TARGET_PRODUCT' else 'variant'
    )
    mock_exists.return_value = False

    last_launch_target, changed, unchanged = (
        atest_main._get_last_launch_target()
    )
    self.assertFalse(changed)
    self.assertFalse(unchanged)
    self.assertEqual(last_launch_target, '')

  @mock.patch('pathlib.Path.read_text')
  @mock.patch('os.path.exists')
  @mock.patch('atest.atest_utils.get_cache_root')
  @mock.patch('os.getenv')
  def test_get_last_launch_target_matches(
      self, mock_getenv, mock_get_cache_root, mock_exists, mock_read_text
  ):
    """Test _get_last_launch_target when target matches."""
    mock_get_cache_root.return_value = '/tmp/cache'
    mock_getenv.side_effect = (
        lambda key: 'target' if key == 'TARGET_PRODUCT' else 'variant'
    )
    mock_exists.return_value = True
    mock_read_text.return_value = 'target-variant'

    last_launch_target, changed, unchanged = (
        atest_main._get_last_launch_target()
    )
    self.assertFalse(changed)
    self.assertTrue(unchanged)
    self.assertEqual(last_launch_target, 'target-variant')

  @mock.patch('pathlib.Path.read_text')
  @mock.patch('os.path.exists')
  @mock.patch('atest.atest_utils.get_cache_root')
  @mock.patch('os.getenv')
  def test_get_last_launch_target_does_not_match(
      self, mock_getenv, mock_get_cache_root, mock_exists, mock_read_text
  ):
    """Test _get_last_launch_target when target does not match."""
    mock_get_cache_root.return_value = '/tmp/cache'
    mock_getenv.side_effect = (
        lambda key: 'target' if key == 'TARGET_PRODUCT' else 'variant'
    )
    mock_exists.return_value = True
    mock_read_text.return_value = 'old-target'

    last_launch_target, changed, unchanged = (
        atest_main._get_last_launch_target()
    )
    self.assertTrue(changed)
    self.assertFalse(unchanged)
    self.assertEqual(last_launch_target, 'old-target')

  @mock.patch('atest.atest_utils.get_cache_root')
  def test_save_launch_target_info_no_cache_root(self, mock_get_cache_root):
    """Test _save_launch_target_info when cache root is missing."""
    mock_get_cache_root.return_value = ''

    # Should not raise error
    atest_main._save_launch_target_info()

  @mock.patch('os.makedirs')
  @mock.patch('atest.atest_utils.get_cache_root')
  def test_save_launch_target_info_missing_env(
      self, mock_get_cache_root, mock_makedirs
  ):
    """Test _save_launch_target_info when TARGET_PRODUCT or TARGET_BUILD_VARIANT is missing."""
    mock_get_cache_root.return_value = '/tmp/cache'
    with mock.patch.dict('os.environ', {}, clear=True):
      atest_main._save_launch_target_info()
      mock_makedirs.assert_not_called()

  @mock.patch('pathlib.Path.write_text')
  @mock.patch('os.makedirs')
  @mock.patch('atest.atest_utils.get_cache_root')
  @mock.patch('os.getenv')
  def test_save_launch_target_info_saves(
      self, mock_getenv, mock_get_cache_root, mock_makedirs, mock_write_text
  ):
    """Test _save_launch_target_info saves correct data."""
    mock_get_cache_root.return_value = '/tmp/cache'
    mock_getenv.side_effect = (
        lambda key: 'target' if key == 'TARGET_PRODUCT' else 'variant'
    )

    atest_main._save_launch_target_info()

    mock_makedirs.assert_called_once_with('/tmp/cache', exist_ok=True)
    mock_write_text.assert_called_once_with('target-variant')


# pylint: disable=missing-function-docstring
class AtestUnittestFixture(fake_filesystem_unittest.TestCase):
  """Fixture for ModuleInfo tests."""

  def setUp(self):
    self.setUpPyfakefs()

  # pylint: disable=protected-access
  def create_empty_module_info(self):
    fake_module_info_path = '/tmp/module-info.json'
    self.fs.create_file(fake_module_info_path, contents='{}')
    return module_info.load_from_file(module_file=fake_module_info_path)

  def create_module_info(self, modules=None):
    mod_info = self.create_empty_module_info()
    if modules is None:
      modules = []

    for m in modules:
      mod_info.name_to_module_info[m['module_name']] = m

    return mod_info

  def create_test_info(
      self,
      test_name='hello_world_test',
      test_runner='AtestTradefedRunner',
      build_targets=None,
  ):
    """Create a test_info.TestInfo object."""
    if build_targets is None:
      build_targets = set()
    return test_info.TestInfo(test_name, test_runner, build_targets)


class HasValidTestMappingArgsTest(unittest.TestCase):
  """Test _has_valid_test_mapping_args metric event sending."""

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_has_valid_test_mapping_args_metric_event_sending(self, mock_event):
    """Test _has_valid_test_mapping_args metric event sending."""
    test_cases = [
        ('no_tests', [], 1),
        ('with_tests', ['test1'], 0),
    ]

    expected_detect_type = DetectType.IS_TEST_MAPPING
    for name, test_args, expected_result in test_cases:
      with self.subTest(name=name):
        # Arrange
        args = arg_parser.create_atest_arg_parser().parse_args(test_args)

        # Act
        atest_main._has_valid_test_mapping_args(args)

        # Assert
        mock_event.assert_called_once_with(
            detect_type=expected_detect_type, result=expected_result
        )
        # Reset mock for the next subtest
        mock_event.reset_mock()


class UploadStateReporterTest(fake_filesystem_unittest.TestCase):
  """Unit tests for _update_reporter_from_upload_state and related CL 4 logic."""

  def setUp(self):
    super().setUp()
    self.setUpPyfakefs()
    self.results_dir = pathlib.Path('/tmp/test_results_dir')
    self.results_dir.mkdir(parents=True, exist_ok=True)

  def test_update_reporter_from_upload_state_populates_reporter_url(self):
    """Test that _update_reporter_from_upload_state sets test_result_link and is_background_upload."""
    state_file = self.results_dir / 'atest_upload_state.json'
    state_file.write_text(
        json.dumps({'ants_url': 'http://ab/inv-12345'}), encoding='utf-8'
    )
    reporter = mock.MagicMock()
    reporter.test_result_link = None
    reporter.is_background_upload = False

    atest_main._update_reporter_from_upload_state(
        str(self.results_dir), reporter
    )

    self.assertEqual(reporter.test_result_link, 'http://ab/inv-12345')
    self.assertTrue(reporter.is_background_upload)

  def test_update_reporter_from_upload_state_noop_on_missing_file(self):
    """Test that _update_reporter_from_upload_state does nothing if state file is absent."""
    reporter = mock.MagicMock()
    reporter.test_result_link = None
    reporter.is_background_upload = False

    atest_main._update_reporter_from_upload_state(
        str(self.results_dir), reporter
    )

    self.assertIsNone(reporter.test_result_link)
    self.assertFalse(reporter.is_background_upload)

  def test_update_reporter_from_upload_state_noop_on_none_results_dir(self):
    """Test that _update_reporter_from_upload_state does nothing if results_dir is None."""
    reporter = mock.MagicMock()
    atest_main._update_reporter_from_upload_state(None, reporter)
    self.assertFalse(reporter.called)

  def test_execution_plan_initializes_results_dir(self):
    """Test that _TestExecutionPlan subclasses initialize results_dir properly."""
    tm_plan = atest_main._TestMappingExecutionPlan(
        args=atest_configs.GLOBAL_ARGS,
        extra_args={},
        test_infos=[],
        test_type_to_invocations={},
    )
    self.assertIsNone(tm_plan.results_dir)

    mod_plan = atest_main._TestModuleExecutionPlan(
        args=atest_configs.GLOBAL_ARGS,
        extra_args={},
        test_infos=[],
        test_runner_invocations=[],
    )
    self.assertIsNone(mod_plan.results_dir)

    plan_with_dir = atest_main._TestModuleExecutionPlan(
        args=atest_configs.GLOBAL_ARGS,
        extra_args={},
        test_infos=[],
        test_runner_invocations=[],
        results_dir=str(self.results_dir),
    )
    self.assertEqual(plan_with_dir.results_dir, str(self.results_dir))


if __name__ == '__main__':
  unittest.main()
