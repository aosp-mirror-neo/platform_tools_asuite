# Copyright (C) 2026 The Android Open Source Project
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

"""Detached Background Upload Daemon for Atest real-time streaming and log upload."""

from __future__ import annotations

import argparse
import codecs
import concurrent.futures
import errno
import json
import logging
import os
import pathlib
import queue
import re
import select
import socket
import subprocess
import sys
import threading
import time
from typing import Any
import uuid

from atest import constants
from atest.logstorage import atest_gcp_utils
from atest.logstorage import converters
from atest.logstorage import logstorage_utils

STATE_FILE_NAME = 'atest_upload_state.json'
_RECV_BUFFER_SIZE = 4096
_SOCKET_BACKLOG = 16

# Module-level artifact filename patterns and dataName identifiers emitted by
# TradeFed (e.g. <module_name>-stdout_123.txt, <module_name>-stderr_123.txt,
# module-configuration.xml). TradeFed associates these logs per-module,
# whereas invocation-level logs (such as host_log.txt, atest.log, and
# tradefed-expanded-config.xml) attach to the root WorkUnit.
MODULE_ARTIFACT_PATTERNS = (
    '-stdout',
    '-stderr',
    '-output',
    'module-configuration',
    'module_configuration',
)
MODULE_DATA_NAMES = frozenset({
    'stdout',
    'stderr',
    'output',
    'module-configuration',
})


