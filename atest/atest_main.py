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

"""Command line utility for running Android tests through TradeFederation.

atest helps automate the flow of building test modules across the Android
code base and executing the tests via the TradeFederation test harness.

atest is designed to support any test types that can be ran by TradeFederation.
"""

# pylint: disable=too-many-lines

from __future__ import annotations

import abc
import argparse
import collections
import dataclasses
import enum
import functools
import itertools
import logging
import multiprocessing
import os
import pathlib
import platform
import queue
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from atest import arg_parser
from atest import atest_configs
from atest import atest_execution_info
from atest import atest_utils
from atest import banner
from atest import bug_detector
from atest import cli_translator
from atest import constants
from atest import device_update
from atest import instrumentation_test_fast_run
from atest import module_info
from atest import result_reporter
from atest import rollout_control
from atest import test_runner_handler
from atest.atest_enum import DetectType
from atest.atest_enum import EarlyDeviceCheckCacheStat
from atest.atest_enum import ExitCode
from atest.atest_enum import FastRunSupportStat
from atest.atest_enum import ModuleInfoAutoRebuildTriggerStat
from atest.atest_execution_info import create_symlink_to_result
from atest.coverage import coverage
from atest.crystalball import perf_mode
from atest.metrics import metrics
from atest.metrics import metrics_base
from atest.metrics import metrics_utils
from atest.test_finders import test_finder_utils
from atest.test_finders import test_info
from atest.test_finders.smart_test_finder import smart_test_finder
from atest.test_runner_invocation import TestRunnerInvocation
from atest.tools import fetch_artifact
from atest.tools import indexing
from atest.tools import start_avd as avd

EXPECTED_VARS = frozenset([
    constants.ANDROID_BUILD_TOP,
    'ANDROID_TARGET_OUT_TESTCASES',
    constants.ANDROID_OUT,
])
TEST_RUN_DIR_PREFIX = '%Y%m%d_%H%M%S'
CUSTOM_ARG_FLAG = '--'
OPTION_NOT_FOR_TEST_MAPPING = (
    'Option "{}" does not work for running tests in TEST_MAPPING files'
)

DEVICE_TESTS = 'tests that require device'
HOST_TESTS = 'tests that do NOT require device'
END_OF_OPTION = '--'
# Conditions that atest should exit without sending result to metrics.
EXIT_CODES_BEFORE_TEST = [
    ExitCode.ENV_NOT_SETUP,
    ExitCode.TEST_NOT_FOUND,
    ExitCode.OUTSIDE_ROOT,
    ExitCode.AVD_CREATE_FAILURE,
    ExitCode.AVD_INVALID_ARGS,
]

# Stdout print prefix for results directory. May be used in integration tests.
_RESULTS_DIR_PRINT_PREFIX = 'Atest results and logs directory: '
# Log prefix for dry-run run command. May be used in integration tests.
_DRY_RUN_COMMAND_LOG_PREFIX = 'Internal run command from dry-run: '
_SMART_TEST_SELECTION_FLAG = '--sts'


@enum.unique
class DeviceCheckStage(enum.Enum):
  """Enum representing the stages of device checking."""

  EARLY = 'early'
  PRE_BUILD = 'pre_build'
  PRE_TEST = 'pre_test'


# Global variable tracking if the early device check has successfully passed.
_early_device_check_succeeded = False


class _StreamToLogger:
  """A file like class to that redirect writes to a printer and logger."""

  def __init__(self, logger, log_level, printer, silent_mode=False):
    self._logger = logger
    self._log_level = log_level
    if silent_mode:
      self._printer = open(os.devnull, 'w')
    else:
      self._printer = printer
    self._buffers = []

  def write(self, buf: str) -> None:
    self._printer.write(buf)
    if not buf:
      return
    full_str = ''.join(self._buffers) + buf
    self._buffers.clear()
    lines = full_str.split('\n')
    for line in lines[:-1]:
      self._logger.log(self._log_level, line)
    if lines[-1]:
      self._buffers.append(lines[-1])

  def flush(self) -> None:
    self._printer.flush()


@dataclasses.dataclass
class Steps:
  """A dataclass that stores enabled steps."""

  build: bool
  install: bool
  test: bool


def parse_steps(args: argparse.Namespace) -> Steps:
  """Return Steps object.

  Args:
      args: an argparse.Namespace object.

  Returns:
      Step object that stores the boolean of build, install and test.
  """
  # Implicitly running 'build', 'install' and 'test' when args.steps is None.
  if not args.steps:
    return Steps(build=True, install=True, test=True)
  build = constants.BUILD_STEP in args.steps
  test = constants.TEST_STEP in args.steps
  install = constants.INSTALL_STEP in args.steps
  if install and not test:
    atest_utils.print_and_log_warning(
        'Installing without test step is currently not '
        'supported; Atest will proceed testing!'
    )
    test = True
  return Steps(build=build, install=install, test=test)


def _get_args_from_config():
  """Get customized atest arguments in the config file.

  If the config has not existed yet, atest will initialize an example
  config file for it without any effective options.

  Returns:
      A tuple of (list of args, bool if args were ignored).
  """
  config_path = atest_utils.get_config_folder().joinpath('config')
  config_path.parent.mkdir(parents=True, exist_ok=True)
  if not config_path.is_file():
    config_path.write_text(constants.ATEST_EXAMPLE_ARGS, encoding='utf8')
    return [], False

  logging.info(f'Reading config: {config_path}')
  args = []
  has_ignored_args = False
  for entry in config_path.read_text(encoding='utf8').splitlines():
    # Process argument that contains whitespaces and comments.
    # e.g. ["--serial foo # comment"] -> ["--serial", "foo"]
    split_arg_in_line = shlex.split(entry, comments=True)

    # Strip test name/path.
    if split_arg_in_line and split_arg_in_line[0].startswith('-'):
      if END_OF_OPTION in split_arg_in_line:
        has_ignored_args = True
        print(
            f'Line {atest_utils.mark_yellow(entry.strip())} contains '
            f'{END_OF_OPTION} and will be ignored.'
        )
      else:
        args.extend(split_arg_in_line)
  return args, has_ignored_args


def _parse_args(argv: list[str]) -> argparse.Namespace:
  """Parse command line arguments.

  Args:
      argv: A list of arguments.

  Returns:
      A Namespace holding parsed args
  """
  # Store everything after '--' in custom_args.
  if CUSTOM_ARG_FLAG in argv:
    custom_args_index = argv.index(CUSTOM_ARG_FLAG)
    pruned_argv = argv[:custom_args_index]
    custom_args = argv[custom_args_index + 1 :]
  else:
    pruned_argv = argv
    custom_args = []
  args = arg_parser.parse_args(pruned_argv)
  for arg in custom_args:
    logging.debug('Quoting regex argument %s', arg)
    args.custom_args.append(atest_utils.quote(arg))

  return args


def _configure_logging(results_dir: str):
  """Configure the logger.

  Args:
      results_dir: A directory which stores the ATest execution information.
  """
  log_fmat = '%(asctime)s %(filename)s:%(lineno)s:%(levelname)s: %(message)s'
  date_fmt = '%Y-%m-%d %H:%M:%S'
  log_path = os.path.join(results_dir, 'atest.log')

  logging.basicConfig(
      filename=log_path,
      level=logging.DEBUG,
      format=log_fmat,
      datefmt=date_fmt,
      force=True,
  )
  logger = logging.getLogger('')

  stdout_log_level = 25
  stderr_log_level = 45
  logging.addLevelName(stdout_log_level, 'STDOUT')
  logging.addLevelName(stderr_log_level, 'STDERR')
  sys.stdout = _StreamToLogger(
      logger,
      stdout_log_level,
      sys.stdout,
      silent_mode=atest_utils.is_agentic_invocation(),
  )
  sys.stderr = _StreamToLogger(
      logger, stderr_log_level, sys.stderr, silent_mode=False
  )


def _missing_environment_variables():
  """Verify the local environment has been set up to run atest.

  Returns:
      List of strings of any missing environment variables.
  """
  missing = sorted(x for x in EXPECTED_VARS if not os.environ.get(x))
  if missing:
    atest_utils.print_and_log_error(
        "Local environment doesn't appear to have been "
        'initialized. Did you remember to run lunch? Expected '
        'Environment Variables: %s.',
        missing,
    )
  return missing


