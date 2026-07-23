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

"""Unit tests for instrumentation_test_fast_run.py."""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from atest import constants
from atest import instrumentation_test_fast_run
from atest.test_finders import test_info


class InstrumentationTestFastRunTests(unittest.TestCase):
  """Tests for instrumentation_test_fast_run.py."""

  @mock.patch('os.path.exists')
  @mock.patch('subprocess.run')
  def test_from_apk(self, mock_run, mock_exists):
    """Test from_apk class method."""
    mock_exists.return_value = True

    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="androidx.test.runner.AndroidJUnitRunner"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )

    runner = instrumentation_test_fast_run._get_instrumentation_runner_from_apk(
        '/path/to/apk'
    )

    self.assertIsNotNone(runner)
    self.assertEqual(runner.target_package, 'com.example.android.test')
    self.assertEqual(
        runner.test_runner, 'androidx.test.runner.AndroidJUnitRunner'
    )

  def test_from_apk_file_not_exist(self):
    """Test from_apk when file does not exist."""
    with mock.patch('os.path.exists', return_value=False):
      runner = (
          instrumentation_test_fast_run._get_instrumentation_runner_from_apk(
              '/non/existent/apk'
          )
      )
      self.assertIsNone(runner)

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_from_apk_aapt_fail(self, mock_run, _):
    """Test from_apk when aapt fails."""
    mock_run.side_effect = subprocess.CalledProcessError(1, 'aapt')
    runner = instrumentation_test_fast_run._get_instrumentation_runner_from_apk(
        '/path/to/apk'
    )
    self.assertIsNone(runner)

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_from_apk_not_runner(self, mock_run, mock_exists):
    """Test from_apk when runner name does not contain 'Runner'."""
    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="android.testing.TestableInstrumentation"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )

    runner = instrumentation_test_fast_run._get_instrumentation_runner_from_apk(
        '/path/to/apk'
    )

    self.assertIsNotNone(runner)

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_is_instrumentation_fast_run_supported(self, mock_run, _):
    """Test is_instrumentation_fast_run_supported function."""
    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="androidx.test.runner.AndroidJUnitRunner"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['true']
    }

    with mock.patch('os.environ.get', return_value='/path/to/out'), mock.patch(
        'atest.instrumentation_test_fast_run._get_primary_abi',
        return_value='arm64-v8a',
    ):
      t_info = test_info.TestInfo(
          test_name='my_test_module',
          test_runner='runner',
          build_targets=set(),
          test_finder='MODULE',
      )
      self.assertTrue(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_is_instrumentation_fast_run_supported_no_runner_keyword(
      self, mock_run, _
  ):
    """Test is_instrumentation_fast_run_supported function."""
    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="android.test.TestableInstrumentation"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['true']
    }

    with mock.patch('os.environ.get', return_value='/path/to/out'), mock.patch(
        'atest.instrumentation_test_fast_run._get_primary_abi',
        return_value='arm64-v8a',
    ):
      t_info = test_info.TestInfo(
          test_name='my_test_module',
          test_runner='runner',
          build_targets=set(),
          test_finder='MODULE',
      )
      self.assertTrue(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_is_instrumentation_fast_run_supported_false(self, mock_run, _):
    """Test is_instrumentation_fast_run_supported function when not supported."""
    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['true']
    }

    with mock.patch('os.environ.get', return_value='/path/to/out'), mock.patch(
        'atest.instrumentation_test_fast_run._get_primary_abi',
        return_value='arm64-v8a',
    ):
      t_info = test_info.TestInfo(
          test_name='my_test_module',
          test_runner='runner',
          build_targets=set(),
          test_finder='MODULE',
      )
      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_no_mod_info(self):
    """Test when module info is not found."""
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = None
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    self.assertFalse(
        instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
            t_info, mock_mod_info
        )
    )

  def test_is_instrumentation_fast_run_supported_no_auto_config(self):
    """Test when auto test config is missing."""
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {}
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    self.assertFalse(
        instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
            t_info, mock_mod_info
        )
    )

  def test_is_instrumentation_fast_run_supported_auto_config_false(self):
    """Test when auto test config is false."""
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['false']
    }
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    self.assertFalse(
        instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
            t_info, mock_mod_info
        )
    )

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_is_instrumentation_fast_run_supported_auto_config_bool_true(
      self, mock_run, _
  ):
    """Test when auto test config is boolean True."""
    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="androidx.test.runner.AndroidJUnitRunner"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: [True]
    }

    with mock.patch('os.environ.get', return_value='/path/to/out'), mock.patch(
        'atest.instrumentation_test_fast_run._get_primary_abi',
        return_value='arm64-v8a',
    ):
      t_info = test_info.TestInfo(
          test_name='my_test_module',
          test_runner='runner',
          build_targets=set(),
          test_finder='MODULE',
      )
      self.assertTrue(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  @mock.patch(
      'atest.instrumentation_test_fast_run.is_instrumentation_fast_run_supported',
      autospec=True,
  )
  def test_partition_test_infos_by_fast_run_support_correctly_categorized(
      self, mock_supported
  ):
    module_supported = {
        'module_a': True,
        'module_b': True,
    }
    mock_supported.side_effect = lambda t_info, *_: module_supported.get(
        t_info.test_name, False
    )
    test_info_a = test_info.TestInfo(
        test_name='module_a',
        test_runner='runner_a',
        build_targets={'target_a'},
    )
    test_info_b = test_info.TestInfo(
        test_name='module_b',
        test_runner='runner_b',
        build_targets={'target_b'},
    )
    test_info_c = test_info.TestInfo(
        test_name='module_c',
        test_runner='runner_c',
        build_targets={'target_c'},
    )
    test_infos = [test_info_b, test_info_c, test_info_a]
    expected_supported_infos = [test_info_b, test_info_a]
    expected_unsupported_infos = [test_info_c]

    supported_infos, unsupported_infos = (
        instrumentation_test_fast_run.partition_test_infos_by_fast_run_support(
            test_infos, mock.MagicMock()
        )
    )

    self.assertEqual(supported_infos, expected_supported_infos)
    self.assertEqual(unsupported_infos, expected_unsupported_infos)

  def test_get_build_targets(self):
    """Test get_build_targets function."""
    test_info_a = test_info.TestInfo(
        test_name='module_a',
        test_runner='runner_a',
        build_targets={'target_a'},
    )
    test_info_b = test_info.TestInfo(
        test_name='module_b',
        test_runner='runner_b',
        build_targets={'target_b'},
    )
    test_infos = [test_info_a, test_info_b]
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.side_effect = lambda name: {
        constants.MODULE_INFO_ID: name
    }

    build_targets = instrumentation_test_fast_run.get_build_targets(
        test_infos, mock_mod_info
    )

    expected_targets = {'module_a', 'module_b', 'adb', 'aapt'}
    self.assertEqual(build_targets, expected_targets)

  def test_get_build_targets_with_canonical_name(self):
    """Test get_build_targets function with canonical name lookup."""
    test_info_a = test_info.TestInfo(
        test_name='module_a',
        test_runner='runner_a',
        build_targets={'target_a'},
    )
    test_infos = [test_info_a]
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_INFO_ID: 'canonical_module_a'
    }

    build_targets = instrumentation_test_fast_run.get_build_targets(
        test_infos, mock_mod_info
    )

    expected_targets = {'canonical_module_a', 'adb', 'aapt'}
    self.assertEqual(build_targets, expected_targets)

  @mock.patch('logging.warning')
  def test_is_instrumentation_fast_run_supported_exception(
      self, mock_log_warning
  ):
    """Test is_instrumentation_fast_run_supported function when an exception is raised."""
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['true']
    }

    with mock.patch(
        'atest.instrumentation_test_fast_run._get_apk_path',
        side_effect=Exception('test error'),
    ):
      t_info = test_info.TestInfo(
          test_name='my_test_module',
          test_runner='runner',
          build_targets=set(),
          test_finder='MODULE',
      )
      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )
      mock_log_warning.assert_called_once()

  def test_is_instrumentation_fast_run_supported_with_mainline_modules(self):
    """Test when mainline modules are specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    t_info._mainline_modules = {'mainline_a.apex'}
    mock_mod_info = mock.MagicMock()

    self.assertFalse(
        instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
            t_info, mock_mod_info
        )
    )

  def test_is_instrumentation_fast_run_supported_with_custom_args(self):
    """Test when custom args are specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()

    with mock.patch('atest.atest_configs.GLOBAL_ARGS') as mock_global_args:
      mock_global_args.custom_args = ['extra_arg']
      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_tf_debug(self):
    """Test when tf-debug is specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()

    with mock.patch('atest.atest_configs.GLOBAL_ARGS') as mock_global_args:
      mock_global_args.tf_debug = 12345
      mock_global_args.tf_template = None
      mock_global_args.use_tf_min_base_template = False
      mock_global_args.sharding = 0
      mock_global_args.collect_tests_only = False
      mock_global_args.iterations = 0
      mock_global_args.rerun_until_failure = 0
      mock_global_args.retry_any_failure = 0
      mock_global_args.user_type = None
      mock_global_args.instant = False
      mock_global_args.annotation_filter = None
      mock_global_args.custom_args = []

      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_host(self):
    """Test when host mode is specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()

    with mock.patch('atest.atest_configs.GLOBAL_ARGS') as mock_global_args:
      mock_global_args.host = True
      mock_global_args.tf_debug = 0
      mock_global_args.tf_template = None
      mock_global_args.use_tf_min_base_template = False
      mock_global_args.sharding = 0
      mock_global_args.collect_tests_only = False
      mock_global_args.iterations = 0
      mock_global_args.rerun_until_failure = 0
      mock_global_args.retry_any_failure = 0
      mock_global_args.user_type = None
      mock_global_args.instant = False
      mock_global_args.annotation_filter = None
      mock_global_args.class_level_report = False
      mock_global_args.request_upload_result = False
      mock_global_args.disable_upload_result = False
      mock_global_args.serial = []
      mock_global_args.run_in_compatibility_mode = False
      mock_global_args.test_timeout = None
      mock_global_args.include_preview_tests = False
      mock_global_args.custom_args = []

      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_class_level_report(self):
    """Test when class level report is specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()

    with mock.patch('atest.atest_configs.GLOBAL_ARGS') as mock_global_args:
      mock_global_args.class_level_report = True
      mock_global_args.host = False
      mock_global_args.tf_debug = 0
      mock_global_args.tf_template = None
      mock_global_args.use_tf_min_base_template = False
      mock_global_args.sharding = 0
      mock_global_args.collect_tests_only = False
      mock_global_args.iterations = 0
      mock_global_args.rerun_until_failure = 0
      mock_global_args.retry_any_failure = 0
      mock_global_args.user_type = None
      mock_global_args.instant = False
      mock_global_args.annotation_filter = None
      mock_global_args.request_upload_result = False
      mock_global_args.disable_upload_result = False
      mock_global_args.serial = []
      mock_global_args.run_in_compatibility_mode = False
      mock_global_args.test_timeout = None
      mock_global_args.include_preview_tests = False
      mock_global_args.custom_args = []

      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_default_custom_args(self):
    """Test when only default custom args are specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()
    mock_mod_info.get_module_info.return_value = {
        constants.MODULE_AUTO_TEST_CONFIG: ['true']
    }

    from atest import atest_utils
    from atest.arg_parser import _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS

    default_custom_args = [
        atest_utils.quote(arg) for arg in _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS
    ]

    with mock.patch(
        'atest.atest_configs.GLOBAL_ARGS'
    ) as mock_global_args, mock.patch(
        'os.path.exists', return_value=True
    ), mock.patch(
        'subprocess.run'
    ) as mock_run, mock.patch(
        'os.environ.get', return_value='/path/to/out'
    ), mock.patch(
        'atest.instrumentation_test_fast_run._get_primary_abi',
        return_value='arm64-v8a',
    ):

      mock_global_args.custom_args = default_custom_args
      mock_global_args.tf_debug = 0
      mock_global_args.tf_template = None
      mock_global_args.use_tf_min_base_template = False
      mock_global_args.sharding = 0
      mock_global_args.collect_tests_only = False
      mock_global_args.iterations = 0
      mock_global_args.rerun_until_failure = 0
      mock_global_args.retry_any_failure = 0
      mock_global_args.user_type = None
      mock_global_args.instant = False
      mock_global_args.annotation_filter = None
      mock_global_args.host = False
      mock_global_args.all_abi = False
      mock_global_args.experimental_coverage = False
      mock_global_args.code_under_test = None
      mock_global_args.dry_run = False
      mock_global_args.wait_for_debugger = False
      mock_global_args.class_level_report = False
      mock_global_args.request_upload_result = False
      mock_global_args.disable_upload_result = False
      mock_global_args.serial = []
      mock_global_args.run_in_compatibility_mode = False
      mock_global_args.test_timeout = None
      mock_global_args.include_preview_tests = False
      mock_global_args.perf = False
      mock_global_args.run_affected_triggers = False
      mock_global_args.test_execution_plans = False
      mock_global_args.test_triggers = False
      mock_global_args.test_workflows = False

      aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="androidx.test.runner.AndroidJUnitRunner"
