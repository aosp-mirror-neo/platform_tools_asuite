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

"""Fast-run mode implementation for instrumentation tests.

This module provides support for running instrumentation tests without the
overhead of TradeFed. It parses APK manifests to discover package and runner
names, and manages device interactions like APK installation and test execution.
"""

from dataclasses import dataclass
import logging
import os
import re
import subprocess
from typing import Any, List, Tuple
import xml.etree.ElementTree as ET
from atest import atest_configs
from atest import atest_utils
from atest import constants
from atest import module_info
from atest.arg_parser import _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS
from atest.atest_enum import DetectType
from atest.atest_enum import ExitCode
from atest.metrics import metrics
from atest.test_finders import test_info

# Example of elements and attributes in aapt dump xmltree` output:
# E: manifest (line=17)
#   A: android:versionCode(0x0101021b)=(type 0x10)0x25
#   A: android:versionName(0x0101021c)="CinnamonBun" (Raw: "CinnamonBun")
#   A: android:compileSdkVersion(0x01010572)=(type 0x10)0x25
#   A: android:compileSdkVersionCodename(0x01010573)="CinnamonBun" (Raw: "CinnamonBun")
#   A: package="com.android.wm.shell.tests" (Raw: "com.android.wm.shell.tests")
#   A: platformBuildVersionCode=(type 0x10)0x25
#   A: platformBuildVersionName="CinnamonBun" (Raw: "CinnamonBun")
#   E: uses-sdk (line=21)
#     A: android:minSdkVersion(0x0101020c)="CinnamonBun" (Raw: "CinnamonBun")
#     A: android:targetSdkVersion(0x01010270)="CinnamonBun" (Raw: "CinnamonBun")
#   E: uses-permission (line=25)
#     A: android:name(0x01010003)="android.permission.READ_DEVICE_CONFIG" (Raw: "android.permission.READ_DEVICE_CONFIG")
#   E: uses-permission (line=26)
#     A: android:name(0x01010003)="android.permission.VIBRATE" (Raw: "android.permission.VIBRATE")
#   E: uses-permission (line=27)
#     A: android:name(0x01010003)="android.permission.MANAGE_ACTIVITY_TASKS" (Raw: "android.permission.MANAGE_ACTIVITY_TASKS")
#   E: instrumentation (line=29)
#     A: android:label(0x01010001)="Tests for WindowManager-Shell" (Raw: "Tests for WindowManager-Shell")
#     A: android:name(0x01010003)="androidx.test.runner.AndroidJUnitRunner" (Raw: "androidx.test.runner.AndroidJUnitRunner")
#     A: android:targetPackage(0x01010021)="com.android.wm.shell.tests" (Raw: "com.android.wm.shell.tests")
_XMLTREE_ELEMENT = re.compile(r'^(\s*)E: ([\w:-]+) \(line=-?\d*\)$')
_XMLTREE_ATTR = re.compile(
    r'^\s*A: ([\w:.-]+)(?:\(0x[0-9a-f]+\))?=(?:\(type 0x[0-9a-f]+\))?(.*?)(?:'
    r' \(Raw: .*\))?$'
)
_TEST_FILE_NAME_OPTION = 'test-file-name'
_CLEANUP_APKS_OPTION = 'cleanup-apks'
_INSTALL_ARG_OPTION = 'install-arg'


@dataclass
class TestAppInstallSetupInfo:
  """Test app install information parsed from AndroidTest.xml."""

  cleanup_apks: bool
  install_args: List[str]
  test_file_name: str