def make_test_run_dir() -> str:
  """Make the test run dir in ATEST_RESULT_ROOT.

  Returns:
      A string of the dir path.
  """
  os.makedirs(constants.ATEST_RESULT_ROOT, exist_ok=True)
  ctime = time.strftime(TEST_RUN_DIR_PREFIX, time.localtime())
  test_result_dir = tempfile.mkdtemp(
      prefix=f'{ctime}_', dir=constants.ATEST_RESULT_ROOT
  )
  print(_RESULTS_DIR_PRINT_PREFIX + test_result_dir)

  current_symlink = create_symlink_to_result(test_result_dir, 'CURRENT')
  print(f'Or use: {current_symlink}')
  return test_result_dir


_ARG_TO_CONST_MAP = {
    'all_abi': constants.ALL_ABI,
    'annotation_filter': constants.ANNOTATION_FILTER,
    'collect_tests_only': constants.COLLECT_TESTS_ONLY,
    'experimental_coverage': constants.COVERAGE,
    'custom_args': constants.CUSTOM_ARGS,
    'device_only': constants.DEVICE_ONLY,
    'disable_teardown': constants.DISABLE_TEARDOWN,
    'disable_upload_result': constants.DISABLE_UPLOAD_RESULT,
    'dry_run': constants.DRY_RUN,
    'host': constants.HOST,
    'instant': constants.INSTANT,
    'iterations': constants.ITERATIONS,
    'request_upload_result': constants.REQUEST_UPLOAD_RESULT,
    'rerun_until_failure': constants.RERUN_UNTIL_FAILURE,
    'retry_any_failure': constants.RETRY_ANY_FAILURE,
    'serial': constants.SERIAL,
    'sharding': constants.SHARDING,
    'test_filter': constants.TEST_FILTER,
    'test_timeout': constants.TEST_TIMEOUT,
    'tf_debug': constants.TF_DEBUG,
    'tf_template': constants.TF_TEMPLATE,
    'user_type': constants.USER_TYPE,
    'verbose': constants.VERBOSE,
    'run_in_compatibility_mode': constants.RUN_IN_COMPATIBILITY_MODE,
    'wait_for_debugger': constants.WAIT_FOR_DEBUGGER,
    'use_tf_min_base_template': constants.USE_TF_MIN_BASE_TEMPLATE,
    'smart_test_selection': constants.SMART_TEST_SELECTION,
    'class_level_report': constants.CLASS_LEVEL_REPORT,
}


def get_extra_args(args) -> dict[str, str]:
  """Get extra args for test runners.

  Args:
      args: arg parsed object.

  Returns:
      Dict of extra args for test runners to utilize.
  """
  extra_args = {}
  if not parse_steps(args).install:
    extra_args[constants.DISABLE_INSTALL] = None
  if args.test_build_target and (args.test_branch or args.test_build_id):
    extra_args[constants.SKIP_BUILDING_TEST] = True
  missing_args = set(_ARG_TO_CONST_MAP).difference(vars(args))
  if missing_args:
    raise AttributeError(
        f'{type(args).__name__} object has no attribute {sorted(missing_args)}'
    )
  extra_args.update({
      const_name: arg_value
      for arg_name, const_name in _ARG_TO_CONST_MAP.items()
      if (arg_value := getattr(args, arg_name, None))
  })
  return extra_args


def _validate_exec_mode(
    args, test_infos: list[test_info.TestInfo], host_tests=None
):
  """Validate all test execution modes are not in conflict.

  Exit the program with INVALID_EXEC_MODE code if the desired is a host-side
  test but the given is a device-side test.

  If the given is a host-side test and not specified `args.host`, forcibly
  set `args.host` to True.

  Args:
      args: parsed args object.
      test_infos: a list of TestInfo objects.
      host_tests: True if all tests should be deviceless, False if all tests
        should be device tests. Default is set to None, which means tests can be
        either deviceless or device tests.
  """
  all_device_modes = {x.get_supported_exec_mode() for x in test_infos}
  err_msg = None
  device_only_test_detected = constants.DEVICE_TEST in all_device_modes
  host_only_test_detected = constants.DEVICELESS_TEST in all_device_modes
  # In the case of '$atest <device-only> --host', exit.
  if (host_tests or args.host) and device_only_test_detected:
    device_only_tests = sorted(
        x.test_name
        for x in test_infos
        if x.get_supported_exec_mode() == constants.DEVICE_TEST
    )
    err_msg = (
        'Specified --host, but the following tests are device-only:\n  '
        f'{"\n  ".join(device_only_tests)}\n'
        'Please remove the --host option when running device-only tests.'
    )
  # In the case of '$atest <host-only> <device-only> --host' or
  # '$atest <host-only> <device-only>', exit.
  elif (
      host_only_test_detected
      and device_only_test_detected
      and not args.smart_test_selection
  ):
    err_msg = 'There are host-only and device-only tests in command.'
  elif host_tests is False and host_only_test_detected:
    err_msg = 'There are host-only tests in command.'
  if err_msg:
    atest_utils.print_and_log_error(err_msg)
    metrics_utils.send_exit_event(ExitCode.INVALID_EXEC_MODE, logs=err_msg)
    sys.exit(ExitCode.INVALID_EXEC_MODE)
  # The 'adb' may not be available for the first repo sync or a clean build;
  # run `adb devices` in the build step again.
  if atest_utils.has_command('adb'):
    _validate_adb_devices(args, test_infos, stage=DeviceCheckStage.PRE_BUILD)
  # In the case of '$atest <host-only>', we add --host to run on host-side.
  # The option should only be overridden if `host_tests` is not set.
  if not args.host and host_tests is None and not device_only_test_detected:
    logging.debug('Appending "--host" for a deviceless test...')
    args.host = host_only_test_detected


def _validate_adb_devices(
    args, test_infos, stage: DeviceCheckStage = DeviceCheckStage.PRE_BUILD
) -> bool:
  """Validate the availability of connected devices via adb command.

  Exit the program with error code if device tests are requested but no device
  is found.

  Args:
      args: parsed args object.
      test_infos: A list of TestInfo objects.
      stage: The stage of device check. Default to PRE_BUILD.

  Returns:
      bool: True if the check passes (or is bypassed/deferred), False if device
            is offline/missing during EARLY/PRE_BUILD stage.
  """
  # No need to check device availability if the user does not acquire to test.
  if not parse_steps(args).test:
    return True
  if args.no_checking_device:
    return True
  if _early_device_check_succeeded and stage != DeviceCheckStage.EARLY:
    logging.debug('Skipping device check as it was verified early.')
    return True
  all_device_modes = {x.get_supported_exec_mode() for x in test_infos}
  # Only block testing if it is a device test.
  if constants.DEVICE_TEST in all_device_modes:
    device_tests = [
        x.test_name
        for x in test_infos
        if x.get_supported_exec_mode() != constants.DEVICELESS_TEST
    ]


    device_not_found = (
        not any((args.host, args.start_avd, args.acloud_create))
        and not atest_utils.get_adb_devices()
    )
    device_offline = False
    if not device_not_found and atest_utils.are_all_devices_offline():
      device_offline = True

    if device_not_found or device_offline:
      if device_not_found:
        err_msg = (
            f'{", ".join(device_tests)} require a device but no device is connected.'
        )
        exit_code = ExitCode.DEVICE_NOT_FOUND
      else:
        err_msg = (
            f'{", ".join(device_tests)} require a device but all devices are offline.'
        )
        metrics.LocalDetectEvent(detect_type=DetectType.DEVICE_OFFLINE, result=1)
        exit_code = ExitCode.DEVICE_OFFLINE

      if stage == DeviceCheckStage.PRE_TEST:

        atest_utils.colorful_print(
            f'\nWARNING: {err_msg}',
            constants.RED
        )
        prompt_msg = '\nPress "y" to proceed anyway, any other key to exit: '
        if not _prompt_y_to_proceed(
            atest_utils.colorize(prompt_msg, constants.YELLOW)
        ):
          _handle_no_device_error(err_msg, exit_code)
      else:
        # EARLY or PRE_BUILD stage
        args.build_output = atest_utils.BuildOutputMode.LOGGED
        atest_utils.update_build_env({
            'BUILD_OUTPUT_MODE': atest_utils.BuildOutputMode.LOGGED.value,
        })
        atest_utils.colorful_print(
            f'\nWARNING: {err_msg}',
            constants.RED
        )
        atest_utils.colorful_print(
            'Please prepare the device before the testing phase.\n',
            constants.RED
        )
        return False

  return True


