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

"""Unit tests for fast_run_utils.py."""

import os
import subprocess
import unittest
from unittest import mock

from atest import fast_run_utils


class GetPackageAndRunnerTests(unittest.TestCase):
  """Tests for get_package_and_runner function."""

  @mock.patch('os.path.exists')
  @mock.patch('subprocess.run')
  def test_get_package_and_runner(self, mock_run, mock_exists):
    """Test get_package_and_runner function."""
    mock_exists.return_value = True

    aapt_output = """E: manifest (line=1)
  A: package="com.example.android.test"
  E: instrumentation (line=5)
    A: android:name(0x010003)="androidx.test.runner.AndroidJUnitRunner"
"""
    mock_run.return_value = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=aapt_output, stderr=''
    )

    package, runner = fast_run_utils.get_package_and_runner('/path/to/apk')

    self.assertEqual(package, 'com.example.android.test')
    self.assertEqual(runner, 'androidx.test.runner.AndroidJUnitRunner')

  def test_get_package_and_runner_file_not_exist(self):
    """Test get_package_and_runner when file does not exist."""
    with mock.patch('os.path.exists', return_value=False):
      package, runner = fast_run_utils.get_package_and_runner('/non/existent/apk')
      self.assertEqual(package, '')
      self.assertEqual(runner, '')

  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('subprocess.run')
  def test_get_package_and_runner_aapt_fail(self, mock_run, _):
    """Test get_package_and_runner when aapt fails."""
    mock_run.side_effect = subprocess.CalledProcessError(1, 'aapt')
    package, runner = fast_run_utils.get_package_and_runner('/path/to/apk')
    self.assertEqual(package, '')
    self.assertEqual(runner, '')