class InstrumentationTestFastRunner:
  """Builder for am instrument command."""

  def __init__(self, target_package: str, test_runner: str):
    self.target_package = target_package
    self.test_runner = test_runner
    self.options = []

  def run(
      self,
      test_class: str,
      abi: str | None = None,
      disable_hidden_api_checks: bool = False,
      config_path: str = None,
      timeout_msec: int = 300000,
  ) -> None:
    """Runs the instrumentation test using am instrument."""

    local_options = list(self.options)
    if '-r' not in local_options:
      local_options.append('-r')
    if (
        disable_hidden_api_checks
        and '--no-hidden-api-checks' not in local_options
    ):
      local_options.append('--no-hidden-api-checks')

    if abi and '--abi' not in local_options:
      local_options.extend(['--abi', abi])

    local_args = {'newRunListenerMode': 'true'}
    gargs = atest_configs.GLOBAL_ARGS
    is_fail_fast = bool(gargs and getattr(gargs, 'fail_fast', False))
    if is_fail_fast:
      local_args['failfast'] = 'true'

    not_annotations = [
        'com.android.compatibility.common.util.PreviewOnly',
        'org.junit.Ignore',
    ]
    if config_path:
      not_annotations.extend(_get_not_annotations_from_config(config_path))
    not_annotations = list(dict.fromkeys(not_annotations))
    local_args['notAnnotation'] = ','.join(not_annotations)

    local_args['timeout_msec'] = str(timeout_msec)
    if test_class:
      if '*' in test_class:
        local_args['tests_regex'] = test_class
      else:
        local_args['class'] = test_class

    cmd = ['adb', 'shell', 'am', 'instrument', '-w']
    cmd.extend(local_options)
    for k, v in local_args.items():
      cmd.extend(['-e', k, v])
    cmd.append(f'{self.target_package}/{self.test_runner}')

    logging.debug('fast run cmd: %s', cmd)
    print(f'fast run cmd: {" ".join(cmd)}')

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    has_failure = False
    for line in process.stdout:
      print(line, end='', flush=True)
      # Inspect stdout stream for standard AndroidJUnitRunner status error tokens.
      if (
          'FAILURES!!!' in line
          or 'INSTRUMENTATION_FAILED' in line
          or 'INSTRUMENTATION_STATUS_CODE: -2' in line
          or 'INSTRUMENTATION_STATUS_CODE: -1' in line
          or 'INSTRUMENTATION_CODE: 0' in line
      ):
        has_failure = True
        if is_fail_fast:
          # Terminate the adb am instrument process immediately on first failure.
          process.kill()
          break
    process.wait()
    if process.returncode != 0 or has_failure:
      raise subprocess.CalledProcessError(
          process.returncode if process.returncode != 0 else 1, cmd
      )


# TODO: b/497934205 - Extend the logic of getting AndroidTest.xml infos.
def parse_android_test_manifest_infos(
    manifest_path: str,
) -> Tuple[List[Any], bool]:
  """Parse AndroidTest.xml info for APK installation and test run.

  Args:
    manifest_path: The path relative to Android Build Top of `AndroidTest.xml`
      manifest file.

  Returns:
    A tuple of manifest infos (if any), and whether the `AndroidTest.xml` can be
    regarded as fast run mode supported.
  """
  if not os.path.exists(manifest_path):
    return ([], False)
  try:
    root = ET.parse(manifest_path).getroot()
    if root.tag != 'configuration':
      return ([], False)

    preparers = root.findall('target_preparer')
    if not preparers:
      return ([], True)
    if len(preparers) > 1:
      return ([], False)

    # At this moment, only `SuiteApkInstaller` and `TestAppInstallSetup` are
    # fast run mode supported.
    preparer_class = preparers[0].get('class')
    if (
        preparer_class
        != 'com.android.tradefed.targetprep.suite.SuiteApkInstaller'
        and preparer_class
        != 'com.android.tradefed.targetprep.TestAppInstallSetup'
    ):
      return ([], False)

    option_names = [o.get('name') for o in preparers[0].findall('option')]
    for name in option_names:
      if name not in [
          _INSTALL_ARG_OPTION,
          _TEST_FILE_NAME_OPTION,
          _CLEANUP_APKS_OPTION,
      ]:
        return ([], False)

    # These two options are not expected to contain more than one value.
    if (
        option_names.count(_TEST_FILE_NAME_OPTION) > 1
        or option_names.count(_CLEANUP_APKS_OPTION) > 1
    ):
      return ([], False)

    cleanup_apks = False
    test_file_name = None
    install_args = []
    for option in preparers[0].findall('option'):
      name = option.get('name')
      value = option.get('value', '')
      if name == _CLEANUP_APKS_OPTION:
        cleanup_apks = value.lower() == 'true'
      elif name == _TEST_FILE_NAME_OPTION:
        test_file_name = value
      elif name == _INSTALL_ARG_OPTION:
        install_args.append(value)

    if not test_file_name:
      return ([], False)

    return (
        [
            TestAppInstallSetupInfo(
                cleanup_apks=cleanup_apks,
                test_file_name=test_file_name,
                install_args=install_args,
            )
        ],
        True,
    )

  except (ET.ParseError, IOError):
    return ([], False)