def _prompt_y_to_proceed(msg: str) -> bool:
  """Prompts the user to press 'y' to proceed, without waiting for enter."""
  print(msg, end='', flush=True)

  if not sys.stdin.isatty():
    # Fallback for non-interactive terminals
    try:
      return input().strip().lower() == 'y'
    except (IOError, EOFError):
      return False

  try:
    import termios
    import tty

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
      tty.setraw(fd)
      ch = sys.stdin.read(1)
    finally:
      termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    print(ch) # Echo the character
    return ch.lower() == 'y'
  except Exception:
    # Fallback if termios/tty fail
    try:
      return input().strip().lower() == 'y'
    except (IOError, EOFError):
      return False


def _handle_no_device_error(err_msg, exit_code):
  """Handles device related errors by logging, printing, and exiting."""
  atest_utils.colorful_print(err_msg, constants.RED)
  logging.debug(atest_utils.mark_red(constants.REQUIRE_DEVICES_MSG))
  metrics_utils.send_exit_event(exit_code, logs=err_msg)
  sys.exit(exit_code)


def _validate_tm_tests_exec_mode(
    args: argparse.Namespace,
    device_test_infos: list[test_info.TestInfo],
    host_test_infos: list[test_info.TestInfo],
):
  """Validate all test execution modes are not in conflict.

  Validate the tests' platform variant setting. For device tests, exit the
  program if any test is found for host-only. For host tests, exit the
  program if any test is found for device-only.

  Args:
      args: parsed args object.
      device_test_infos: TestInfo instances for device tests.
      host_test_infos: TestInfo instances for host tests.
  """

  # No need to verify device tests if atest command is set to only run host
  # tests.
  if device_test_infos and not args.host:
    _validate_exec_mode(args, device_test_infos, host_tests=False)
  if host_test_infos:
    _validate_exec_mode(args, host_test_infos, host_tests=True)


def _has_valid_test_mapping_args(args):
  """Validate test mapping args.

  Not all args work when running tests in TEST_MAPPING files. Validate the
  args before running the tests.

  Args:
      args: parsed args object.

  Returns:
      True if args are valid
  """
  is_test_mapping = atest_utils.is_test_mapping(args)
  metrics.LocalDetectEvent(
      detect_type=DetectType.IS_TEST_MAPPING, result=int(is_test_mapping)
  )
  if not is_test_mapping:
    return True
  options_to_validate = [
      (args.annotation_filter, '--annotation-filter'),
  ]
  for arg_value, arg in options_to_validate:
    if arg_value:
      atest_utils.print_and_log_error(
          atest_utils.mark_red(
              f'Option "{arg}" does not work for running tests in TEST_MAPPING'
              ' files'
          )
      )
      return False
  return True


def is_from_test_mapping(test_infos):
  """Check that the test_infos came from TEST_MAPPING files.

  Args:
      test_infos: A set of TestInfos.

  Returns:
      True if the test infos are from TEST_MAPPING files.
  """
  return next(iter(test_infos)).from_test_mapping


def _split_test_mapping_tests(test_infos):
  """Split Test Mapping tests into 2 groups: device tests and host tests.

  Args:
      test_infos: A set of TestInfos.

  Returns:
      A tuple of (device_test_infos, host_test_infos), where
      device_test_infos: A set of TestInfos for tests that require device.
      host_test_infos: A set of TestInfos for tests that do NOT require
          device.
  """
  assert is_from_test_mapping(test_infos)
  host_test_infos = set()
  device_test_infos = set()
  for info in test_infos:
    if info.host:
      host_test_infos.add(info)
    else:
      device_test_infos.add(info)
  return device_test_infos, host_test_infos


def _exclude_modules_in_targets(build_targets):
  """Method that excludes MODULES-IN-* targets.

  Args:
      build_targets: A set of build targets.

  Returns:
      A set of build targets that excludes MODULES-IN-*.
  """
  logging.debug(
      'Will exclude all "%s*" from the build targets.', constants.MODULES_IN
  )
  modules_to_exclude = {
      t for t in build_targets if t.startswith(constants.MODULES_IN)
  }
  for target in modules_to_exclude:
    logging.debug('Ignore %s.', target)
  return build_targets - modules_to_exclude


def get_device_count_config(test_infos, mod_info):
  """Get the amount of desired devices from the test config.

  Args:
      test_infos: A set of TestInfo instances.
      mod_info: ModuleInfo object.

  Returns: the count of devices in test config. If there are more than one
           configs, return the maximum.
  """
  max_count = 0
  for tinfo in test_infos:
    test_config, _ = test_finder_utils.get_test_config_and_srcs(tinfo, mod_info)
    if test_config:
      devices = atest_utils.get_config_device(test_config)
      if devices:
        max_count = max(len(devices), max_count)
  return max_count


def has_set_sufficient_devices(
    required_amount: int, serial: list[str] = None
) -> bool:
  """Detect whether sufficient device serial is set for test."""
  if not serial or required_amount <= 0:
    return True

  if len(serial) < required_amount:
    atest_utils.colorful_print(
        f'The test requires {required_amount} devices, '
        f'but {len(serial)} were given.',
        constants.RED,
    )
    return False
  return True


def setup_metrics_tool_name(no_metrics: bool = False):
  """Setup tool_name and sub_tool_name for MetricsBase."""
  if (
      not no_metrics
      and metrics_base.MetricsBase.user_type == metrics_base.INTERNAL_USER
  ):
    metrics_utils.print_data_collection_notice()

    USER_FROM_TOOL = os.getenv(constants.USER_FROM_TOOL)
    metrics_base.MetricsBase.tool_name = (
        USER_FROM_TOOL if USER_FROM_TOOL else constants.TOOL_NAME
    )

    USER_FROM_SUB_TOOL = os.getenv(constants.USER_FROM_SUB_TOOL)
    metrics_base.MetricsBase.sub_tool_name = (
        USER_FROM_SUB_TOOL if USER_FROM_SUB_TOOL else constants.SUB_TOOL_NAME
    )


def _get_last_launch_target() -> tuple[str, bool, bool]:
  """Check if the lunch target has changed and return details.

  Returns:
      tuple of (last_launch_target, is_known_changed, is_known_unchanged)
  """
  if (
      'TARGET_PRODUCT' not in os.environ
      or 'TARGET_BUILD_VARIANT' not in os.environ
  ):
    return '', False, False
  current_launch_target = (
      f"{os.getenv('TARGET_PRODUCT')}-{os.getenv('TARGET_BUILD_VARIANT')}"
  )
  cache_root = atest_utils.get_cache_root()
  if not cache_root:
    logging.debug('Cache root is not available. Skipping target check.')
    return '', False, False
  target_file = os.path.join(cache_root, 'last_launch_target.txt')
  if not os.path.exists(target_file):
    logging.debug('Target file does not exist. Treating as not changed.')
    return '', False, False
  try:
    last_launch_target = pathlib.Path(target_file).read_text().strip()
    if last_launch_target != current_launch_target:
      logging.debug(
          'Target changed from %s to %s',
          last_launch_target,
          current_launch_target,
      )
      return last_launch_target, True, False
    return last_launch_target, False, True
  except IOError as e:
    logging.debug('Failed to read target file: %s', e)
    return '', False, False
  return '', False, False


def _save_launch_target_info():
  """Save the current lunch target info."""
  if (
      'TARGET_PRODUCT' not in os.environ
      or 'TARGET_BUILD_VARIANT' not in os.environ
  ):
    return
  current_launch_target = (
      f"{os.getenv('TARGET_PRODUCT')}-{os.getenv('TARGET_BUILD_VARIANT')}"
  )
  cache_root = atest_utils.get_cache_root()
  if not cache_root:
    logging.debug('Cache root is not available. Cannot save target info.')
    return
  os.makedirs(cache_root, exist_ok=True)
  target_file = os.path.join(cache_root, 'last_launch_target.txt')
  try:
    pathlib.Path(target_file).write_text(current_launch_target)
    logging.debug('Saved target info: %s', current_launch_target)
  except IOError as e:
    logging.debug('Failed to save target file: %s', e)


