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

"""Utils for fast run mode (Only for instrumentation tests)."""

import logging
import os
import re
import subprocess
from typing import Tuple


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
_XMLTREE_ATTR = re.compile(r'^\s*A: ([\w:.-]+)(?:\(0x[0-9a-f]+\))?=(?:\(type 0x[0-9a-f]+\))?(.*?)(?: \(Raw: .*\))?$')


def get_package_and_runner(apk_path: str) -> Tuple[str, str]:
  """Gets the package name and runner name from the APK."""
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
      elif current_tag == 'instrumentation' and 'android:name' in name and not runner_name:
        runner_name = value

      if package_name and runner_name:
        break

  return package_name, runner_name