def _is_package_filter(filter_str: str) -> bool:
  """Heuristic to check if a filter string is a package."""
  if '#' in filter_str:
    return False
  parts = filter_str.split('.')
  if parts and parts[-1][0].islower():
    return True
  return False


def is_instrumentation_fast_run_supported(
    t_info: test_info.TestInfo, mod_info: module_info.ModuleInfo
) -> bool:
  """Check if the given module supports fast run mode.

  Args:
      t_info: A TestInfo object.
      mod_info: A ModuleInfo object which contains module auto test config info.

  Returns:
      True if the package and runner names are successfully extracted,
      the extracted runner name is not empty, and the module has an
      auto-generated test config.
  """
  supported_finders = {
      'MODULE',
      'CLASS',
      'MODULE_CLASS',
      'QUALIFIED_CLASS',
      'MODULE_FILE_PATH',
      'CACHE',
  }
  if t_info.test_finder not in supported_finders:
    logging.debug(
        'Fast run mode does not support test finder: %s.',
        t_info.test_finder,
    )
    return False

  # TODO: (fengyun) - Support package filters in fast run mode.
  filters = t_info.data.get(constants.TI_FILTER, frozenset())
  for tf in filters:
    for filter_str in tf.to_list_of_tf_strings():
      if _is_package_filter(filter_str):
        logging.debug('Fast run mode does not support package filters yet.')
        return False

  if atest_configs.GLOBAL_ARGS:
    gargs = atest_configs.GLOBAL_ARGS
    if (
        gargs.tf_debug
        or gargs.tf_template
        or gargs.use_tf_min_base_template
        or gargs.sharding
        or gargs.collect_tests_only
        or gargs.iterations
        or gargs.rerun_until_failure
        or gargs.retry_any_failure
        or gargs.user_type
        or gargs.instant
        or gargs.annotation_filter
        or gargs.host
        or gargs.all_abi
        or gargs.experimental_coverage
        or gargs.code_under_test
        or gargs.dry_run
        or gargs.wait_for_debugger
        or gargs.class_level_report
        or gargs.request_upload_result
        or gargs.disable_upload_result
        or gargs.serial
        or gargs.run_in_compatibility_mode
        or gargs.test_timeout
        or gargs.include_preview_tests
        or getattr(gargs, 'perf', False)
        or getattr(gargs, 'run_affected_triggers', False)
        or getattr(gargs, 'test_execution_plans', False)
        or getattr(gargs, 'test_triggers', False)
        or getattr(gargs, 'test_workflows', False)
    ):
      logging.debug(
          'Fast run mode does not support TradeFed related or advanced'
          ' arguments.'
      )
      return False
    default_custom_args = [
        atest_utils.quote(arg) for arg in _EXCLUDE_PREVIEW_TESTS_CUSTOM_ARGS
    ]
    user_custom_args = [
        arg for arg in gargs.custom_args if arg not in default_custom_args
    ]
    if user_custom_args:
      logging.debug(
          'Fast run mode does not support custom arguments passed after "--".'
      )
      return False
  if t_info.mainline_modules:
    logging.debug(
        'Fast run mode does not support mainline modules yet for %s.',
        t_info.test_name,
    )
    return False
  try:
    module_name = t_info.test_name
    info = mod_info.get_module_info(module_name)
    if not info:
      return False
    auto_test_config = info.get(constants.MODULE_AUTO_TEST_CONFIG, [])
    if not ('true' in auto_test_config or True in auto_test_config):
      test_configs = info.get(constants.MODULE_TEST_CONFIG, [])
      if not test_configs or len(test_configs) > 1:
        return False

      full_manifest_path = os.path.join(
          os.environ.get(constants.ANDROID_BUILD_TOP, ''), test_configs[0]
      )
      try:
        # Experiments to collect number of simple xml files.
        manifest_infos, is_simple_config = parse_android_test_manifest_infos(
            full_manifest_path
        )
        if is_simple_config and False:
          # TODO(ihcinihsdk): Temporarily disabled, because the impl is
          # incomplete and would send incorrect metric.
          metrics.LocalDetectEvent(
              detect_type=DetectType.HAS_UNIQUE_TARGET_PREPARER_AS_APK_INSTALLER,
              result=1,
          )
      except Exception as e:
        logging.warning(
            f'Failed to parse AndroidTest.xml for {module_name}: {e}'
        )

      # TODO: b/497934205 - After the info extracted from AndroidTest.xml is
      # fully leveraged in APK installation and test run, remove this statement
      # and TODO.
      return False

    apk_path = _get_apk_path(module_name)
    if not apk_path:
      return False

    return _get_instrumentation_runner_from_apk(apk_path) is not None
  except Exception as e:
    logging.warning(f'Failed to check fast run support for {module_name}: {e}')
    return False