class _AtestMain:
  """Entry point of atest script."""

  def __init__(
      self,
      argv: list[str],
  ):
    """Initializes the _AtestMain object.

    Args:
        argv: A list of command line arguments.
    """
    self._argv: list[str] = argv

    self._banner_printer: banner.BannerPrinter = None
    self._steps: Steps = None
    self._results_dir: str = None
    self._mod_info: module_info.ModuleInfo = None
    self._use_fast_run: bool = False
    self._test_infos: list[test_info.TestInfo] = None
    self._test_execution_plan: _TestExecutionPlan = None

    self._acloud_proc: subprocess.Popen = None
    self._acloud_report_file: str = None
    self._test_info_loading_duration: float = 0
    self._build_duration: float = 0
    self._module_info_rebuild_required: bool = False
    self._is_out_clean_before_module_info_build: bool = False
    self._invocation_begin_time: float = None
    self._early_check_queue: multiprocessing.Queue = None
    self._early_check_proc: multiprocessing.Process = None
    self._early_check_error: int | None = None

  def run(self):
    self._results_dir = make_test_run_dir()

    config_args, has_ignored_args = _get_args_from_config()
    if END_OF_OPTION in self._argv:
      end_position = self._argv.index(END_OF_OPTION)
      final_args = [
          *self._argv[1:end_position],
          *config_args,
          *self._argv[end_position:],
      ]
    else:
      final_args = [*self._argv[1:], *config_args]
    has_config_args = final_args != self._argv[1:]
    metrics.LocalDetectEvent(
        detect_type=DetectType.ATEST_CONFIG, result=int(has_config_args)
    )
    if has_config_args:
      print(
          'The actual cmd will be:'
          f' \n\t{atest_utils.mark_cyan("atest " + " ".join(final_args))}\n'
      )
      if has_ignored_args:
        atest_utils.colorful_print(
            'Please correct the config and try again.', constants.YELLOW
        )
        sys.exit(ExitCode.EXIT_BEFORE_MAIN)

    if _SMART_TEST_SELECTION_FLAG in final_args:
      if CUSTOM_ARG_FLAG not in final_args:
        final_args.append(CUSTOM_ARG_FLAG)
      final_args.extend(smart_test_finder.SMART_TEST_SELECTION_CUSTOM_ARGS)

    self._args = _parse_args(final_args)
    atest_configs.GLOBAL_ARGS = self._args
    _configure_logging(self._results_dir)

    logging.debug(
        'Start of atest run. sys.argv: %s, final_args: %s',
        self._argv,
        final_args,
    )
    logging.debug('Atest version: %s', atest_utils.get_atest_version())

    self._steps = parse_steps(self._args)

    self._banner_printer = banner.BannerPrinter.create()

    exit_code = ExitCode.ERROR
    with atest_execution_info.AtestExecutionInfo(
        final_args,
        self._results_dir,
        atest_configs.GLOBAL_ARGS,
        lambda: exit_code,
    ):
      setup_metrics_tool_name(atest_configs.GLOBAL_ARGS.no_metrics)

      logging.debug(
          'Creating atest script with argv: %s\n  results_dir: %s\n  args: %s\n'
          '  run id: %s',
          self._argv,
          self._results_dir,
          self._args,
          metrics.get_run_id(),
      )
      original_android_serial = os.environ.get(constants.ANDROID_SERIAL)
      exit_code = self._run_all_steps()
      if self._args.smart_test_selection:
        # Recover the original ANDROID_SERIAL
        if original_android_serial:
          os.environ[constants.ANDROID_SERIAL] = original_android_serial
        elif constants.ANDROID_SERIAL in os.environ:
          del os.environ[constants.ANDROID_SERIAL]
      detector = bug_detector.BugDetector(final_args, exit_code)
      if exit_code not in EXIT_CODES_BEFORE_TEST:
        metrics.LocalDetectEvent(
            detect_type=DetectType.BUG_DETECTED, result=detector.caught_result
        )

    self._banner_printer.print()

    sys.exit(exit_code)

  def _check_envs_and_args(self) -> int:
    """Validate environment variables and args.

    Returns:
        Exit code if any setup or arg is invalid. None otherwise.
    """
    android_build_top = os.getenv(constants.ANDROID_BUILD_TOP)
    if not android_build_top or android_build_top not in os.getcwd():
      # Not under android root.
      atest_utils.colorful_print(
          f'\nAtest must always work under ${constants.ANDROID_BUILD_TOP}!',
          constants.RED,
      )
      return ExitCode.OUTSIDE_ROOT
    if _missing_environment_variables():
      return ExitCode.ENV_NOT_SETUP
    if not _has_valid_test_mapping_args(self._args):
      return ExitCode.INVALID_TM_ARGS

    if self._args.smart_test_selection:
      if self._args.tests:
        atest_utils.colorful_print(
            'Smart test selection is specified, please remove the specified'
            f' test references: {self._args.tests}',
            constants.RED,
        )
        return ExitCode.INPUT_TEST_REFERENCE_ERROR
      if (
          subprocess.run(
              ['git', 'rev-parse', '--is-inside-work-tree'],
              stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL,
          ).returncode
          != 0
      ):
        atest_utils.colorful_print(
            'Smart test selection must work under a repo',
            constants.RED,
        )
        return ExitCode.OUTSIDE_REPO

    is_test_build_target_present = bool(self._args.test_build_target)
    is_test_branch_or_build_id_present = bool(
        self._args.test_branch or self._args.test_build_id
    )
    if is_test_build_target_present != is_test_branch_or_build_id_present:
      atest_utils.colorful_print(
          'Cross branch testing is enabled. --test_build_target and one of'
          ' either --test_branch or --test_build_id are required.',
          constants.RED,
      )
      return ExitCode.INVALID_CROSS_BRANCH_ARGS

    # Checks whether ANDROID_SERIAL environment variable is set to an empty string.
    if os.environ.get('ANDROID_SERIAL') == '':
      atest_utils.print_and_log_warning(
          'Empty device serial detected in the ANDROID_SERIAL environment'
          ' variable. This may causes unexpected behavior in TradeFed. If not'
          ' targeting a specific device, consider unset the ANDROID_SERIAL'
          ' environment variable. See b/330365573 for details.'
      )

    # Checks whether any empty serial strings exist in the argument array.
    if self._args.serial and not all(self._args.serial):
      atest_utils.print_and_log_warning(
          'Empty device serial specified via command-line argument. This may'
          ' cause unexpected behavior in TradeFed. If not targeting a specific'
          ' device, consider remove the serial argument. See b/330365573 for'
          ' details.'
      )

    return None

  def _update_build_env(self):
    """Updates build environment variables."""
    # Sets coverage environment variables.
    if self._args.experimental_coverage:
      atest_utils.update_build_env(coverage.build_env_vars())

    # Update environment variable dict accordingly to args.build_output
    atest_utils.update_build_env({
        'ANDROID_QUIET_BUILD': 'true',
        'BUILD_OUTPUT_MODE': self._args.build_output.value,
    })

  def _start_acloud_if_requested(self) -> None:
    if not self._args.acloud_create and not self._args.start_avd:
      return
    if not parse_steps(self._args).test:
      print('acloud/avd is requested but ignored because no test is requested.')
      return
    print('Creating acloud/avd...')
    self._acloud_proc, self._acloud_report_file = avd.acloud_create_validator(
        self._results_dir, self._args
    )

  def _check_acloud_status(self) -> int:
    """Checks acloud status if acloud is requested.

    Returns:
        acloud status code. None if no acloud requested.
    """
    if self._acloud_proc:
      self._acloud_proc.join()
      status = avd.probe_acloud_status(
          self._acloud_report_file,
          self._test_info_loading_duration + self._build_duration,
      )
      return status
    return None

  def _start_indexing_if_required(self) -> threading.Thread:
    """Starts indexing if required.

    Returns:
        A thread that runs indexing. None if no indexing is required.
    """
    if not self._steps.build:
      logging.debug("Skip indexing because there's no build required.")
      return None

    if indexing.Indices().has_all_indices():
      no_indexing_args = (
          self._args.dry_run,
          self._args.list_modules,
      )
      if any(no_indexing_args):
        logging.debug(
            'Skip indexing for no_indexing_args=%s.', no_indexing_args
        )
        return None
    else:
      logging.debug(
          'Indexing targets is required because some index files do not exist.'
      )

    logging.debug('Starting to index targets in a background thread.')
    return atest_utils.start_threading(
        indexing.index_targets,
        daemon=True,
    )

  @functools.cache
  def _get_device_update_method(self) -> device_update.AdeviceUpdateMethod:
    """Creates a device update method."""
    return device_update.AdeviceUpdateMethod(
        targets=set(self._args.update_modules or [])
    )

  def _get_device_update_dependencies(self) -> set[str]:
    """Gets device update dependencies.

    Returns:
        A set of dependencies for the device update method.
    """
    if not self._args.update_device or (
        self._test_execution_plan
        and not self._test_execution_plan.requires_device_update()
    ):
      return set()
    return self._get_device_update_method().dependencies()

  def _need_rebuild_module_info(self) -> bool:
    """Method that tells whether we need to rebuild module-info.json or not.

    Returns:
        True for forcely/smartly rebuild, otherwise False without rebuilding.
    """
    # +-----------------+
    # | Explicitly pass |  yes
    # |    '--test'     +-------> False (won't rebuild)
    # +--------+--------+
    #          | no
    #          V
    # +-------------------------+
    # | Explicitly pass         |  yes
    # | '--rebuild-module-info' +-------> True (forcely rebuild)
    # +--------+----------------+
    #          | no
    #          V
    # +-------------------+
    # |    Build files    |  no
    # | integrity is good +-------> True (smartly rebuild)
    # +--------+----------+
    #          | yes
    #          V
    #        False (won't rebuild)
    if not self._steps.build:
      logging.debug('"--test" mode detected, will not rebuild module-info.')
      return False
    if self._args.rebuild_module_info:
      return True
    logging.debug('Examinating the consistency of build files...')
    build_files_changed = not atest_utils.build_files_integrity_is_ok()
    if build_files_changed:
      logging.debug('Found build files were changed.')
    return build_files_changed

  def _load_module_info(self, force_build: bool = False):
    self._is_out_clean_before_module_info_build = not os.path.exists(
        os.environ.get(constants.ANDROID_PRODUCT_OUT, '')
    )
    (
        last_launch_target,
        is_launch_target_known_changed,
        is_launch_target_known_unchanged,
    ) = _get_last_launch_target()
    self._module_info_rebuild_required = (
        force_build
        or is_launch_target_known_changed
        or self._need_rebuild_module_info()
    )
    logging.debug(
        'need_rebuild_module_info returned %s',
        self._module_info_rebuild_required,
    )

    self._mod_info = module_info.load(
        force_build=self._module_info_rebuild_required,
        sqlite_module_cache=self._args.sqlite_module_cache,
    )
    logging.debug('Obtained module info object: %s', self._mod_info)
    if not is_launch_target_known_unchanged:
      _save_launch_target_info()

  def _get_test_infos(
      self, indexing_thread: threading.Thread, force_build: bool = False
  ) -> tuple[list[test_info.TestInfo], float]:
    """Creates a translator and returns the test infos and translate duration."""
    self._load_module_info(force_build)
    translator = cli_translator.CLITranslator(
        mod_info=self._mod_info,
        print_cache_msg=not self._args.clear_cache,
        host=self._args.host,
        indexing_thread=indexing_thread,
    )
    translate_start = time.time()
    test_infos = translator.translate(self._args)
    translate_duration = time.time() - translate_start
    return test_infos, translate_duration

  def _load_test_info_and_execution_plan(self) -> int | None:
    """Loads test info and execution plan.

    Returns:
        Exit code if anything went wrong. None otherwise.
    """
    indexing_thread = self._start_indexing_if_required()

    self._test_infos, translate_duration = self._get_test_infos(indexing_thread)

    if (
        not self._test_infos
        and rollout_control.auto_rebuild_module_info.is_enabled()
    ):
      if self._module_info_rebuild_required:
        metrics.LocalDetectEvent(
            detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
            result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_NOT_TRIGGERED,
        )
      else:
        print()
        print(atest_utils.mark_green('Did you just add a new test file?'))
        print(
            atest_utils.mark_green(
                'Automatically re-trying with module-info rebuilding and'
                ' searching again...'
            )
        )
        metrics.LocalDetectEvent(
            detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
            result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED,
        )
        self._test_infos, translate_time_retry = self._get_test_infos(
            indexing_thread, force_build=True
        )
        translate_duration += translate_time_retry

        if self._test_infos:
          metrics.LocalDetectEvent(
              detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
              result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED_AND_TEST_FOUND,
          )
        else:
          metrics.LocalDetectEvent(
              detect_type=DetectType.MODULE_INFO_AUTO_REBUILD_TRIGGER_STAT,
              result=ModuleInfoAutoRebuildTriggerStat.INITIAL_TEST_NOT_FOUND_AUTO_REBUILT_TRIGGERED_STILL_TEST_NOT_FOUND,
          )

    args_injection_start = time.time()

    _AtestMain._inject_default_arguments_based_on_test_infos(
        self._test_infos, self._args
    )

    # Only check for sufficient devices if not dry run.
    self._args.device_count_config = get_device_count_config(
        self._test_infos, self._mod_info
    )
    if not self._args.dry_run and not has_set_sufficient_devices(
        self._args.device_count_config, self._args.serial
    ):
      return ExitCode.INSUFFICIENT_DEVICES

    self._test_info_loading_duration = (
        time.time() - args_injection_start + translate_duration
    )
    if not self._test_infos:
      return ExitCode.TEST_NOT_FOUND

    self._check_early_device_check_status()
    if self._early_check_error is not None:
      return self._early_check_error

    self._test_execution_plan = _TestExecutionPlan.create(
        args=self._args,
        test_infos=self._test_infos,
        results_dir=self._results_dir,
        mod_info=self._mod_info,
    )

    return None

  @staticmethod
  def _inject_default_arguments_based_on_test_infos(
      test_infos: list[test_info.TestInfo], args: argparse.Namespace
  ) -> None:
    if perf_mode.is_perf_test(test_infos=test_infos):
      perf_mode.set_default_argument_values(args)
      perf_mode.set_custom_arguments_based_on_test_infos(args, test_infos)

  def _handle_list_modules(self) -> int:
    """Print the testable modules for a given suite.

    Returns:
        Exit code.
    """
    self._load_module_info()

    testable_modules = self._mod_info.get_testable_modules(
        self._args.list_modules
    )
    print(
        f'\n{atest_utils.mark_cyan(f"{len(testable_modules)} Testable {self._args.list_modules} modules")}'
    )
    print(atest_utils.delimiter('-'))
    for module in sorted(testable_modules):
      print(f'\t{module}')

    return ExitCode.SUCCESS

  def _handle_dry_run(self) -> int:
    """Only print the commands of the target tests rather than running them.

    Returns:
        Exit code.
    """
    error_code = self._load_test_info_and_execution_plan()
    if error_code is not None:
      return error_code

    print(
        'Would build the following targets: '
        f'{atest_utils.mark_green(str(self._get_build_targets()))}'
    )

    if self._args.test_build_target:
      artifacts_info = {
          'build_target': self._args.test_build_target,
          'branch': self._args.test_branch,
          'build_id': self._args.test_build_id or 'latest',
      }
      print(
          'Would download test artifacts from: '
          f'{atest_utils.mark_green(str(artifacts_info))}'
      )

    for test_runner, tests in test_runner_handler.group_tests_by_test_runners(
        self._test_infos
    ):
      runner = test_runner(
          self._results_dir,
          mod_info=self._mod_info,
          extra_args=self._test_execution_plan.extra_args,
      )
      run_cmds = runner.generate_run_commands(
          tests, self._test_execution_plan.extra_args
      )
      for run_cmd in run_cmds:
        logging.debug(_DRY_RUN_COMMAND_LOG_PREFIX + run_cmd)
        print(f'Would run test via command: {atest_utils.mark_green(run_cmd)}')

    return ExitCode.SUCCESS

  def _update_device_if_requested(self) -> None:
    """Runs the device update step."""
    if not self._args.update_device:
      if self._test_execution_plan.requires_device_update():
        self._banner_printer.register(
            'Tips: If your test requires device update, consider '
            'http://go/atest-single-command to simplify your workflow!'
        )
      return
    if not self._steps.test:
      print(
          'Device update requested but skipped due to running in build only'
          ' mode.'
      )
      return

    if not self._test_execution_plan.requires_device_update():
      atest_utils.colorful_print(
          '\nWarning: Device update ignored because it is not required by '
          'tests in this invocation.',
          constants.YELLOW,
      )
      return

    device_update_start = time.time()
    self._get_device_update_method().update(
        self._test_execution_plan.extra_args.get(constants.SERIAL, [])
    )
    device_update_duration = time.time() - device_update_start
    logging.debug('Updating device took %ss', device_update_duration)
    metrics.LocalDetectEvent(
        detect_type=DetectType.DEVICE_UPDATE_MS,
        result=int(round(device_update_duration * 1000)),
    )

  def _get_build_targets(self) -> set[str]:
    """Gets the build targets."""
    if self._use_fast_run:
      build_targets = instrumentation_test_fast_run.get_build_targets(
          self._test_infos, self._mod_info
      )
    else:
      build_targets = self._test_execution_plan.required_build_targets()

    # Remove MODULE-IN-* from build targets by default.
    if not self._args.use_modules_in:
      build_targets = _exclude_modules_in_targets(build_targets)

    if not build_targets:
      return None

    if self._args.experimental_coverage:
      build_targets.update(coverage.build_modules())

    # Add module-info.json target to the list of build targets to keep the
    # file up to date.
    build_targets.add(module_info.get_module_info_target())

    build_targets |= self._get_device_update_dependencies()
    return build_targets

  def _run_build_step(self) -> int:
    """Runs the build step.

    Returns:
        Exit code if failed. None otherwise.
    """
    # Download additional test artifacts from AB
    if self._args.test_build_target:
      success = fetch_artifact.fetch_artifacts(
          test_infos=self._test_infos,
          build_target=self._args.test_build_target,
          branch=self._args.test_branch,
          build_id=self._args.test_build_id,
      )
      if not success:
        return ExitCode.CROSS_BRANCH_FETCH_FAILURE

    build_targets = self._get_build_targets()
    if not build_targets:
      return None

    # Add the -jx as a build target if user specify it.
    if self._args.build_j:
      build_targets.add(f'-j{self._args.build_j}')

    build_start = time.time()
    success = atest_utils.build(build_targets, results_dir=self._results_dir)

    if not success and (
        not self._args.minimal_build
        or any(not t.supports_minimal_build() for t in self._test_infos)
    ):
      unknown_targets = atest_utils.detect_unknown_targets()

      if unknown_targets:
        print()
        atest_utils.print_and_log_info(
            atest_utils.mark_green(
                f'Detected unknown build targets: {unknown_targets}. '
                'Attempting to recover by deleting stale jars.'
            )
        )
        print()
        metrics.LocalDetectEvent(
            detect_type=DetectType.AUTO_REMOVE_STALE_JARS,
            result=len(unknown_targets),
        )
        host_out = os.environ.get(constants.ANDROID_HOST_OUT)
        if host_out:
          framework_dir = pathlib.Path(host_out) / 'framework'
          deleted_any = False
          for target in unknown_targets:
            stale_jar = framework_dir / f'{target}.jar'
            if stale_jar.is_file():
              logging.debug(f'Deleting stale jar: {stale_jar}')
              stale_jar.unlink()
              deleted_any = True

            stale_hostdex_jar = framework_dir / f'{target}-hostdex.jar'
            if stale_hostdex_jar.is_file():
              logging.debug(f'Deleting stale hostdex jar: {stale_hostdex_jar}')
              stale_hostdex_jar.unlink()
              deleted_any = True

          if deleted_any:
            # Recalculate targets and retry
            build_targets = self._get_build_targets()
            # Add the -jx as a build target if user specify it.
            if self._args.build_j:
              build_targets.add(f'-j{self._args.build_j}')
            atest_utils.print_and_log_info(
                f'Retrying build with targets: {build_targets}'
            )
            success = atest_utils.build(
                build_targets, results_dir=self._results_dir
            )

    self._build_duration = time.time() - build_start
    metrics.BuildFinishEvent(
        duration=metrics_utils.convert_duration(self._build_duration),
        success=success,
        targets=build_targets,
    )
    metrics.LocalDetectEvent(
        detect_type=DetectType.BUILD_TIME_PER_TARGET,
        result=int(round(self._build_duration / len(build_targets))),
    )
    rebuild_module_info = DetectType.NOT_REBUILD_MODULE_INFO
    if self._is_out_clean_before_module_info_build:
      rebuild_module_info = DetectType.CLEAN_BUILD
    elif self._args.rebuild_module_info:
      rebuild_module_info = DetectType.REBUILD_MODULE_INFO
    elif self._module_info_rebuild_required:
      rebuild_module_info = DetectType.SMART_REBUILD_MODULE_INFO
    metrics.LocalDetectEvent(
        detect_type=rebuild_module_info, result=int(round(self._build_duration))
    )
    if not success:
      return ExitCode.BUILD_FAILURE

  def _run_fast_instrumentation_tests(self) -> int:
    """Executes the fast run flow for instrumentation tests."""
    return instrumentation_test_fast_run.execute(
        self._test_infos, self._steps.install
    )

  def _run_test_step(self) -> int:
    """Runs the test step.

    Returns:
        Exit code.
    """
    # Stop calling Tradefed if the tests require a device.
    _validate_adb_devices(self._args, self._test_infos, stage=DeviceCheckStage.PRE_TEST)

    test_start = time.time()
    # Only send duration to metrics when no --build.
    if not self._steps.build:
      _init_and_find = time.time() - self._invocation_begin_time
      logging.debug('Initiation and finding tests took %ss', _init_and_find)
      metrics.LocalDetectEvent(
          detect_type=DetectType.INIT_AND_FIND_MS,
          result=int(round(_init_and_find * 1000)),
      )

    if self._args.test_build_target:
      with fetch_artifact.ArtifactContextManager(
          self._test_infos, self._mod_info, self._args.test_build_target
      ):
        tests_exit_code = self._test_execution_plan.execute()
    else:
      tests_exit_code = self._test_execution_plan.execute()

    if self._args.experimental_coverage:
      coverage.generate_coverage_report(
          self._results_dir,
          self._test_infos,
          self._mod_info,
          self._test_execution_plan.extra_args.get(constants.HOST, False),
          self._args.code_under_test,
      )

    metrics.RunTestsFinishEvent(
        duration=metrics_utils.convert_duration(time.time() - test_start)
    )
    preparation_time = atest_execution_info.preparation_time(test_start)
    if preparation_time:
      # Send the preparation time only if it's set.
      metrics.RunnerFinishEvent(
          duration=metrics_utils.convert_duration(preparation_time),
          success=True,
          runner_name=constants.TF_PREPARATION,
          test=[],
      )

    return tests_exit_code

  def _send_start_event(self) -> None:
    metrics_utils.send_start_event(
        command_line=' '.join(self._argv),
        test_references=self._args.tests,
        cwd=os.getcwd(),
        operating_system=(
            f'{platform.platform()}:{platform.python_version()}/'
            f'{atest_utils.get_manifest_branch(True)}:'
            f'{atest_utils.get_atest_version()}'
        ),
        source_root=os.environ.get('ANDROID_BUILD_TOP', ''),
        hostname=platform.node(),
    )

  def _handle_special_commands(self) -> int | None:
    """Method for special commands such as --version, --history, --list-modules, etc.

    Returns:
        Exit code if a special command was handled. None otherwise.
    """
    if self._args.version:
      print(atest_utils.get_atest_version())
      return ExitCode.SUCCESS
    if self._args.history:
      atest_execution_info.print_test_result(
          constants.ATEST_RESULT_ROOT, self._args.history
      )
      return ExitCode.SUCCESS
    if self._args.latest_result:
      atest_execution_info.print_test_result_by_path(
          constants.LATEST_RESULT_FILE
      )
      return ExitCode.SUCCESS

    if self._args.list_modules:
      return self._handle_list_modules()

    if self._args.dry_run:
      return self._handle_dry_run()

    return None

  def _check_early_device_check_status(self):
    """Checks the early device check process status."""
    if self._early_check_queue is None:
      return

    global _early_device_check_succeeded

    try:
      while not self._early_check_queue.empty():
        status = self._early_check_queue.get_nowait()
        if status is True:
          logging.debug(
              'Early device check succeeded. Skipping subsequent device checks.'
          )
          _early_device_check_succeeded = True
        elif status is False:
          logging.debug(
              'Early device check failed (device offline/missing). Setting build output to LOGGED.'
          )
          self._args.build_output = atest_utils.BuildOutputMode.LOGGED
          self._update_build_env()
        elif isinstance(status, int):
          self._early_check_error = status
    except queue.Empty:
      pass

  def _perform_early_device_check(self) -> int | None:
    """Performs an early device check if required.

    Returns:
        Exit code if devices are required but not available. None if the check
        passes or is deferred.
    """
    skip_early_check = any([
        self._args.host,
        not self._steps.test,
        self._args.no_checking_device,
        self._args.collect_tests_only,
        self._args.host_unit_test_only,
        self._args.clear_cache,
    ])
    if skip_early_check:
      logging.debug('Skipping early device check due to arguments.')
      return None

    if self._args.tests:
      cached_test_infos = []
      all_tests_cached = True

      for test_ref in self._args.tests:
        logging.debug('Loading test info cache for %s', test_ref)
        test_infos = atest_utils.load_test_info_cache(test_ref)
        if test_infos:
          cached_test_infos.extend(test_infos)
        else:
          all_tests_cached = False

      if cached_test_infos:
        logging.debug('Using cached test infos for early device check.')
        if not _validate_adb_devices(
            self._args, cached_test_infos, stage=DeviceCheckStage.EARLY
        ):
          return False
        if all_tests_cached:
          metrics.LocalDetectEvent(
              detect_type=DetectType.EARLY_DEVICE_CHECK_CACHE_STAT,
              result=EarlyDeviceCheckCacheStat.TEST_INFO_CACHE_HIT,
          )
          return True

    if not atest_utils.get_product_out('module-info.json').is_file():
      logging.debug('No product out found, deferring early device check.')
      return None

    logging.debug('Performing early device check.')
    temp_mod_info = module_info.load(
        force_build=False,
        sqlite_module_cache=self._args.sqlite_module_cache,
    )
    if not temp_mod_info:
      logging.debug('Could not load module info for early check, deferring.')
      return None
    translator = cli_translator.CLITranslator(
        mod_info=temp_mod_info,
        print_cache_msg=False,
        host=self._args.host,
        indexing_thread=None,
        disable_prints=True,
    )
    try:
      temp_test_infos = translator.translate(self._args)
    except EOFError:
      logging.debug(
          'Ambiguous test reference during early device check. Deferring.'
      )
      return None

    if not temp_test_infos:
      logging.debug(
          'No tests found in early translation, deferring device check.'
      )
      metrics.LocalDetectEvent(
          detect_type=DetectType.EARLY_DEVICE_CHECK_CACHE_STAT,
          result=EarlyDeviceCheckCacheStat.CACHE_MISS,
      )
      return None
    else:
      metrics.LocalDetectEvent(
          detect_type=DetectType.EARLY_DEVICE_CHECK_CACHE_STAT,
          result=EarlyDeviceCheckCacheStat.MODULE_INFO_CACHE_HIT,
      )

    if not _validate_adb_devices(self._args, temp_test_infos, stage=DeviceCheckStage.EARLY):
      return False
    return True

  def _async_early_device_check(self, queue: multiprocessing.Queue):
    """Performs an early device check in a separate process."""
    try:
      exit_code = self._perform_early_device_check()
      if exit_code is True:
        queue.put(True)
      elif exit_code is False:
        queue.put(False)
      elif exit_code is not None:
        queue.put(exit_code)
        os.kill(os.getppid(), signal.SIGINT)
    except SystemExit as e:
      queue.put(e.code)
      os.kill(os.getppid(), signal.SIGINT)
    except Exception:
      pass

  def _run_all_steps(self) -> int:
    """Executes the atest script.

    Returns:
        Exit code.
    """
    if self._args.fast_run:
      self._args.minimal_build = True

    self._invocation_begin_time = time.time()

    self._update_build_env()

    invalid_arg_exit_code = self._check_envs_and_args()
    if invalid_arg_exit_code is not None:
      return invalid_arg_exit_code

    self._send_start_event()

    exit_code = self._handle_special_commands()
    if exit_code is not None:
      return exit_code

    self._start_acloud_if_requested()

    if rollout_control.early_device_check.is_enabled():
      self._early_check_queue = multiprocessing.Queue()

      self._early_check_proc = atest_utils.run_multi_proc(
          func=self._async_early_device_check,
          args=(self._early_check_queue,),
      )

    try:
      error_code = self._load_test_info_and_execution_plan()
      self._check_early_device_check_status()
      if self._early_check_error is not None:
        return self._early_check_error
      if error_code is not None:
        return error_code

      self._use_fast_run = self._args.fast_run
      if self._use_fast_run:
        _, not_supported_test_infos = (
            instrumentation_test_fast_run.partition_test_infos_by_fast_run_support(
                self._test_infos, self._mod_info
            )
        )
        if not_supported_test_infos:
          atest_utils.print_and_log_warning(
              'The following tests do not support fast run mode: '
              f"{', '.join([t_info.test_name for t_info in not_supported_test_infos])}"
              '. Falling back to normal mode.'
          )
          self._use_fast_run = False
          metrics.LocalDetectEvent(
              detect_type=DetectType.FAST_RUN_SUPPORT_STAT,
              result=FastRunSupportStat.UNSUPPORTED_AND_REQUESTED,
          )
        else:
          atest_utils.colorful_print(
              '\nRunning tests in fast mode is still experimental, currently'
              " only simple instrumentation tests are supported. If it doesn't"
              ' work as expected please rerun using normal mode and file a bug'
              ' to us.\n',
              constants.YELLOW,
          )
          metrics.LocalDetectEvent(
              detect_type=DetectType.FAST_RUN_SUPPORT_STAT,
              result=FastRunSupportStat.SUPPORTED_AND_REQUESTED,
          )

      if self._steps.build:
        error_code = self._run_build_step()
        if error_code is not None:
          return error_code

      if self._use_fast_run:
        return self._run_fast_instrumentation_tests()

      if not self._use_fast_run:
        if rollout_control.fast_run_banner_display.is_enabled():
          if self._test_infos:
            supported_test_infos, not_supported_test_infos = (
                instrumentation_test_fast_run.partition_test_infos_by_fast_run_support(
                    self._test_infos, self._mod_info
                )
            )
            if supported_test_infos and not not_supported_test_infos:
              self._banner_printer.register(
                  'Tip: Experimental fast run mode is supported for'
                  f' {", ".join(dict.fromkeys(t_info.test_name for t_info in supported_test_infos))}.'
                  ' Try it by adding `--fast-run` to your Atest command. Add'
                  ' `-it` to skip rebuilding the APK or `-t` to also skip apk'
                  ' installation when needed.\n'
              )
              metrics.LocalDetectEvent(
                  detect_type=DetectType.FAST_RUN_SUPPORT_STAT,
                  result=FastRunSupportStat.SUPPORTED_AND_NOT_REQUESTED,
              )
            else:
              metrics.LocalDetectEvent(
                  detect_type=DetectType.FAST_RUN_SUPPORT_STAT,
                  result=FastRunSupportStat.UNSUPPORTED_AND_NOT_REQUESTED,
              )

      acloud_status = self._check_acloud_status()
      if acloud_status:
        return acloud_status

      self._update_device_if_requested()

      global _early_device_check_succeeded
      _early_device_check_succeeded = False

      if self._steps.test and self._run_test_step() != ExitCode.SUCCESS:
        return ExitCode.TEST_FAILURE

      return ExitCode.SUCCESS
    except KeyboardInterrupt:
      if self._early_check_queue is not None:
        try:
          return self._early_check_queue.get(timeout=0.1)
        except queue.Empty:
          pass
      raise
    finally:
      if (
          self._early_check_proc is not None
          and self._early_check_proc.is_alive()
      ):
        self._early_check_proc.terminate()