class AuthThread(threading.Thread):
  """Thread to handle GCP authentication and AnTS invocation creation concurrently."""

  def __init__(self, atest_run_id: str, results_dir: str):
    super().__init__(name='AuthThread', daemon=True)
    self.atest_run_id = atest_run_id
    self.results_dir = pathlib.Path(results_dir)
    self.auth_ready_event = threading.Event()
    self.creds: Any = None
    self.invocation_id: str | None = None
    self.workunit_id: str | None = None
    self.ants_url: str | None = None
    self.primary_build: dict[str, str] | None = None
    self.error: Exception | None = None

  def run(self) -> None:
    """Fetches credentials and creates an AnTS invocation asynchronously."""
    try:
      if not logstorage_utils.is_credential_available():
        logging.info('GCP credential not available for BackgroundUploadDaemon.')
        return

      configuration = {}
      creds, _ = logstorage_utils.do_upload_flow(
          configuration, {'atest_run_id': self.atest_run_id}
      )
      self.creds = creds
      self.invocation_id = configuration.get(constants.INVOCATION_ID)
      self.workunit_id = configuration.get(constants.WORKUNIT_ID)

      build_id = configuration.get(constants.LOCAL_BUILD_ID) or 'L0'
      target = configuration.get(constants.BUILD_TARGET) or 'unknown'
      self.primary_build = {'buildId': build_id, 'buildTarget': target}

      if self.invocation_id:
        self.ants_url = f'http://ab/{self.invocation_id}'
        self._write_state_file(
            self.results_dir,
            self.atest_run_id,
            self.ants_url,
            self.invocation_id,
            self.workunit_id,
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('AuthThread failed to initialize invocation: %s', e)
      self.error = e
    finally:
      self.auth_ready_event.set()

  @staticmethod
  def _write_state_file(
      results_dir: pathlib.Path,
      atest_run_id: str,
      ants_url: str,
      invocation_id: str | None,
      workunit_id: str | None,
  ) -> pathlib.Path:
    """Atomically writes the upload state file to the results directory.

    Writes to a temporary file first, calls os.fsync, and renames atomically to
    prevent JSONDecodeError in reading processes.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    state_file = results_dir / STATE_FILE_NAME
    tmp_file = results_dir / f'{STATE_FILE_NAME}.tmp'

    payload = {
        'atest_run_id': atest_run_id,
        'ants_url': ants_url,
        'invocation_id': invocation_id,
        'workunit_id': workunit_id,
    }

    with open(tmp_file, 'w', encoding='utf-8') as f:
      json.dump(payload, f, indent=2)
      f.flush()
      os.fsync(f.fileno())

    os.rename(tmp_file, state_file)
    logging.info('Atomically wrote upload state file: %s', state_file)
    return state_file


class BackgroundUploadDaemon:
  """Main daemon manager responsible for socket proxying and thread lifecycle."""

  def __init__(
      self,
      atest_run_id: str,
      results_dir: str,
      forwarding_port: int | None = None,
      parent_pid: int | None = None,
  ):
    self.atest_run_id = atest_run_id
    self.results_dir = pathlib.Path(results_dir)
    self.forwarding_port = forwarding_port
    self.parent_pid = parent_pid
    self.auth_thread = AuthThread(atest_run_id, results_dir)
    self.event_queue: queue.Queue[str] = queue.Queue()
    self.server_socket: socket.socket | None = None
    self.port: int = 0
    self.stop_event = threading.Event()
    self.metadata_worker = MetadataWorker(self)

  def bind_ephemeral_port(self) -> int:
    """Binds to an ephemeral OS port (port 0) and returns the assigned port."""
    self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.server_socket.bind(('127.0.0.1', 0))
    self.server_socket.listen(_SOCKET_BACKLOG)
    self.port = self.server_socket.getsockname()[1]
    return self.port

  @staticmethod
  def _is_process_alive(pid: int) -> bool:
    """Check if process with pid is alive."""
    try:
      os.kill(pid, 0)
      return True
    except OSError as e:
      return e.errno == errno.EPERM

  def listen_and_receive(self) -> None:
    """Listens for client TCP connections and buffers JSON lines to event queue."""
    if not self.server_socket:
      return

    self.server_socket.setblocking(False)
    inputs = [self.server_socket]
    # Map from client_socket to its state: {'buffer': ''}
    client_state = {}
    try:
      while not self.stop_event.is_set() and inputs:
        try:
          readable, _, _ = select.select(inputs, [], [], 1.0)
          for sock in readable:
            if sock is self.server_socket:
              try:
                client_conn, addr = self.server_socket.accept()
                logging.info(
                    'BackgroundUploadDaemon accepted connection from %s', addr
                )
                client_conn.setblocking(False)
                inputs.append(client_conn)
                client_state[client_conn] = {
                    'buffer': '',
                    'decoder': codecs.getincrementaldecoder('utf-8')(
                        errors='replace'
                    ),
                }
              except BlockingIOError:
                pass
              except OSError as e:
                logging.warning('Socket error on accept: %s', e)
            else:
              try:
                data = sock.recv(_RECV_BUFFER_SIZE)
                if not data:
                  # Connection cleanly closed by Atest Main
                  buf = client_state.get(sock, {}).get('buffer', '').strip()
                  if buf:
                    self.event_queue.put(buf)
                  inputs.remove(sock)
                  del client_state[sock]
                  sock.close()
                  continue

                # Defragment and enqueue JSON events
                state = client_state[sock]
                state['buffer'] += state['decoder'].decode(data, final=False)
                while '\n' in state['buffer']:
                  line, state['buffer'] = state['buffer'].split('\n', 1)
                  line = line.strip()
                  if line:
                    self.event_queue.put(line)
                    logging.debug(
                        'Received event payload to queue: %s', line[:80]
                    )
              except BlockingIOError:
                pass
              except OSError as e:
                logging.debug('Client socket read error: %s', e)
                inputs.remove(sock)
                if sock in client_state:
                  del client_state[sock]
                sock.close()
        except OSError:
          break

        if self.parent_pid and not self._is_process_alive(self.parent_pid):
          logging.info(
              'Parent process %d died, exiting accept loop.', self.parent_pid
          )
          break
    finally:
      if self.server_socket:
        try:
          self.server_socket.close()
        except Exception:  # pylint: disable=broad-exception-caught
          pass
        self.server_socket = None
      for sock in list(client_state):
        try:
          sock.close()
        except Exception:  # pylint: disable=broad-exception-caught
          pass

  def start(self) -> None:
    """Starts background auth thread and waits for initialization."""
    self.auth_thread.start()
    self.metadata_worker.start()

    self.listen_and_receive()

    # Reached after socket loop terminates (stop_event or Atest exits).
    self.stop_event.set()
    self.metadata_worker.join()
    self.auth_thread.join()


class MetadataWorker(threading.Thread):
  """Worker to stream AnTS metadata payloads and dispatch log uploads."""

  def __init__(self, uploader_daemon: 'BackgroundUploadDaemon'):
    super().__init__(name='MetadataWorker', daemon=True)
    self.uploader_daemon = uploader_daemon
    self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    self.client: logstorage_utils.BuildClient | None = None
    self.current_workunit_id = None
    self.current_module_workunit_id = None
    self.current_module_name = None
    self.current_test_status = None
    self.last_module_workunit_id = None
    self.current_run_name = None
    self.current_run_body = {}
    self.current_module_body = {}
    self.pending_completed_workunits = []
    self.test_results_buffer = []
    self.last_flush_time = 0.0
    self.last_module_name = None
    self.last_run_name = None
    self.seen_test_results = set()
    self.uploaded_paths = set()
    self._uploaded_paths_lock = threading.Lock()
    self.module_workunit_map: dict[str, str] = {}
    self.run_to_module_map: dict[str, str] = {}
    self.run_to_workunit_map: dict[str, str] = {}

  def _register_module_workunit(self, module_name: str, wu_id: str):
    """Registers module name variations to the given WorkUnit ID."""
    if not module_name or not wu_id:
      return
    self.module_workunit_map[module_name] = wu_id
    clean_name = re.sub(
        r'^(x86_64|x86|arm64-v8a|armeabi-v7a|arm64|arm|riscv64)\s+',
        '',
        module_name,
    ).strip()
    if clean_name:
      self.module_workunit_map[clean_name] = wu_id

  def run(self):
    try:
      self._run_impl()
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.exception('MetadataWorker crashed completely: %s', e)

  def _run_impl(self):
    """Wait for auth and consume queue stream indefinitely until stop signal."""
    logging.info(
        'MetadataWorker._run_impl STARTED. Waiting for auth_ready_event.'
    )
    # Wait for AuthThread to either succeed or fail
    self.uploader_daemon.auth_thread.auth_ready_event.wait()
    logging.info(
        'MetadataWorker._run_impl DONE waiting. creds exist? %s',
        bool(self.uploader_daemon.auth_thread.creds),
    )
    if (
        not self.uploader_daemon.auth_thread.invocation_id
        or not self.uploader_daemon.auth_thread.creds
    ):
      logging.info(
          'Auth failed or log uploading disabled. MetadataWorker skipping.'
      )
      return

    def _refresh_sso_credentials():
      logging.info('MetadataWorker requesting refreshed SSO credentials...')
      try:
        new_creds = atest_gcp_utils.fetch_credential()
        if new_creds:
          self.uploader_daemon.auth_thread.creds = new_creds
          if self.client:
            self.client.creds = new_creds
            if (
                getattr(self.client, '_ants_v4_client', None)
                and self.client._ants_v4_client  # pylint: disable=protected-access
            ):
              self.client._ants_v4_client._creds = new_creds  # pylint: disable=protected-access
          return new_creds
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning('Failed to re-authenticate SSO credentials: %s', e)
      return None

    # Keep wait simple and safe
    self.client = logstorage_utils.BuildClient(
        creds=self.uploader_daemon.auth_thread.creds,
        credential_refresh_fn=_refresh_sso_credentials,
    )
    invocation_id = self.uploader_daemon.auth_thread.invocation_id
    root_workunit_id = self.uploader_daemon.auth_thread.workunit_id
    self.current_workunit_id = root_workunit_id

    logging.info('MetadataWorker initialized for invocation %s', invocation_id)

    # Process events
    while (
        not self.uploader_daemon.stop_event.is_set()
        or not self.uploader_daemon.event_queue.empty()
    ):
      try:
        # Short timeout to allow polling stop_event
        line = self.uploader_daemon.event_queue.get(timeout=0.2)
      except queue.Empty:
        line = None

      if line:
        try:
          self._process_event(line, invocation_id, root_workunit_id)
        except Exception as e:  # pylint: disable=broad-exception-caught
          logging.warning('Failed to process event line: %s, %s', line[:100], e)

      # Check if we have batched test results waiting to be uploaded
      if self.test_results_buffer:
        now = time.time()
        if (
            len(self.test_results_buffer) >= 200
            or (now - self.last_flush_time) >= 1.0
        ):
          self._flush_test_results_batch()

    # Final flush of any remaining batched test results before shutdown
    self._flush_test_results_batch()
    logging.info('MetadataWorker shutting down and draining artifacts.')
    self._sweep_and_upload_remaining_artifacts(invocation_id, root_workunit_id)
    # Wait until queued artifact uploads complete; cancel_futures=False ensures
    # no uploads are dropped.
    self.executor.shutdown(wait=True, cancel_futures=False)

    # Finalize module and run work units AFTER all artifacts have been uploaded
    pending_wus = self.pending_completed_workunits
    if pending_wus:
      max_workers = min(32, max(4, len(pending_wus) // 5))
      with concurrent.futures.ThreadPoolExecutor(
          max_workers=max_workers
      ) as pool:
        list(pool.map(self._finalize_single_workunit, pending_wus))

    logging.info(
        'Finalizing Invocation %s after thread pool drain (invocation_ended'
        ' received: %s)...',
        invocation_id,
        getattr(self, 'invocation_ended_received', False),
    )
    try:
      inv = self.client.get_invocation(invocation_id)
      if inv:
        if hasattr(inv, 'scheduler_state'):
          inv.scheduler_state = 'COMPLETED'
        elif isinstance(inv, dict):
          inv['schedulerState'] = 'COMPLETED'
        self.client.update_invocation(inv)
        logging.info(
            'Successfully marked Invocation %s as COMPLETED.', invocation_id
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.warning('Failed to complete invocation: %s', e)

    logging.info('MetadataWorker finished gracefully.')

  def _finalize_single_workunit(
      self, wu_tuple: tuple[str, dict[str, Any]]
  ) -> None:
    """Finalizes a single completed work unit with latest revision."""
    wu_id, wu_json = wu_tuple
    try:
      if 'state' not in wu_json or wu_json['state'] != 'ERROR':
        wu_json['state'] = 'COMPLETED'
      if hasattr(self.client, 'get_work_unit'):
        latest_wu = self.client.get_work_unit(wu_id)
        if latest_wu and latest_wu.get('revision'):
          wu_json['revision'] = latest_wu.get('revision')
      self.client.update_work_unit(wu_id, wu_json)
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.warning('Failed to finalize work unit %s: %s', wu_id, e)

  def _process_event(
      self, line: str, invocation_id: str, root_workunit_id: str
  ):
    """Translate one JSON line into an AnTS V4 request."""
    try:
      # TradeFed events are formatted as "EVENT_NAME {json_payload}"
      event_name, payload_str = line.split(' ', 1)
      event = json.loads(payload_str)
    except (ValueError, json.JSONDecodeError):
      logging.warning('Malformed event line: %s', line[:100])
      return

    if not event_name:
      return

    if event_name == 'TEST_MODULE_STARTED':
      module_name = event.get('moduleName', '')
      if not module_name:
        # TradeFed TEST_MODULE_STARTED often omits moduleName. Defer until
        # TEST_RUN_STARTED.
        return
      if (
          getattr(self, 'current_module_name', None) == module_name
          and self.current_module_workunit_id
      ):
        return
      self.current_module_name = module_name
      body = {
          'invocationId': invocation_id,
          'parentId': root_workunit_id,
          'type': 'TF_MODULE',
          'state': 'RUNNING',
          'name': module_name,
      }
      res = self.client.insert_work_unit(converters.to_v4_work_unit_dict(body))
      if res:
        wu_id = (
            res.get('workUnitId') or res.get('work_unit_id') or res.get('id')
        )
        self.current_module_workunit_id = wu_id
        self.last_module_workunit_id = wu_id
        self.current_module_workunit_revision = res.get('revision')
        self.current_module_body = body
        if module_name:
          self._register_module_workunit(module_name, wu_id)

    elif event_name == 'TEST_RUN_STARTED':
      run_name = event.get('runName', '')
      if (
          getattr(self, 'current_run_name', None) == run_name
          and self.current_workunit_id
          and self.current_workunit_id != self.current_module_workunit_id
      ):
        return
      self.current_run_name = run_name
      if not self.current_module_workunit_id:
        module_name = run_name or 'Unknown Module'
        self.current_module_name = module_name
        module_body = {
            'invocationId': invocation_id,
            'parentId': root_workunit_id,
            'type': 'TF_MODULE',
            'state': 'RUNNING',
            'name': module_name,
        }
        res_m = self.client.insert_work_unit(
            converters.to_v4_work_unit_dict(module_body)
        )
        if res_m:
          m_wu_id = (
              res_m.get('workUnitId')
              or res_m.get('work_unit_id')
              or res_m.get('id')
          )
          self.current_module_workunit_id = m_wu_id
          self.last_module_workunit_id = m_wu_id
          self.current_module_body = module_body
          if module_name:
            self._register_module_workunit(module_name, m_wu_id)

      if run_name and self.current_module_name:
        self.run_to_module_map[run_name] = self.current_module_name

      body = {
          'invocationId': invocation_id,
          'parentId': self.current_module_workunit_id or root_workunit_id,
          'type': 'TF_TEST_RUN',
          'state': 'RUNNING',
          'name': run_name,
      }
      res = self.client.insert_work_unit(converters.to_v4_work_unit_dict(body))
      if res:
        wu_id = (
            res.get('workUnitId') or res.get('work_unit_id') or res.get('id')
        )
        self.current_workunit_id = wu_id
        if run_name:
          self.run_to_workunit_map[run_name] = wu_id
        self.current_workunit_revision = res.get('revision')
        self.current_run_body = body

    elif event_name == 'TEST_RUN_FAILED':
      self.current_run_error = event.get('reason', '')

    elif event_name == 'TEST_RUN_ENDED':
      if getattr(self, 'current_run_name', None) is None:
        return
      self.last_run_name = self.current_run_name
      self.current_run_name = None
      if (
          self.current_workunit_id
          and self.current_workunit_id != self.current_module_workunit_id
      ):
        update_body = getattr(self, 'current_run_body', {})
        update_json = converters.to_v4_work_unit_dict(update_body)
        update_json['id'] = self.current_workunit_id
        update_json['workUnitId'] = self.current_workunit_id
        update_json['invocationId'] = invocation_id
        run_error = getattr(self, 'current_run_error', None)
        if run_error:
          update_json['state'] = 'ERROR'
          update_json['debugInfo'] = {
              'errorMessage': run_error,
              'trace': run_error,
          }
          self.current_run_error = None
          self.current_module_has_error = True
        else:
          update_json['state'] = 'COMPLETED'
        self.pending_completed_workunits.append(
            (self.current_workunit_id, update_json)
        )
      self.current_workunit_id = (
          self.current_module_workunit_id or root_workunit_id
      )

    elif event_name == 'TEST_MODULE_ENDED':
      if not self.current_module_workunit_id:
        return
      update_body = getattr(self, 'current_module_body', {})
      update_json = converters.to_v4_work_unit_dict(update_body)
      update_json['id'] = self.current_module_workunit_id
      update_json['workUnitId'] = self.current_module_workunit_id
      update_json['invocationId'] = invocation_id
      if getattr(self, 'current_module_has_error', False):
        update_json['state'] = 'ERROR'
        self.current_module_has_error = False
      else:
        update_json['state'] = 'COMPLETED'
      self.last_module_workunit_id = self.current_module_workunit_id
      self.last_module_name = self.current_module_name
      self.pending_completed_workunits.append(
          (self.current_module_workunit_id, update_json)
      )
      self.current_module_workunit_id = None
      self.current_module_name = None

    elif event_name == 'TEST_STARTED':
      self.current_test_status = None
      self.current_test_trace = None

    elif event_name == 'TEST_IGNORED':
      self.current_test_status = 'IGNORED'
      self.current_test_trace = None

    elif event_name in ('TEST_FAILED', 'TEST_ASSUMPTION_FAILURE'):
      self.current_test_status = (
          'FAIL' if event_name == 'TEST_FAILED' else 'ASSUMPTION_FAILURE'
      )
      self.current_test_trace = event.get('trace')

    elif event_name == 'TEST_ENDED':
      test_class = event.get('className', '')
      test_name = event.get('testName', '')
      run_name = (
          event.get('runName')
          or self.current_run_name
          or getattr(self, 'last_run_name', '')
      )
      module_name = (
          event.get('moduleName')
          or event.get('module')
          or self.run_to_module_map.get(run_name)
          or self.current_module_name
          or getattr(self, 'last_module_name', None)
          or 'Unknown Module'
      )
      test_key = f'{module_name}#{run_name}#{test_class}#{test_name}'
      if test_key in self.seen_test_results:
        self.current_test_status = None
        self.current_test_trace = None
        return
      self.seen_test_results.add(test_key)

      # Upload standard test result representation
      status = getattr(self, 'current_test_status', None) or 'PASS'
      self.current_test_status = None
      trace = event.get('trace') or getattr(self, 'current_test_trace', None)
      self.current_test_trace = None

      target_workunit_id = (
          self.run_to_workunit_map.get(run_name)
          or self.module_workunit_map.get(module_name)
          or self.current_workunit_id
      )
      body = {
          'invocationId': invocation_id,
          'workUnitId': target_workunit_id,
          'testStatus': status,
          'testIdentifier': {
              'module': module_name,
              'testClass': test_class,
              'method': test_name,
          },
      }
      if trace:
        body['debugInfo'] = {'trace': str(trace)}
      self.test_results_buffer.append(body)

    elif event_name == 'INVOCATION_ENDED':
      logging.info(
          'Received INVOCATION_ENDED for %s. Deferring to end of execution.',
          invocation_id,
      )
      self.invocation_ended_received = True

    elif event_name == 'LOG_ASSOCIATION':
      file_path = event.get('loggedFile') or event.get('url', '')
      data_name = event.get('dataName', '')
      if file_path.startswith('file://'):
        file_path = file_path[7:]
      if file_path and os.path.exists(file_path):
        if file_path.lower().endswith('.ser'):
          return
        with self._uploaded_paths_lock:
          if file_path in self.uploaded_paths:
            return
          self.uploaded_paths.add(file_path)

        target_workunit = self._find_target_workunit(
            file_path, root_workunit_id, data_name
        )
        # Do not block the fast stream processing. Dispatch to threadpool.
        resource_id = self._create_resource_id(os.path.basename(file_path))
        self.executor.submit(
            self._upload_artifact_safe,
            resource_id,
            invocation_id,
            file_path,
            target_workunit,
        )

  def _find_target_workunit(
      self, file_path: str, root_workunit_id: str, data_name: str = ''
  ) -> str:
    """Finds the appropriate WorkUnit ID for an artifact file."""
    # 1. Check parent directory names (e.g.
    # log/.../adb_test/module-configuration.xml)
    try:
      parts = pathlib.Path(file_path).parts
      for part in reversed(parts[:-1]):
        if part in self.module_workunit_map:
          return self.module_workunit_map[part]
    except Exception:  # pylint: disable=broad-exception-caught
      pass

    # 2. Check filename for registered module names (e.g.
    # adb_test-output_123.txt)
    file_name = os.path.basename(file_path)
    for mod_key in sorted(
        self.module_workunit_map.keys(), key=len, reverse=True
    ):
      if mod_key and mod_key in file_name:
        return self.module_workunit_map[mod_key]

    # 3. Check active module during live streaming
    is_module_artifact = data_name in MODULE_DATA_NAMES or any(
        k in file_name for k in MODULE_ARTIFACT_PATTERNS
    )
    if is_module_artifact and self.current_module_workunit_id:
      return self.current_module_workunit_id

    # 4. Fallback to root workunit
    return root_workunit_id

  def _create_resource_id(self, file_name: str) -> str:
    """Create a unique resource id preserving file extension at the end."""
    stem, ext = os.path.splitext(file_name)
    unique_id = uuid.uuid4()
    return f'{stem}_{unique_id}{ext}' if ext else f'{file_name}_{unique_id}'

  def _sweep_and_upload_remaining_artifacts(
      self, invocation_id, root_workunit_id
  ):
    """Scan the entire results directory for files that haven't been uploaded."""
    if not self.uploader_daemon.results_dir or not os.path.exists(
        self.uploader_daemon.results_dir
    ):
      return
    logging.info(
        'Performing final sweep of %s', self.uploader_daemon.results_dir
    )

    exclude_files = {
        'atest_upload_state.json',
        'atest_background_upload_daemon.log',
        'atest_log_uploader.log',
    }

    for root, _, files in os.walk(self.uploader_daemon.results_dir):
      for file in files:
        if (
            file in exclude_files
            or file.startswith('.')
            or file.endswith('.tmp')
            or file.endswith('.lock')
        ):
          continue
        file_path = os.path.join(root, file)
        try:
          real_path = os.path.realpath(file_path)
          with self._uploaded_paths_lock:
            if real_path in self.uploaded_paths:
              continue
            self.uploaded_paths.add(real_path)
          resource_id = self._create_resource_id(file)
          target_workunit = self._find_target_workunit(
              file_path, root_workunit_id
          )
          self.executor.submit(
              self._upload_artifact_safe,
              resource_id,
              invocation_id,
              file_path,
              target_workunit,
          )
        except Exception as e:  # pylint: disable=broad-exception-caught
          logging.debug('Failed to queue remaining file %s: %s', file, e)

  def _upload_artifact_safe(
      self, resource_id, invocation_id, file_path, workunit_id
  ):
    """Wrapper to swallow thread exception and construct artifact metadata."""
    try:
      if file_path.lower().endswith('.ser'):
        return
      real_path = os.path.realpath(file_path)
      with self._uploaded_paths_lock:
        self.uploaded_paths.add(real_path)
      ext = os.path.splitext(file_path)[1].lower()
      content_type = 'text/plain'
      artifact_type = 'HOST_LOG'
      if ext == '.gz':
        content_type = 'application/gzip'
      elif ext == '.xml':
        content_type = 'text/xml'
        artifact_type = 'HARNESS_CONFIG'
      elif ext == '.perfetto-trace':
        artifact_type = 'PERFETTO'
        content_type = 'application/octet-stream'

      metadata = {
          'name': os.path.basename(file_path),
          'artifactType': artifact_type,
          'contentType': content_type,
          'invocationId': invocation_id,
          'workUnitId': workunit_id or '',
      }
      upload_fn = getattr(
          self.client,
          'upload_test_artifact',
          getattr(self.client, 'upload_artifact', None),
      )
      if upload_fn:
        upload_fn(
            resource_id=resource_id,
            invocation_id=invocation_id,
            artifact_path=file_path,
            work_unit_id=workunit_id,
            metadata=metadata,
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('Upload async task failed for %s: %s', file_path, e)

  def _flush_test_results_batch(self):
    """Flushes buffered test results to AnTS V4 as a single async batch insert."""
    if not self.test_results_buffer:
      return

    batch = self.test_results_buffer
    self.test_results_buffer = []
    self.last_flush_time = time.time()

    batch_body = {
        'invocation_id': (
            batch[0].get('invocationId') or batch[0].get('invocation_id') or ''
        ),
        'invocationId': (
            batch[0].get('invocationId') or batch[0].get('invocation_id') or ''
        ),
        'testResults': [
            {'testResult': tr, 'token': str(i)} for i, tr in enumerate(batch)
        ],
    }

    def _do_batch_insert(body, batch_tr_list):
      try:
        self.client.batch_insert_test_results(body)
        logging.info(
            'Batch inserted %d test results to AnTS', len(batch_tr_list)
        )
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error(
            'Failed to batch insert test results: %s. Falling back to'
            ' individual inserts.',
            e,
        )
        for tr in batch_tr_list:
          try:
            self.client.insert_test_result(tr)
          except Exception as e2:  # pylint: disable=broad-exception-caught
            logging.error(
                'Failed to insert individual test result after batch failure:'
                ' %s',
                e2,
            )

    self.executor.submit(_do_batch_insert, batch_body, batch)


def _configure_logging(log_dir: str) -> None:
  """Configure the logger to write to atest_background_upload_daemon.log."""
  log_fmat = '%(asctime)s %(filename)s:%(lineno)s:%(levelname)s: %(message)s'
  date_fmt = '%Y-%m-%d %H:%M:%S'
  log_path = os.path.join(log_dir, 'atest_background_upload_daemon.log')
  logging.getLogger('').handlers = []
  logging.basicConfig(
      filename=log_path, level=logging.DEBUG, format=log_fmat, datefmt=date_fmt
  )


def _redirect_stdout_stderr() -> None:
  """Redirect python sys.stdout and sys.stderr to the logger."""

  class _StreamToLogger:
    """Helper stream class to redirect stdout/stderr writes to python logger."""

    def __init__(self, logger, log_level=logging.INFO):
      self._logger = logger
      self._log_level = log_level

    def write(self, buf):
      for line in buf.splitlines():
        if line.strip():
          self._logger.log(self._log_level, line)

    def flush(self):
      pass

  logger = logging.getLogger('')
  sys.stdout = _StreamToLogger(logger, logging.INFO)
  sys.stderr = _StreamToLogger(logger, logging.ERROR)


def spawn_daemon(atest_run_id: str | None, results_dir: str) -> int | None:
  """Spawns BackgroundUploadDaemon process early and returns assigned port."""
  try:
    run_id = atest_run_id or str(uuid.uuid4())
    executable = sys.executable or 'python3'
    daemon_cmd = [
        executable,
        '-m',
        'atest.logstorage.background_upload_daemon',
        '--atest-run-id',
        run_id,
        '--results-dir',
        results_dir,
        '--parent-pid',
        str(os.getpid()),
    ]
    logging.debug('Spawning BackgroundUploadDaemon with cmd: %s', daemon_cmd)
    env = os.environ.copy()
    existing_pythonpath = env.get('PYTHONPATH', '')
    sys_paths = [p for p in sys.path if p]
    env['PYTHONPATH'] = os.pathsep.join(
        sys_paths + ([existing_pythonpath] if existing_pythonpath else [])
    )

    proc = subprocess.Popen(
        daemon_cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
        env=env,
    )
    if proc.stdout:
      rlist, _, _ = select.select([proc.stdout], [], [], 5.0)
      if rlist:
        port_line = proc.stdout.readline()
        proc.stdout.close()
        if port_line:
          port = int(port_line.strip())
          logging.info(
              'Spawned BackgroundUploadDaemon on ephemeral port %d', port
          )
          return port
      logging.warning('BackgroundUploadDaemon failed to report port in time.')
      proc.terminate()
      try:
        proc.wait(timeout=1.0)
      except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
      proc.stdout.close()
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.warning('Failed to spawn BackgroundUploadDaemon: %s', e)
  return None


def main() -> None:
  """CLI entry point for BackgroundUploadDaemon."""
  parser = argparse.ArgumentParser(
      description='Atest Detached Background Upload Daemon'
  )
  parser.add_argument('--atest-run-id', required=True, help='Atest Run ID')
  parser.add_argument(
      '--results-dir',
      required=True,
      help='Path to test run results directory',
  )
  parser.add_argument(
      '--forwarding-port',
      type=int,
      default=None,
      help='Atest UI listener forwarding port',
  )
  parser.add_argument(
      '--parent-pid',
      type=int,
      default=None,
      help='Atest parent process ID',
  )
  args = parser.parse_args()

  # Set up logging early to capture any errors
  _configure_logging(args.results_dir)
  _redirect_stdout_stderr()

  logging.info(
      'BackgroundUploadDaemon starting with run_id: %s', args.atest_run_id
  )

  daemon = BackgroundUploadDaemon(
      args.atest_run_id,
      args.results_dir,
      args.forwarding_port,
      args.parent_pid,
  )
  port = daemon.bind_ephemeral_port()
  # Print port to original stdout for Atest parent process to read, then flush
  sys.__stdout__.write(f'{port}\n')
  sys.__stdout__.flush()

  # Redirect standard I/O file descriptors to /dev/null
  devnull = os.open(os.devnull, os.O_RDWR)
  os.dup2(devnull, sys.__stdout__.fileno())
  os.dup2(devnull, sys.__stderr__.fileno())
  os.close(devnull)

  daemon.start()


if __name__ == '__main__':
  main()