def partition_test_infos_by_fast_run_support(
    test_infos: List[test_info.TestInfo], mod_info: module_info.ModuleInfo
) -> tuple[List[test_info.TestInfo], List[test_info.TestInfo]]:
  """Partitions test infos based on fast run support.

  Args:
    test_infos: A sequence of test infos.
    mod_info: A ModuleInfo object which contains module auto test config info.

  Returns:
    A tuple containing two lists:
    - The first list contains test infos for which fast run is supported.
    - The second list contains test infos for which fast run is not supported.
  """
  supported_test_infos = []
  unsupported_test_infos = []
  for t_info in test_infos:
    if is_instrumentation_fast_run_supported(t_info, mod_info):
      supported_test_infos.append(t_info)
    else:
      unsupported_test_infos.append(t_info)
  return supported_test_infos, unsupported_test_infos


def get_build_targets(
    test_infos: List[test_info.TestInfo], mod_info: module_info.ModuleInfo
) -> set[str]:
  """Gets the build targets required for fast run mode.

  Args:
      test_infos: A list of test information.
      mod_info: A ModuleInfo object.

  Returns:
      A set of build target names.
  """
  build_targets = set()
  for t_info in test_infos:
    info = mod_info.get_module_info(t_info.module_name)
    if info:
      build_targets.add(info.get(constants.MODULE_INFO_ID, t_info.module_name))
    else:
      build_targets.add(t_info.module_name)

  build_targets.update(['adb', 'aapt'])
  return build_targets


def install_apk(apk_path: str, module_name: str) -> bool:
  """Installs the APK on the device.

  Args:
      apk_path: The path to the APK file.
      module_name: The name of the module.

  Returns:
      True if the APK was installed successfully, False otherwise.
  """
  atest_utils.colorful_print(f'Installing {module_name}...', constants.MAGENTA)
  abi = _get_primary_abi()
  current_user = _get_current_android_user()
  cmd = [
      'adb',
      'install',
      '--user',
      current_user,
      '-t',
      '-g',
  ]
  if abi:
    cmd.extend(['--abi', abi])
  cmd.extend(['--bypass-low-target-sdk-block', apk_path])
  logging.debug('_install_apk cmd: %s', ' '.join(cmd))

  try:
    subprocess.run(cmd, check=True)
    return True
  except subprocess.CalledProcessError as e:
    atest_utils.print_and_log_error(
        f'APK installation failed for {module_name}: {e}'
    )
    return False


def execute(test_infos: List[test_info.TestInfo], should_install: bool) -> int:
  """Executes the Fast Run flow for instrumentation tests.

  Args:
      test_infos: A list of test information.

  Returns:
      ExitCode.SUCCESS if the fast run flow completes successfully,
      ExitCode.ENV_NOT_SETUP if the ANDROID_PRODUCT_OUT environment variable
      is not set,
      ExitCode.TEST_FAILURE if the primary ABI cannot be determined or if any
      module fails to run.
  """
  out_dir = os.environ.get('ANDROID_PRODUCT_OUT')
  if not out_dir:
    return ExitCode.ENV_NOT_SETUP

  module_filters = _group_filters_by_module(test_infos)

  primary_abi = _get_primary_abi()
  if not primary_abi:
    return ExitCode.TEST_FAILURE

  gargs = atest_configs.GLOBAL_ARGS
  is_fail_fast = gargs and getattr(gargs, 'fail_fast', False)
  overall_exit_code = ExitCode.SUCCESS
  for module_name, tf_strings in module_filters.items():
    mod_exit_code = _run_single_module(
        module_name, tf_strings, primary_abi, out_dir, should_install
    )
    overall_exit_code |= mod_exit_code
    if is_fail_fast and mod_exit_code != ExitCode.SUCCESS:
      atest_utils.print_and_log_warning(
          'Fail-fast triggered in fast run mode: Aborting remaining test'
          ' modules.'
      )
      break

  return overall_exit_code