"""
      mock_run.return_value = subprocess.CompletedProcess(
          args=[], returncode=0, stdout=aapt_output, stderr=''
      )

      self.assertTrue(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_user_custom_args(self):
    """Test when user custom args are specified."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='MODULE',
    )
    mock_mod_info = mock.MagicMock()

    from atest import atest_utils
    from atest.arg_parser import _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS

    default_custom_args = [
        atest_utils.quote(arg) for arg in _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS
    ]

    with mock.patch('atest.atest_configs.GLOBAL_ARGS') as mock_global_args:
      mock_global_args.custom_args = default_custom_args + ['--user-arg']
      mock_global_args.tf_debug = 0
      mock_global_args.tf_template = None
      mock_global_args.use_tf_min_base_template = False
      mock_global_args.sharding = 0
      mock_global_args.collect_tests_only = False
      mock_global_args.iterations = 0
      mock_global_args.rerun_until_failure = 0
      mock_global_args.retry_any_failure = 0
      mock_global_args.user_type = None
      mock_global_args.instant = False
      mock_global_args.annotation_filter = None
      mock_global_args.host = False
      mock_global_args.all_abi = False
      mock_global_args.experimental_coverage = False
      mock_global_args.code_under_test = None
      mock_global_args.dry_run = False
      mock_global_args.wait_for_debugger = False
      mock_global_args.class_level_report = False
      mock_global_args.request_upload_result = False
      mock_global_args.disable_upload_result = False
      mock_global_args.serial = []
      mock_global_args.run_in_compatibility_mode = False
      mock_global_args.test_timeout = None
      mock_global_args.include_preview_tests = False

      self.assertFalse(
          instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
              t_info, mock_mod_info
          )
      )

  def test_is_instrumentation_fast_run_supported_with_unsupported_finder(self):
    """Test when unsupported finder is used."""
    t_info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='runner',
        build_targets=set(),
        test_finder='INTEGRATION',
    )
    mock_mod_info = mock.MagicMock()

    self.assertFalse(
        instrumentation_test_fast_run.is_instrumentation_fast_run_supported(
            t_info, mock_mod_info
        )
    )

  @mock.patch('subprocess.check_output')
  def test__get_primary_abi(self, mock_check_output):
    """Test _get_primary_abi function."""
    mock_check_output.return_value = 'arm64-v8a\n'

    abi = instrumentation_test_fast_run._get_primary_abi()

    self.assertEqual(abi, 'arm64-v8a')
    mock_check_output.assert_called_once_with(
        ['adb', 'shell', 'getprop', 'ro.product.cpu.abi'],
        text=True,
        stderr=subprocess.PIPE,
    )

  @mock.patch('subprocess.check_output')
  def test__get_current_android_user(self, mock_check_output):
    """Test _get_current_android_user."""
    mock_check_output.return_value = '10\n'
    user = instrumentation_test_fast_run._get_current_android_user()
    self.assertEqual(user, '10')

  @mock.patch('atest.atest_utils.colorful_print')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_current_android_user',
      return_value='10',
  )
  @mock.patch('atest.instrumentation_test_fast_run._get_primary_abi')
  @mock.patch('subprocess.run')
  def test_install_apk(self, mock_run, mock_get_abi, mock_get_user, mock_print):
    """Test install_apk."""
    mock_get_abi.return_value = 'arm64-v8a'

    success = instrumentation_test_fast_run.install_apk(
        '/path/to/apk', 'module1'
    )

    expected_cmd = [
        'adb',
        'install',
        '--user',
        '10',
        '-t',
        '-g',
        '--abi',
        'arm64-v8a',
        '--bypass-low-target-sdk-block',
        '/path/to/apk',
    ]
    mock_run.assert_called_once_with(expected_cmd, check=True)
    self.assertTrue(success)

  @mock.patch('atest.atest_utils.colorful_print')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_current_android_user',
      return_value='10',
  )
  @mock.patch('atest.instrumentation_test_fast_run._get_primary_abi')
  @mock.patch('subprocess.run')
  def test_install_apk_no_abis(
      self, mock_run, mock_get_abi, mock_get_user, mock_print
  ):
    """Test install_apk when no ABIs are returned."""
    mock_get_abi.return_value = None

    success = instrumentation_test_fast_run.install_apk(
        '/path/to/apk', 'module1'
    )

    expected_cmd = [
        'adb',
        'install',
        '--user',
        '10',
        '-t',
        '-g',
        '--bypass-low-target-sdk-block',
        '/path/to/apk',
    ]
    mock_run.assert_called_once_with(expected_cmd, check=True)
    self.assertTrue(success)

  def test__is_hidden_api_checks_disabled(self):
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(
          '<configuration><option name="hidden-api-checks"'
          ' value="false"/></configuration>'
      )
      f_path = f.name
    try:
      self.assertTrue(
          instrumentation_test_fast_run._is_hidden_api_checks_disabled(f_path)
      )
    finally:
      os.unlink(f_path)

  def test__is_hidden_api_checks_disabled_false(self):
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(
          '<configuration><option name="hidden-api-checks"'
          ' value="true"/></configuration>'
      )
      f_path = f.name
    try:
      self.assertFalse(
          instrumentation_test_fast_run._is_hidden_api_checks_disabled(f_path)
      )
    finally:
      os.unlink(f_path)

  def test__get_not_annotations_from_config(self):
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(
          '<configuration><option name="not-annotation"'
          ' value="org.junit.Ignore"/></configuration>'
      )
      f_path = f.name
    try:
      self.assertEqual(
          ['org.junit.Ignore'],
          instrumentation_test_fast_run._get_not_annotations_from_config(
              f_path
          ),
      )
    finally:
      os.unlink(f_path)

  @mock.patch(
      'atest.instrumentation_test_fast_run._get_not_annotations_from_config'
  )
  @mock.patch('atest.instrumentation_test_fast_run.subprocess.Popen')
  def test_run(self, mock_Popen, mock_get_annotations):
    mock_get_annotations.return_value = ['com.example.Annotation3']
    mock_proc = mock.MagicMock()
    mock_proc.stdout = []
    mock_proc.returncode = 0
    mock_Popen.return_value = mock_proc

    runner = instrumentation_test_fast_run.InstrumentationTestFastRunner(
        'com.android.test', 'androidx.test.runner.AndroidJUnitRunner'
    )

    runner.run(
        test_class='com.android.test.MyClass',
        abi='arm64-v8a',
        disable_hidden_api_checks=True,
        config_path='/path/to/config.xml',
    )

    expected_cmd = [
        'adb',
        'shell',
        'am',
        'instrument',
        '-w',
        '-r',
        '--no-hidden-api-checks',
        '--abi',
        'arm64-v8a',
        '-e',
        'newRunListenerMode',
        'true',
        '-e',
        'notAnnotation',
        'com.android.compatibility.common.util.PreviewOnly,org.junit.Ignore,com.example.Annotation3',
        '-e',
        'timeout_msec',
        '300000',
        '-e',
        'class',
        'com.android.test.MyClass',
        'com.android.test/androidx.test.runner.AndroidJUnitRunner',
    ]
    mock_Popen.assert_called_once_with(
        expected_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

  @mock.patch('atest.atest_configs.GLOBAL_ARGS')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_not_annotations_from_config'
  )
  @mock.patch('atest.instrumentation_test_fast_run.subprocess.Popen')
  def test_run_with_fail_fast(self, mock_Popen, mock_get_annotations, mock_gargs):
    mock_gargs.fail_fast = True
    mock_get_annotations.return_value = []
    mock_proc = mock.MagicMock()
    mock_proc.stdout = ['INSTRUMENTATION_STATUS: test=1\n', 'FAILURES!!!\n']
    mock_proc.returncode = 1
    mock_Popen.return_value = mock_proc

    runner = instrumentation_test_fast_run.InstrumentationTestFastRunner(
        'com.android.test', 'androidx.test.runner.AndroidJUnitRunner'
    )
    with self.assertRaises(subprocess.CalledProcessError):
      runner.run(test_class='com.android.test.MyClass')
    self.assertTrue(mock_Popen.called)
    called_cmd = mock_Popen.call_args[0][0]
    self.assertIn(('failfast', 'true'), list(zip(called_cmd, called_cmd[1:])))
    self.assertTrue(mock_proc.kill.called)

  @mock.patch(
      'atest.instrumentation_test_fast_run._get_not_annotations_from_config'
  )
  @mock.patch('atest.instrumentation_test_fast_run.subprocess.Popen')
  def test_run_empty_test_class(self, mock_Popen, mock_get_annotations):
    mock_get_annotations.return_value = []
    mock_proc = mock.MagicMock()
    mock_proc.stdout = []
    mock_proc.returncode = 0
    mock_Popen.return_value = mock_proc

    runner = instrumentation_test_fast_run.InstrumentationTestFastRunner(
        'com.android.test', 'androidx.test.runner.AndroidJUnitRunner'
    )

    runner.run(
        test_class='',
        abi='arm64-v8a',
        disable_hidden_api_checks=True,
    )

    expected_cmd = [
        'adb',
        'shell',
        'am',
        'instrument',
        '-w',
        '-r',
        '--no-hidden-api-checks',
        '--abi',
        'arm64-v8a',
        '-e',
        'newRunListenerMode',
        'true',
        '-e',
        'notAnnotation',
        'com.android.compatibility.common.util.PreviewOnly,org.junit.Ignore',
        '-e',
        'timeout_msec',
        '300000',
        'com.android.test/androidx.test.runner.AndroidJUnitRunner',
    ]
    mock_Popen.assert_called_once_with(
        expected_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

  @mock.patch(
      'atest.instrumentation_test_fast_run._get_not_annotations_from_config'
  )
  @mock.patch('atest.instrumentation_test_fast_run.subprocess.Popen')
  def test_run_with_test_regex(self, mock_Popen, mock_get_annotations):
    mock_get_annotations.return_value = []
    mock_proc = mock.MagicMock()
    mock_proc.stdout = []
    mock_proc.returncode = 0
    mock_Popen.return_value = mock_proc

    runner = instrumentation_test_fast_run.InstrumentationTestFastRunner(
        'com.android.test', 'androidx.test.runner.AndroidJUnitRunner'
    )

    runner.run(
        test_class='com.android.test.MyClass#myTestMethod*',
        abi='arm64-v8a',
        disable_hidden_api_checks=True,
    )

    expected_cmd = [
        'adb',
        'shell',
        'am',
        'instrument',
        '-w',
        '-r',
        '--no-hidden-api-checks',
        '--abi',
        'arm64-v8a',
        '-e',
        'newRunListenerMode',
        'true',
        '-e',
        'notAnnotation',
        'com.android.compatibility.common.util.PreviewOnly,org.junit.Ignore',
        '-e',
        'timeout_msec',
        '300000',
        '-e',
        'tests_regex',
        'com.android.test.MyClass#myTestMethod*',
        'com.android.test/androidx.test.runner.AndroidJUnitRunner',
    ]
    mock_Popen.assert_called_once_with(
        expected_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

  @mock.patch('atest.atest_utils.flatten_test_infos')
  def test_group_filters_by_module_empty_test_infos(self, mock_flatten):
    """Test _group_filters_by_module with empty test_infos."""
    mock_flatten.return_value = []

    result = instrumentation_test_fast_run._group_filters_by_module([])

    self.assertEqual(result, {})

  @mock.patch('atest.atest_utils.flatten_test_infos')
  def test_group_filters_by_module_no_filters(self, mock_flatten):
    """Test _group_filters_by_module with a TestInfo with no filters."""
    info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='my_runner',
        build_targets={'my_target'},
    )
    mock_flatten.return_value = [info]

    result = instrumentation_test_fast_run._group_filters_by_module([info])

    self.assertEqual(list(result.keys()), ['my_test_module'])
    self.assertEqual(result['my_test_module'], [])

  @mock.patch('atest.atest_utils.flatten_test_infos')
  def test_group_filters_by_module_single_filter(self, mock_flatten):
    """Test _group_filters_by_module with a TestInfo with a single filter."""
    info = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='my_runner',
        build_targets={'my_target'},
        data={
            constants.TI_FILTER: frozenset(
                [test_info.TestFilter('com.example.TestClass', frozenset())]
            )
        },
    )
    mock_flatten.return_value = [info]

    result = instrumentation_test_fast_run._group_filters_by_module([info])

    self.assertEqual(list(result.keys()), ['my_test_module'])
    self.assertEqual(result['my_test_module'], ['com.example.TestClass'])

  @mock.patch('atest.atest_utils.flatten_test_infos')
  def test_group_filters_by_module_multiple_filters(self, mock_flatten):
    """Test _group_filters_by_module with multiple types of filters."""
    info1 = test_info.TestInfo(
        test_name='my_test_module',
        test_runner='my_runner',
        build_targets={'my_target'},
        data={
            constants.TI_FILTER: frozenset([
                test_info.TestFilter(
                    'com.example.TestClass1', frozenset(['method1'])
                ),
                test_info.TestFilter('com.example.TestClass2', frozenset()),
            ])
        },
    )
    info2 = test_info.TestInfo(
        test_name='another_test_module',
        test_runner='my_runner',
        build_targets={'another_target'},
        data={
            constants.TI_FILTER: frozenset([
                test_info.TestFilter(
                    'com.example.TestClass3', frozenset(['method2', 'method3'])
                )
            ])
        },
    )
    mock_flatten.return_value = [info1, info2]

    result = instrumentation_test_fast_run._group_filters_by_module(
        [info1, info2]
    )

    self.assertEqual(
        sorted(result.keys()), ['another_test_module', 'my_test_module']
    )
    self.assertCountEqual(
        result['my_test_module'],
        ['com.example.TestClass1#method1', 'com.example.TestClass2'],
    )
    self.assertCountEqual(
        result['another_test_module'],
        ['com.example.TestClass3#method2', 'com.example.TestClass3#method3'],
    )

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_file_not_exist(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos when file doesn't exist."""
    self.assertEqual(
        ([], False),
        instrumentation_test_fast_run.parse_android_test_manifest_infos(
            '/non/existent/path'
        ),
    )
    mock_local_detect_event.assert_not_called()

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_invalid_xml(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with invalid XML."""
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write('<invalid')
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_wrong_root_tag(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with wrong root tag."""
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write('<not-configuration></not-configuration>')
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_no_preparer(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with no target_preparer."""
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write('<configuration></configuration>')
      f_path = f.name
    try:
      self.assertEqual(
          ([], True),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_multiple_preparers(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with multiple target_preparers."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="test-file-name" value="test.apk" />
      </target_preparer>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="test-file-name" value="test2.apk" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_unsupported_preparer_class(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with unsupported preparer class."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.DeviceSetup">
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_unsupported_option(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with unsupported option."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="test-file-name" value="test.apk" />
        <option name="force-install-mode" value="true" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_duplicate_test_file_name(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos with multiple test-file-name options."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="test-file-name" value="test1.apk" />
        <option name="test-file-name" value="test2.apk" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_missing_test_file_name(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos missing test-file-name option."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="cleanup-apks" value="true" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      self.assertEqual(
          ([], False),
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          ),
      )
      mock_local_detect_event.assert_not_called()
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_success_suite_apk_installer(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos success with SuiteApkInstaller."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.suite.SuiteApkInstaller">
        <option name="test-file-name" value="test.apk" />
        <option name="cleanup-apks" value="true" />
        <option name="install-arg" value="-g" />
        <option name="install-arg" value="-t" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      infos, supported = (
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          )
      )
      self.assertTrue(supported)
      self.assertEqual(len(infos), 1)
      self.assertEqual(infos[0].test_file_name, 'test.apk')
      self.assertTrue(infos[0].cleanup_apks)
      self.assertEqual(infos[0].install_args, ['-g', '-t'])
    finally:
      os.unlink(f_path)

  @mock.patch('atest.metrics.metrics.LocalDetectEvent', autospec=True)
  def test_parse_android_test_manifest_infos_success_test_app_install_setup(
      self, mock_local_detect_event
  ):
    """Test parse_android_test_manifest_infos success with TestAppInstallSetup."""
    content = """
    <configuration>
      <target_preparer class="com.android.tradefed.targetprep.TestAppInstallSetup">
        <option name="test-file-name" value="test_setup.apk" />
      </target_preparer>
    </configuration>
    """
    with tempfile.NamedTemporaryFile(mode='w', delete=False) as f:
      f.write(content)
      f_path = f.name
    try:
      infos, supported = (
          instrumentation_test_fast_run.parse_android_test_manifest_infos(
              f_path
          )
      )
      self.assertTrue(supported)
      self.assertEqual(len(infos), 1)
      self.assertEqual(infos[0].test_file_name, 'test_setup.apk')
      self.assertFalse(infos[0].cleanup_apks)
      self.assertEqual(infos[0].install_args, [])
    finally:
      os.unlink(f_path)

  @mock.patch('atest.instrumentation_test_fast_run.install_apk')
  @mock.patch('atest.instrumentation_test_fast_run._get_apk_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_instrumentation_runner_from_apk'
  )
  @mock.patch('atest.instrumentation_test_fast_run._get_config_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._is_hidden_api_checks_disabled'
  )
  def test__run_single_module_skip_install(
      self,
      mock_hidden_api,
      mock_get_config,
      mock_get_runner,
      mock_get_apk,
      mock_install,
  ):
    mock_get_apk.return_value = '/path/to/apk'
    mock_runner = mock.MagicMock()
    mock_get_runner.return_value = mock_runner
    mock_get_config.return_value = '/path/to/config'
    mock_hidden_api.return_value = False

    exit_code = instrumentation_test_fast_run._run_single_module(
        'my_module',
        ['filter'],
        'arm64-v8a',
        '/path/to/out',
        should_install=False,
    )

    self.assertEqual(exit_code, 0)
    mock_install.assert_not_called()
    mock_runner.run.assert_called_once()

  @mock.patch('atest.instrumentation_test_fast_run.install_apk')
  @mock.patch('atest.instrumentation_test_fast_run._get_apk_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_instrumentation_runner_from_apk'
  )
  @mock.patch('atest.instrumentation_test_fast_run._get_config_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._is_hidden_api_checks_disabled'
  )
  def test__run_single_module_do_install(
      self,
      mock_hidden_api,
      mock_get_config,
      mock_get_runner,
      mock_get_apk,
      mock_install,
  ):
    mock_get_apk.return_value = '/path/to/apk'
    mock_runner = mock.MagicMock()
    mock_get_runner.return_value = mock_runner
    mock_get_config.return_value = '/path/to/config'
    mock_hidden_api.return_value = False
    mock_install.return_value = True

    exit_code = instrumentation_test_fast_run._run_single_module(
        'my_module',
        ['filter'],
        'arm64-v8a',
        '/path/to/out',
        should_install=True,
    )

    self.assertEqual(exit_code, 0)
    mock_install.assert_called_once_with('/path/to/apk', 'my_module')
    mock_runner.run.assert_called_once()

  @mock.patch('atest.instrumentation_test_fast_run.install_apk')
  @mock.patch('atest.instrumentation_test_fast_run._get_apk_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._get_instrumentation_runner_from_apk'
  )
  @mock.patch('atest.instrumentation_test_fast_run._get_config_path')
  @mock.patch(
      'atest.instrumentation_test_fast_run._is_hidden_api_checks_disabled'
  )
  def test__run_single_module_default_install(
      self,
      mock_hidden_api,
      mock_get_config,
      mock_get_runner,
      mock_get_apk,
      mock_install,
  ):
    mock_get_apk.return_value = '/path/to/apk'
    mock_runner = mock.MagicMock()
    mock_get_runner.return_value = mock_runner
    mock_get_config.return_value = '/path/to/config'
    mock_hidden_api.return_value = False
    mock_install.return_value = True

    exit_code = instrumentation_test_fast_run._run_single_module(
        'my_module',
        ['filter'],
        'arm64-v8a',
        '/path/to/out',
        should_install=True,
    )

    self.assertEqual(exit_code, 0)
    mock_install.assert_called_once_with('/path/to/apk', 'my_module')
    mock_runner.run.assert_called_once()


if __name__ == '__main__':
  unittest.main()
