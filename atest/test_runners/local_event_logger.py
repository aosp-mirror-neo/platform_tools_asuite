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

"""A decoupled background logger for test lifecycle events."""

import atexit
import json
import logging
import os
import queue
import threading
import time
from typing import Any, Dict, List

from atest.metrics import metrics


class LocalEventLogger:
  """A decoupled background logger for test lifecycle events."""

  def __init__(
      self,
      log_path: str = None,
      flush_interval: float = 1.0,
      batch_limit: int = 500,
  ):
    self._queue = queue.Queue()
    self._flush_interval = flush_interval
    self._batch_limit = batch_limit
    self._shutdown_event = threading.Event()

    run_id = metrics.get_run_id() or 'unknown_run'
    if log_path is None:
      log_path = f'/tmp/atest_events/events_{run_id}.jsonl'

    self.log_path = log_path

    # Directory Creation Guard
    os.makedirs(os.path.dirname(self.log_path), exist_ok=True)

    self._worker_thread = threading.Thread(target=self._worker, daemon=True)
    self._worker_thread.start()
    atexit.register(self.shutdown)

  def process_event(self, event_name: str, event_data: Dict[str, Any]):
    """Non-blocking method to enqueue events."""
    self._queue.put(
        {'event': event_name, 'data': event_data, 'timestamp': time.time()}
    )

  def _worker(self):
    """Background daemon loop that writes events to the JSONL file."""
    buffer = []
    last_flush_time = time.time()

    while not self._shutdown_event.is_set() or not self._queue.empty():
      try:
        # Wait up to 0.1s so we can check for shutdown periodically
        event = self._queue.get(timeout=0.1)
        buffer.append(event)
      except queue.Empty:
        pass

      now = time.time()
      if len(buffer) >= self._batch_limit or (
          now - last_flush_time >= self._flush_interval and buffer
      ):
        self._flush(buffer)
        buffer.clear()
        last_flush_time = now

    # Final flush just in case
    if buffer:
      self._flush(buffer)

  def _flush(self, buffer: List[Dict[str, Any]]):
    """Writes the buffered events to disk."""
    try:
      with open(self.log_path, 'a', encoding='utf-8') as f:
        for event in buffer:
          f.write(json.dumps(event) + '\n')
    except (OSError, TypeError, ValueError) as e:
      logging.error('LocalEventLogger failed to flush events: %s', e)

  def shutdown(self):
    """Signals the worker to finish and blocks until the queue is drained."""
    self._shutdown_event.set()
    if self._worker_thread.is_alive():
      self._worker_thread.join()