class _TestExecutionPlan(abc.ABC):
  """Represents how an Atest invocation's tests will execute."""

  @staticmethod
  def create(
      args: argparse.Namespace,
      test_infos: list[test_info.TestInfo],
      results_dir: str,
      mod_info: module_info.ModuleInfo,
  ) -> _TestExecutionPlan:
    """Creates a plan to execute the tests.

    Args:
        args: An argparse.Namespace instance holding parsed args.
        test_infos: A list of instances of TestInfo.
        results_dir: A directory which stores the ATest execution information.
        mod_info: An instance of ModuleInfo.

    Returns:
        An instance of _TestExecutionPlan.
    """

    if is_from_test_mapping(test_infos):
      return _TestMappingExecutionPlan.create(
          args=args,
          test_infos=test_infos,
          results_dir=results_dir,
          mod_info=mod_info,
      )

    return _TestModuleExecutionPlan.create(
        args=args,
        test_infos=test_infos,
        results_dir=results_dir,
        mod_info=mod_info,
    )

  def __init__(
      self,
      args: argparse.Namespace,
      extra_args: dict[str, Any],
      test_infos: list[test_info.TestInfo],
  ):
    self._args = args
    self._extra_args = extra_args
    self._test_infos = test_infos

  @property
  def extra_args(self) -> dict[str, Any]:
    return self._extra_args

  @abc.abstractmethod
  def execute(self) -> ExitCode:
    """Executes all test runner invocations in this plan."""

  @abc.abstractmethod
  def required_build_targets(self) -> set[str]:
    """Returns the list of build targets required by this plan."""

  @abc.abstractmethod
  def requires_device_update(self) -> bool:
    """Checks whether this plan requires device update."""