# TODO: b/500561653 - Currently this function only returns the primary ABI.
# Should add support for the secondary ABI as well.
def _get_primary_abi() -> str | None:
  """Gets the primary ABI with the current lunch target.

  This function assumes that a device or emulator is connected and
  accessible via adb.

  Returns:
      The primary ABI as a string.
  """
  try:
    output = subprocess.check_output(
        ['adb', 'shell', 'getprop', 'ro.product.cpu.abi'],
        text=True,
        stderr=subprocess.PIPE,
    )
    abi = output.strip()
    return abi
  except (subprocess.CalledProcessError, FileNotFoundError) as e:
    logging.warning('Failed to get primary ABI: %s', e)
    return None


def _get_current_android_user() -> str:
  """Gets the current Android user ID.

  Returns:
      The current user ID as a string, or '0' if not found.
  """
  try:
    output = subprocess.check_output(
        ['adb', 'shell', 'am', 'get-current-user'],
        text=True,
        stderr=subprocess.PIPE,
    )
    return output.strip()
  except subprocess.CalledProcessError as e:
    logging.warning('Failed to get current user: %s', e.stderr.strip())
    return '0'
  except FileNotFoundError:
    logging.warning('adb command not found when getting current user.')
    return '0'


def _is_hidden_api_checks_disabled(config_path: str) -> bool:
  """Checks if hidden API checks are disabled in the test config.

  Args:
      config_path: The path to the test config file.

  Returns:
      True if hidden API checks are disabled, False otherwise.
  """
  if not os.path.exists(config_path):
    return False
  try:
    tree = ET.parse(config_path)
    root = tree.getroot()
    for option in root.findall('.//option'):
      if (
          option.get('name') == 'hidden-api-checks'
          and option.get('value') == 'false'
      ):
        return True
  except ET.ParseError:
    logging.warning('Failed to parse XML: %s', config_path)
  return False


def _get_not_annotations_from_config(config_path: str) -> List[str]:
  """Parses not-annotation options from the test config.

  Args:
      config_path: The path to the test config file.

  Returns:
      A list of not-annotation strings.
  """
  annotations = []
  if not os.path.exists(config_path):
    return annotations
  try:
    tree = ET.parse(config_path)
    root = tree.getroot()
    for option in root.findall('.//option'):
      if option.get('name') == 'not-annotation':
        val = option.get('value')
        if val:
          annotations.append(val)
  except ET.ParseError:
    logging.warning('Failed to parse XML: %s', config_path)
  return annotations


def _extract_package_and_runner(apk_path: str) -> Tuple[str, str]:
  """Extracts the package name and runner name from the APK.

  Args:
      apk_path: The path to the APK file.

  Returns:
      A tuple containing the package name and runner name.
  """
  if not os.path.exists(apk_path):
    return '', ''

  try:
    cmd = ['aapt', 'dump', 'xmltree', apk_path, 'AndroidManifest.xml']
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
  except FileNotFoundError:
    logging.debug('aapt command not found when identifying APK.')
    return '', ''
  except subprocess.CalledProcessError as e:
    logging.debug('Failed to dump xmltree for %s: %s', apk_path, e)
    return '', ''

  package_name = ''
  runner_name = ''
  current_tag = ''

  for line in result.stdout.splitlines():
    element_match = _XMLTREE_ELEMENT.match(line)
    if element_match:
      current_tag = element_match.group(2)
      continue

    attr_match = _XMLTREE_ATTR.match(line)
    if attr_match:
      name, value = attr_match.group(1), attr_match.group(2)
      value = value.strip('"\'')
      # After finding a line like 'E: manifest', we are targeting finding the package name.
      if current_tag == 'manifest' and name == 'package':
        package_name = value
      # After finding a line like 'E: instrumentation', we are targeting finding the runner name.
      elif (
          current_tag == 'instrumentation'
          and 'android:name' in name
          and not runner_name
      ):
        runner_name = value

      if package_name and runner_name:
        break

  return package_name, runner_name


def _get_instrumentation_runner_from_apk(
    apk_path: str,
) -> 'InstrumentationTestFastRunner | None':
  """Gets an InstrumentationTestFastRunner from an APK.

  Args:
      apk_path: The path to the APK file.

  Returns:
      An InstrumentationTestFastRunner instance if successful and valid, None
      otherwise.
  """
  package, runner = _extract_package_and_runner(apk_path)
  if not package or not runner:
    return None
  return InstrumentationTestFastRunner(package, runner)


