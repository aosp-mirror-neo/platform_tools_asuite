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

import json
import os
import shutil
import tempfile
import unittest

from atest.test_runners import local_event_logger


class LocalEventLoggerUnittests(unittest.TestCase):

  def setUp(self):
    self.temp_dir = tempfile.mkdtemp()
    self.log_path = os.path.join(self.temp_dir, 'events.jsonl')

  def tearDown(self):
    shutil.rmtree(self.temp_dir)

  def test_log_path_fallback(self):
    logger = local_event_logger.LocalEventLogger(log_path=None)
    self.assertTrue(logger.log_path.startswith('/tmp/atest_events/events_'))
    logger.shutdown()

  def test_directory_creation_guard(self):
    new_dir = os.path.join(self.temp_dir, 'nested', 'dir')
    log_path = os.path.join(new_dir, 'events.jsonl')
    logger = local_event_logger.LocalEventLogger(log_path=log_path)
    self.assertTrue(os.path.isdir(new_dir))
    logger.shutdown()

  def test_event_logging(self):
    logger = local_event_logger.LocalEventLogger(
        log_path=self.log_path, flush_interval=0.1, batch_limit=5
    )
    logger.process_event('TEST_MODULE_STARTED', {'moduleName': 'MyModule'})
    logger.process_event('TEST_ENDED', {'testName': 'MyTest'})

    # Shutdown ensures all events are flushed
    logger.shutdown()

    self.assertTrue(os.path.exists(self.log_path))
    with open(self.log_path, 'r', encoding='utf-8') as f:
      lines = f.readlines()

    self.assertEqual(len(lines), 2)
    event1 = json.loads(lines[0])
    event2 = json.loads(lines[1])

    self.assertEqual(event1['event'], 'TEST_MODULE_STARTED')
    self.assertEqual(event1['data']['moduleName'], 'MyModule')

    self.assertEqual(event2['event'], 'TEST_ENDED')
    self.assertEqual(event2['data']['testName'], 'MyTest')


if __name__ == '__main__':
  unittest.main()