class _TestMappingExecutionPlan(_TestExecutionPlan):
  """A plan to execute Test Mapping tests."""

  def __init__(
      self,
      args: argparse.Namespace,
      extra_args: dict[str, Any],
      test_infos: list[test_info.TestInfo],
      test_type_to_invocations: dict[str, list[TestRunnerInvocation]],
  ):
    super().__init__(args, extra_args, test_infos)
    self._test_type_to_invocations = test_type_to_invocations

  @staticmethod
  def create(
      args: argparse.Namespace,
      test_infos: list[test_info.TestInfo],
      results_dir: str,
      mod_info: module_info.ModuleInfo,
  ) -> _TestMappingExecutionPlan:
    """Creates an instance of _TestMappingExecutionPlan.

    Args:
        args: An argparse.Namespace instance holding parsed args.
        test_infos: A list of instances of TestInfo.
        results_dir: A directory which stores the ATest execution information.
        mod_info: An instance of ModuleInfo.

    Returns:
        An instance of _TestMappingExecutionPlan.
    """

    device_test_infos, host_test_infos = _split_test_mapping_tests(test_infos)
    _validate_tm_tests_exec_mode(args, device_test_infos, host_test_infos)
    extra_args = get_extra_args(args)

    # TODO: change to another approach that put constants.CUSTOM_ARGS in the
    # end of command to make sure that customized args can override default
    # options.
    # For TEST_MAPPING, set timeout to 600000ms.
    custom_timeout = False
    for custom_args in args.custom_args:
      if '-timeout' in custom_args:
        custom_timeout = True

    if args.test_timeout is None and not custom_timeout:
      extra_args.update({constants.TEST_TIMEOUT: 600000})
      logging.debug(
          'Set test timeout to %sms to align it in TEST_MAPPING.',
          extra_args.get(constants.TEST_TIMEOUT),
      )

    def create_invocations(runner_extra_args, runner_test_infos):
      return test_runner_handler.create_test_runner_invocations(
          test_infos=runner_test_infos,
          results_dir=results_dir,
          mod_info=mod_info,
          extra_args=runner_extra_args,
          minimal_build=args.minimal_build,
      )

    test_type_to_invocations = {}
    if extra_args.get(constants.DEVICE_ONLY):
      atest_utils.colorful_print(
          'Option `--device-only` specified. Skip running deviceless tests.',
          constants.MAGENTA,
      )
    else:
      # `host` option needs to be set to True to run host side tests.
      host_extra_args = extra_args.copy()
      host_extra_args[constants.HOST] = True
      test_type_to_invocations.setdefault(HOST_TESTS, []).extend(
          create_invocations(host_extra_args, host_test_infos)
      )

    if extra_args.get(constants.HOST):
      atest_utils.colorful_print(
          'Option `--host` specified. Skip running device tests.',
          constants.MAGENTA,
      )
    else:
      test_type_to_invocations.setdefault(DEVICE_TESTS, []).extend(
          create_invocations(extra_args, device_test_infos)
      )

    return _TestMappingExecutionPlan(
        args=args,
        extra_args=extra_args,
        test_infos=test_infos,
        test_type_to_invocations=test_type_to_invocations,
    )

  def requires_device_update(self) -> bool:
    return any(
        inv.requires_device_update()
        for inv in itertools.chain.from_iterable(
            self._test_type_to_invocations.values()
        )
    )

  def required_build_targets(self) -> set[str]:
    build_targets = set()
    for invocation in itertools.chain.from_iterable(
        self._test_type_to_invocations.values()
    ):
      build_targets |= invocation.get_test_runner_reqs()

    return build_targets

  def execute(self) -> ExitCode:
    """Run all tests in TEST_MAPPING files.

    Returns:
        Exit code.
    """

    test_results = []
    for test_type, invocations in self._test_type_to_invocations.items():
      tests = list(
          itertools.chain.from_iterable(i.test_infos for i in invocations)
      )
      if not tests:
        continue
      header = f'\nRunning {len(tests)} {test_type}.'
      atest_utils.colorful_print(header, constants.MAGENTA)
      logging.debug('\n'.join(str(info) for info in tests))

      reporter = result_reporter.ResultReporter(
          collect_only=self._extra_args.get(constants.COLLECT_TESTS_ONLY),
          wait_for_debugger=atest_configs.GLOBAL_ARGS.wait_for_debugger,
          args=self._args,
          test_infos=self._test_infos,
      )
      reporter.print_starting_text()

      tests_exit_code = ExitCode.SUCCESS
      for invocation in invocations:
        tests_exit_code |= invocation.run_all_tests(reporter)

      atest_execution_info.AtestExecutionInfo.result_reporters.append(reporter)
      test_results.append((tests_exit_code, reporter, test_type))

    all_tests_exit_code = ExitCode.SUCCESS
    failed_tests = []
    for tests_exit_code, reporter, test_type in test_results:
      atest_utils.colorful_print(
          f'\nResults from {test_type}:', constants.MAGENTA
      )
      result = tests_exit_code | reporter.print_summary()
      if result:
        failed_tests.append(test_type)
      all_tests_exit_code |= result

    # List failed tests at the end as a reminder.
    if failed_tests:
      atest_utils.colorful_print(
          atest_utils.delimiter('=', 30, prenl=1), constants.YELLOW
      )
      atest_utils.colorful_print('\nFollowing tests failed:', constants.MAGENTA)
      for failure in failed_tests:
        atest_utils.colorful_print(failure, constants.RED)

    return all_tests_exit_code