def _group_filters_by_module(test_infos: List[test_info.TestInfo]) -> dict:
  """Extract and parse filters.

  Args:
      test_infos: A list of test information.

  Returns:
      A dictionary mapping module names to lists of test filter strings.
  """
  module_filters = {}
  flat_test_infos = atest_utils.flatten_test_infos(test_infos)

  for info in flat_test_infos:
    filters = info.data.get(constants.TI_FILTER, frozenset())
    module_filters[info.test_name] = []
    for tf in filters:
      module_filters[info.test_name].extend(tf.to_list_of_tf_strings())

  return module_filters


def _run_single_module(
    module_name: str,
    tf_strings: List[str],
    primary_abi: str,
    out_dir: str,
    should_install: bool,
) -> int:
  """Execute fast run for a single module.

  Args:
      module_name: The name of the module.
      tf_strings: A list of test filter strings.
      primary_abi: The primary ABI.
      out_dir: The output directory.

  Returns:
      ExitCode.SUCCESS if the fast run completes successfully,
      ExitCode.TEST_FAILURE if the fast run fails.
  """
  apk_path = _get_apk_path(module_name, out_dir, primary_abi)
  if not apk_path:
    return ExitCode.TEST_FAILURE

  runner = _get_instrumentation_runner_from_apk(apk_path)
  if not runner:
    atest_utils.print_and_log_error(
        f'Aborted: {module_name} is not an instrumentation test (no runner'
        ' found).'
    )
    return ExitCode.TEST_FAILURE

  if should_install:
    if not install_apk(apk_path, module_name):
      return ExitCode.TEST_FAILURE

  config_path = _get_config_path(module_name, out_dir, apk_path)
  disable_hidden_api_checks = _is_hidden_api_checks_disabled(config_path)
  logging.debug(
      'disable_hidden_api_checks for %s: %s',
      module_name,
      disable_hidden_api_checks,
  )

  test_class = ','.join(dict.fromkeys(tf_strings))

  try:
    runner.run(
        test_class=test_class,
        abi=primary_abi,
        disable_hidden_api_checks=disable_hidden_api_checks,
        config_path=config_path,
    )
  except subprocess.CalledProcessError as e:
    atest_utils.print_and_log_error(f'Fast run failed for {module_name}: {e}')
    return ExitCode.TEST_FAILURE

  return ExitCode.SUCCESS


def _get_apk_path(
    module_name: str, out_dir: str | None = None, primary_abi: str | None = None
) -> str | None:
  """Get the APK path and verify it exists.

  Args:
      module_name: The name of the module.
      out_dir: The output directory.
      primary_abi: The primary ABI.

  Returns:
      The path to the APK file if it exists, None otherwise.
  """
  if not out_dir:
    out_dir = os.environ.get('ANDROID_PRODUCT_OUT')
    if not out_dir:
      return None
  if not primary_abi:
    primary_abi = _get_primary_abi()
    if not primary_abi:
      return None

  apk_filename = f'{module_name}.apk'
  apk_path = os.path.join(
      out_dir, 'testcases', module_name, primary_abi, apk_filename
  )
  logging.debug('apk_path: %s', apk_path)

  if not os.path.exists(apk_path):
    # Fallback search if the APK is located under an ABI prefix alias (e.g. 'arm64' instead of 'arm64-v8a') or directly in module root.
    for alt_sub in (primary_abi.split('-')[0], ''):
      alt_path = (
          os.path.join(out_dir, 'testcases', module_name, alt_sub, apk_filename)
          if alt_sub
          else os.path.join(out_dir, 'testcases', module_name, apk_filename)
      )
      if os.path.exists(alt_path):
        return alt_path
    if atest_configs.GLOBAL_ARGS and atest_configs.GLOBAL_ARGS.fast_run:
      atest_utils.print_and_log_error(
          f'APK not found for {module_name} at {apk_path}'
      )
    return None
  return apk_path


def _get_config_path(module_name: str, out_dir: str, apk_path: str) -> str:
  """Get the test config file path.

  Args:
      module_name: The name of the module.
      out_dir: The output directory.
      apk_path: The path to the APK file.

  Returns:
      The path to the test config file if it exists, None otherwise.
  """
  config_path = os.path.join(
      out_dir, 'testcases', module_name, f'{module_name}.config'
  )
  if not os.path.exists(config_path):
    config_path = os.path.join(
        os.path.dirname(apk_path), f'{module_name}.config'
    )
  return config_path
