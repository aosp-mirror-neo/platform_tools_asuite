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

"""Unittests for early_device_check."""

from __future__ import annotations

import unittest
from unittest import mock

from atest import arg_parser
from atest import atest_main
from atest import atest_utils
from atest import early_device_check
from atest import module_info
from atest import rollout_control
from atest.test_finders import test_info


class EarlyDeviceCheckUnittests(unittest.TestCase):
  """Unit tests for early_device_check.py"""

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'load_test_info_cache')
  @mock.patch.object(early_device_check, 'validate_adb_devices')
  @mock.patch.object(atest_utils, 'get_product_out')
  def test_perform_early_device_check_with_cache_hit(
      self,
      mock_get_product_out,
      mock_validate,
      mock_load_cache,
      _mock_is_enabled,
  ):
    """Tests that early device check succeeds and short-circuits using cached test infos."""
    args = atest_main._parse_args(argv=['test_a', 'test_b'])
    mock_load_cache.side_effect = [['test_info_a'], ['test_info_b']]

    self.assertTrue(early_device_check.perform_early_device_check(args, True))

    mock_validate.assert_called_once_with(
        args,
        ['test_info_a', 'test_info_b'],
        stage=early_device_check.DeviceCheckStage.EARLY,
        test_requested=True,
    )
    mock_get_product_out.assert_not_called()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'load_test_info_cache')
  @mock.patch.object(early_device_check, 'validate_adb_devices')
  @mock.patch.object(atest_utils, 'get_product_out')
  @mock.patch.object(module_info, 'load', return_value=None)
  def test_perform_early_device_check_with_cache_miss(
      self,
      mock_load_module_info,
      mock_get_product_out,
      mock_validate,
      mock_load_cache,
      _mock_is_enabled,
  ):
    """Tests that early device check falls back when cache misses, but still checks partial cache."""
    mock_get_product_out.return_value.is_file.return_value = True
    args = atest_main._parse_args(argv=['test_a', 'test_b'])

    mock_load_cache.side_effect = [['test_info_a'], None]

    self.assertIsNone(early_device_check.perform_early_device_check(args, True))

    mock_validate.assert_called_once_with(
        args,
        ['test_info_a'],
        stage=early_device_check.DeviceCheckStage.EARLY,
        test_requested=True,
    )
    mock_load_module_info.assert_called_once()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'load_test_info_cache')
  @mock.patch.object(early_device_check, 'validate_adb_devices')
  @mock.patch.object(atest_utils, 'get_product_out')
  @mock.patch.object(module_info, 'load', return_value=None)
  def test_perform_early_device_check_with_clear_cache(
      self,
      mock_load_module_info,
      mock_get_product_out,
      mock_validate,
      mock_load_cache,
      _mock_is_enabled,
  ):
    """Tests that early device check ignores cache if --clear-cache is set."""
    mock_get_product_out.return_value.is_file.return_value = True
    args = atest_main._parse_args(argv=['-c', 'test_a'])

    self.assertIsNone(early_device_check.perform_early_device_check(args, True))

    mock_load_cache.assert_not_called()
    mock_validate.assert_not_called()
    mock_load_module_info.assert_not_called()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=False
  )
  def test_perform_early_device_check_disabled(self, _mock_is_enabled):
    """Tests that early device check is skipped when disabled."""
    args = atest_main._parse_args(argv=[])
    self.assertIsNone(early_device_check.perform_early_device_check(args, True))

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  def test_perform_early_device_check_skip(self, _mock_is_enabled):
    """Tests that early device check is skipped for host tests."""
    args = atest_main._parse_args(argv=['--host'])
    self.assertIsNone(early_device_check.perform_early_device_check(args, True))

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'get_product_out')
  @mock.patch.object(module_info, 'load', return_value=None)
  def test_perform_early_device_check_no_mod_info(
      self, _mock_load, mock_get_product_out, _mock_is_enabled
  ):
    """Tests that early device check defers when module info fails to load."""
    mock_get_product_out.return_value.is_file.return_value = True
    args = atest_main._parse_args(argv=[])
    self.assertIsNone(early_device_check.perform_early_device_check(args, True))
    _mock_load.assert_called_once()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'get_product_out')
  @mock.patch.object(module_info, 'load', return_value=mock.MagicMock())
  @mock.patch('atest.cli_translator.CLITranslator.translate', return_value=[])
  def test_perform_early_device_check_no_test_infos(
      self, _mock_translate, _mock_load, mock_get_product_out, _mock_is_enabled
  ):
    """Tests that early device check defers when no test infos are found."""
    mock_get_product_out.return_value.is_file.return_value = True
    args = atest_main._parse_args(argv=[])
    self.assertIsNone(early_device_check.perform_early_device_check(args, True))
    _mock_translate.assert_called_once()

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'get_product_out')
  @mock.patch.object(module_info, 'load', return_value=mock.MagicMock())
  @mock.patch(
      'atest.cli_translator.CLITranslator.translate',
      return_value=['fake_test_info'],
  )
  @mock.patch.object(early_device_check, 'validate_adb_devices')
  def test_perform_early_device_check_success(
      self,
      _mock_validate,
      _mock_translate,
      _mock_load,
      mock_get_product_out,
      _mock_is_enabled,
  ):
    """Tests that early device check calls validation successfully."""
    mock_get_product_out.return_value.is_file.return_value = True
    args = atest_main._parse_args(argv=[])
    self.assertTrue(early_device_check.perform_early_device_check(args, True))
    _mock_validate.assert_called_once_with(
        args,
        ['fake_test_info'],
        stage=early_device_check.DeviceCheckStage.EARLY,
        test_requested=True,
    )

  @mock.patch.object(
      rollout_control.early_device_check, 'is_enabled', return_value=True
  )
  @mock.patch.object(atest_utils, 'get_product_out')
  def test_perform_early_device_check_no_module_info_file(
      self, mock_get_product_out, _mock_is_enabled
  ):
    """Tests that early device check defers when module-info.json is missing."""
    mock_get_product_out.return_value.is_file.return_value = False
    args = atest_main._parse_args(argv=[])
    self.assertIsNone(early_device_check.perform_early_device_check(args, True))
    mock_get_product_out.assert_called_once_with('module-info.json')

  @mock.patch.object(atest_utils, 'get_adb_devices', return_value=[])
  @mock.patch.object(atest_utils, 'is_agentic_invocation', return_value=False)
  @mock.patch.object(early_device_check, '_prompt_y_to_proceed', return_value=True)
  @mock.patch.object(early_device_check, '_handle_no_device_error')
  def test_validate_adb_devices_non_agent_proceeds(
      self, mock_handle_error, mock_prompt, _mock_agent, _mock_get_devices
  ):
    """Tests that non-agent mode proceeds when user answers yes."""
    args = atest_main._parse_args(argv=[])
    tinfo = test_info.TestInfo('test_name', 'runner', set())

    self.assertTrue(
        early_device_check.validate_adb_devices(
            args, [tinfo], stage=early_device_check.DeviceCheckStage.PRE_TEST
        )
    )
    mock_prompt.assert_called_once()
    mock_handle_error.assert_not_called()

  @mock.patch.object(atest_utils, 'get_adb_devices', return_value=[])
  @mock.patch.object(atest_utils, 'is_agentic_invocation', return_value=False)
  @mock.patch.object(early_device_check, '_prompt_y_to_proceed', return_value=False)
  @mock.patch.object(early_device_check, '_handle_no_device_error', side_effect=SystemExit)
  def test_validate_adb_devices_non_agent_exits(
      self, mock_handle_error, mock_prompt, _mock_agent, _mock_get_devices
  ):
    """Tests that non-agent mode exits when user answers no."""
    args = atest_main._parse_args(argv=[])
    tinfo = test_info.TestInfo('test_name', 'runner', set())

    with self.assertRaises(SystemExit):
      early_device_check.validate_adb_devices(
          args, [tinfo], stage=early_device_check.DeviceCheckStage.PRE_TEST
      )
    mock_prompt.assert_called_once()
    mock_handle_error.assert_called_once_with(
        mock.ANY, early_device_check.ExitCode.DEVICE_NOT_FOUND
    )

  @mock.patch.object(atest_utils, 'get_adb_devices', return_value=[])
  @mock.patch.object(atest_utils, 'is_agentic_invocation', return_value=True)
  @mock.patch.object(early_device_check, '_prompt_y_to_proceed')
  @mock.patch.object(early_device_check, '_handle_no_device_error', side_effect=SystemExit)
  def test_validate_adb_devices_agent_fail_fast(
      self, mock_handle_error, mock_prompt, _mock_agent, _mock_get_devices
  ):
    """Tests that agent mode fails fast without prompting."""
    args = atest_main._parse_args(argv=[])
    tinfo = test_info.TestInfo('test_name', 'runner', set())

    with self.assertRaises(SystemExit):
      early_device_check.validate_adb_devices(
          args, [tinfo], stage=early_device_check.DeviceCheckStage.PRE_TEST
      )
    mock_prompt.assert_not_called()
    mock_handle_error.assert_called_once_with(
        mock.ANY, early_device_check.ExitCode.DEVICE_NOT_FOUND
    )


if __name__ == '__main__':
  unittest.main()