class _TestModuleExecutionPlan(_TestExecutionPlan):
  """A plan to execute the test modules explicitly passed on the command-line."""

  def __init__(
      self,
      args: argparse.Namespace,
      extra_args: dict[str, Any],
      test_infos: list[test_info.TestInfo],
      test_runner_invocations: list[TestRunnerInvocation],
  ):
    super().__init__(args, extra_args, test_infos)
    self._test_runner_invocations = test_runner_invocations

  @staticmethod
  def create(
      args: argparse.Namespace,
      test_infos: list[test_info.TestInfo],
      results_dir: str,
      mod_info: module_info.ModuleInfo,
  ) -> _TestModuleExecutionPlan:
    """Creates an instance of _TestModuleExecutionPlan.

    Args:
        args: An argparse.Namespace instance holding parsed args.
        test_infos: A list of instances of TestInfo.
        results_dir: A directory which stores the ATest execution information.
        mod_info: An instance of ModuleInfo.
        dry_run: A boolean of whether this invocation is a dry run.

    Returns:
        An instance of _TestModuleExecutionPlan.
    """

    if not args.dry_run:
      _validate_exec_mode(args, test_infos)

    # _validate_exec_mode appends --host automatically when pure
    # host-side tests, so re-parsing extra_args is a must.
    extra_args = get_extra_args(args)

    invocations = test_runner_handler.create_test_runner_invocations(
        test_infos=test_infos,
        results_dir=results_dir,
        mod_info=mod_info,
        extra_args=extra_args,
        minimal_build=args.minimal_build,
    )

    return _TestModuleExecutionPlan(
        args=args,
        extra_args=extra_args,
        test_infos=test_infos,
        test_runner_invocations=invocations,
    )

  def requires_device_update(self) -> bool:
    return any(
        inv.requires_device_update() for inv in self._test_runner_invocations
    )

  def required_build_targets(self) -> set[str]:
    build_targets = set()
    for test_runner_invocation in self._test_runner_invocations:
      build_targets |= test_runner_invocation.get_test_runner_reqs()

    return build_targets

  def execute(self) -> ExitCode:

    reporter_kwargs = {
        'collect_only': self.extra_args.get(constants.COLLECT_TESTS_ONLY),
        'wait_for_debugger': atest_configs.GLOBAL_ARGS.wait_for_debugger,
        'args': self._args,
        'test_infos': self._test_infos,
        'class_level_report': self._args.class_level_report,
    }
    if self._args.smart_test_selection:
      reporter_kwargs['class_level_report'] = True
      reporter_kwargs['runner_errors_as_warnings'] = True
    reporter = result_reporter.ResultReporter(**reporter_kwargs)
    reporter.print_starting_text()

    exit_code = ExitCode.SUCCESS
    execution_start_time = time.time()
    for i, invocation in enumerate(self._test_runner_invocations):
      if self._args.smart_test_selection:
        if (
            time.time() - execution_start_time
            > constants.SMART_TEST_EXECUTION_TIME_LIMIT_IN_MINUTES * 60
        ):
          atest_utils.print_and_log_warning(
              'Smart test run out of time limit (%d minutes). Only %d out of %d'
              ' invocation(s) of selected tests were executed',
              constants.SMART_TEST_EXECUTION_TIME_LIMIT_IN_MINUTES,
              i,
              len(self._test_runner_invocations),
          )
          break
      print(
          atest_utils.mark_cyan(
              f'\nRunning Invocation {i + 1} (out of'
              f' {len(self._test_runner_invocations)} invocation(s))...'
          )
      )
      exit_code |= invocation.run_all_tests(reporter)

    atest_execution_info.AtestExecutionInfo.result_reporters.append(reporter)
    return reporter.print_summary() | exit_code


if __name__ == '__main__':
  _AtestMain(sys.argv).run()
