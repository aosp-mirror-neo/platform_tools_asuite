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

"""Early device availability checking and validation module."""

from __future__ import annotations

import argparse
import enum
import logging
import os
import sys

from atest import atest_utils
from atest import cli_translator
from atest import constants
from atest import module_info
from atest.atest_enum import DetectType
from atest.atest_enum import EarlyDeviceCheckCacheStat
from atest.atest_enum import ExitCode
from atest.metrics import metrics
from atest.metrics import metrics_utils
from atest.test_finders import test_info


@enum.unique
class DeviceCheckStage(enum.Enum):
  """Enum representing the stages of device checking."""

  EARLY = 'early'
  PRE_BUILD = 'pre_build'
  PRE_TEST = 'pre_test'


# Global variable tracking if the early device check has successfully passed.
_early_device_check_succeeded = False


def is_early_device_check_succeeded() -> bool:
  """Returns whether the early device check has succeeded."""
  return _early_device_check_succeeded


def set_early_device_check_succeeded(succeeded: bool) -> None:
  """Sets whether the early device check has succeeded."""
  global _early_device_check_succeeded
  _early_device_check_succeeded = succeeded


def validate_adb_devices(
    args: argparse.Namespace,
    test_infos: list[test_info.TestInfo],
    stage: DeviceCheckStage = DeviceCheckStage.PRE_BUILD,
    test_requested: bool = True,
) -> bool:
  """Validate the availability of connected devices via adb command.

  Exit the program with error code if device tests are requested but no device
  is found.

  Args:
      args: parsed args object.
      test_infos: A list of TestInfo objects.
      stage: The stage of device check. Default to PRE_BUILD.
      test_requested: True if test step is requested. Default to True.

  Returns:
      bool: True if the check passes (or is bypassed/deferred), False if device
            is offline/missing during EARLY/PRE_BUILD stage.
  """
  # No need to check device availability if the user does not acquire to test.
  if not test_requested:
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
            f'{", ".join(device_tests)} require a device but no device is'
            ' connected.'
        )
        exit_code = ExitCode.DEVICE_NOT_FOUND
      else:
        err_msg = (
            f'{", ".join(device_tests)} require a device but all devices are'
            ' offline.'
        )
        metrics.LocalDetectEvent(
            detect_type=DetectType.DEVICE_OFFLINE, result=1
        )
        exit_code = ExitCode.DEVICE_OFFLINE

      if stage == DeviceCheckStage.PRE_TEST:
        atest_utils.colorful_print(f'\nWARNING: {err_msg}', constants.RED)
        if atest_utils.is_agentic_invocation():
          _handle_no_device_error(err_msg, exit_code)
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
        atest_utils.colorful_print(f'\nWARNING: {err_msg}', constants.RED)
        atest_utils.colorful_print(
            'Please prepare the device before the testing phase.\n',
            constants.RED,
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

    print(ch)  # Echo the character
    return ch.lower() == 'y'
  except Exception:
    # Fallback if termios/tty fail
    try:
      return input().strip().lower() == 'y'
    except (IOError, EOFError):
      return False


def _handle_no_device_error(err_msg: str, exit_code: ExitCode) -> None:
  """Handles device related errors by logging, printing, and exiting."""
  atest_utils.colorful_print(err_msg, constants.RED)
  logging.debug(atest_utils.mark_red(constants.REQUIRE_DEVICES_MSG))
  metrics_utils.send_exit_event(exit_code, logs=err_msg)
  sys.exit(exit_code)


def perform_early_device_check(
    args: argparse.Namespace, test_requested: bool
) -> bool | None:
  """Performs an early device check if required.

  Args:
      args: parsed args object.
      test_requested: True if test step is requested.

  Returns:
      bool: True if the check passes, False if devices are required but not
            available. None if the check is deferred.
  """
  skip_early_check = any([
      args.host,
      not test_requested,
      args.no_checking_device,
      args.collect_tests_only,
      args.host_unit_test_only,
      args.clear_cache,
  ])
  if skip_early_check:
    logging.debug('Skipping early device check due to arguments.')
    return None

  if args.tests:
    cached_test_infos = []
    all_tests_cached = True

    for test_ref in args.tests:
      logging.debug('Loading test info cache for %s', test_ref)
      test_infos = atest_utils.load_test_info_cache(test_ref)
      if test_infos:
        cached_test_infos.extend(test_infos)
      else:
        all_tests_cached = False

    if cached_test_infos:
      logging.debug('Using cached test infos for early device check.')
      if not validate_adb_devices(
          args, cached_test_infos, stage=DeviceCheckStage.EARLY, test_requested=test_requested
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
      sqlite_module_cache=args.sqlite_module_cache,
  )
  if not temp_mod_info:
    logging.debug('Could not load module info for early check, deferring.')
    return None
  translator = cli_translator.CLITranslator(
      mod_info=temp_mod_info,
      print_cache_msg=False,
      host=args.host,
      indexing_thread=None,
      disable_prints=True,
  )
  try:
    temp_test_infos = translator.translate(args)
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

  if not validate_adb_devices(
      args, temp_test_infos, stage=DeviceCheckStage.EARLY, test_requested=test_requested
  ):
    return False
  return True
