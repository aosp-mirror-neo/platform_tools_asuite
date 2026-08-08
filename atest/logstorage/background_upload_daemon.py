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
import json
import logging
import os
import pathlib
import select
import socket
import subprocess
import sys
import threading
from typing import Any
import uuid

from atest import constants
from atest.logstorage import logstorage_utils

STATE_FILE_NAME = 'atest_upload_state.json'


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

  def __init__(self, atest_run_id: str, results_dir: str):
    self.atest_run_id = atest_run_id
    self.results_dir = pathlib.Path(results_dir)
    self.auth_thread = AuthThread(atest_run_id, results_dir)
    self.server_socket: socket.socket | None = None
    self.port: int = 0

  def bind_ephemeral_port(self) -> int:
    """Binds to an ephemeral OS port (port 0) and returns the assigned port."""
    self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.server_socket.bind(('127.0.0.1', 0))
    self.server_socket.listen(16)
    self.port = self.server_socket.getsockname()[1]
    return self.port

  def start(self) -> None:
    """Starts background auth thread and waits for initialization."""
    self.auth_thread.start()
    self.auth_thread.join()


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
  parser.add_argument('--results-dir', required=True, help='Atest Results Dir')
  args = parser.parse_args()

  # Set up logging early to capture any errors
  _configure_logging(args.results_dir)
  _redirect_stdout_stderr()

  logging.info(
      'BackgroundUploadDaemon starting with run_id: %s', args.atest_run_id
  )

  daemon = BackgroundUploadDaemon(args.atest_run_id, args.results_dir)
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
