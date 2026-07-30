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

"""Atest background uploader logic for replaying results and logs."""

import argparse
from importlib import resources
import logging
import os
import pathlib
import subprocess
import sys
from atest import atest_enum
from atest import constants
from atest import rollout_control
from atest.logstorage import ants_v4_client
from atest.logstorage import ants_v4_helper
from atest.logstorage import atest_gcp_utils
from atest.logstorage import logstorage_utils
from atest.metrics import metrics
from atest.tf_proto import invocation_context_pb2

# Import Tradefed Proto modules
# These are generated from tradefed/proto/test_record.proto
from atest.tf_proto import test_record_pb2
from googleapiclient import http


class ReplayEngine:
  """Engine for replaying Atest results from proto and uploading logs."""

  def __init__(
      self,
      atest_run_id,
      logs_dir,
      proto_path,
      invocation_id=None,
      workunit_id=None,
      local_build_id=None,
      build_target=None,
  ):
    self._atest_run_id = atest_run_id
    self._logs_dir = pathlib.Path(logs_dir)
    self._proto_path = pathlib.Path(proto_path)

    self._invocation_id = invocation_id
    self._workunit_id = workunit_id
    self._local_build_id = local_build_id
    self._build_target = build_target

    self._client = None
    self._client_legacy = None
    self._legacy_test_result_id = None
    self._invocation_data = None
    self._uploaded_artifacts = {}  # logical name -> resourceId
    self._uploaded_physical_paths = set()  # Resolved absolute paths
    self._test_results_buffer = []  # (tr_body) tuples for batching

  def upload(self):
    """Main upload flow."""
    try:
      self._initialize_clients()

      if not self._proto_path.exists():
        logging.warning(
            'Proto file not found: %s. Falling back to directory sweep.',
            self._proto_path,
        )
        self._upload_remaining_files()
        self._complete_invocation()
        return

      try:
        with open(self._proto_path, 'rb') as f:
          record = test_record_pb2.TestRecord()
          record.ParseFromString(f.read())

        # Root record is the Invocation
        self._process_record(record, is_root=True)

        # Perform a final sweep to upload any files missed by the proto
        self._upload_remaining_files()
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.exception('Failed to parse or process proto: %s', e)
      finally:
        self._complete_invocation()
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('Failed to initialize or complete upload: %s', e)

  def _initialize_clients(self):
    """Initialize AnTS clients and setup invocation."""
    creds = atest_gcp_utils.fetch_credential()
    if not creds:
      raise RuntimeError('No credentials available for background upload')

    self._creds = creds
    self._client = logstorage_utils.BuildClient(creds)
    self._client_legacy = logstorage_utils.BuildClient(
        creds,
        api_version=constants.STORAGE_API_VERSION_LEGACY,
        url=constants.DISCOVERY_SERVICE_LEGACY,
    )

    # If IDs weren't passed, we'd have to create them, but now we expect them.
    if not self._invocation_id:
      logging.info('No invocation ID provided, creating new one.')
      configuration = {}
      _, self._invocation_data = logstorage_utils.do_upload_flow(
          configuration, {'atest_run_id': self._atest_run_id}
      )
      self._invocation_id = configuration[constants.INVOCATION_ID]
      self._workunit_id = configuration[constants.WORKUNIT_ID]
      self._local_build_id = self._invocation_data.build_id
      self._build_target = self._invocation_data.build_target
    else:
      # Fetch existing invocation data to have primaryBuild info for legacy
      # calls.
      self._invocation_data = self._client.get_invocation(self._invocation_id)

    # V4 Dual Read & Comparison
    try:
      if hasattr(self, '_creds') and self._creds:
        v4_client = ants_v4_client.AntsV4Client(creds=self._creds)
        retrieved_inv = v4_client.get_invocation(self._invocation_id)
        ants_v4_helper.compare_invocation_responses(
            self._invocation_id, self._invocation_data, retrieved_inv
        )
    except Exception as shadow_e:  # pylint: disable=broad-exception-caught
      logging.warning(
          '[AnTS V4 Shadow Error] Failed to shadow or compare Invocation: %s',
          shadow_e,
      )

    # Create a dummy legacy test result for log uploads (required by API)
    self._legacy_test_result_id = (
        self._client_legacy.client.testresult()
        .insert(
            buildId=self._invocation_data.build_id,
            target=self._invocation_data.build_target,
            attemptId='latest',
            body={'status': 'completePass'},
        )
        .execute()['id']
    )

  def _complete_invocation(self):
    """Finalize the invocation in AnTS."""
    if not self._client:
      return

    try:
      logging.info('Completing invocation %s', self._invocation_id)
      # Use the robust update_invocation method from BuildClient
      # which handles revision matching.
      self._invocation_data['status'] = 'completePass'
      self._invocation_data['schedulerState'] = 'completed'

      self._client.update_invocation(self._invocation_data)

      link = constants.RESULT_LINK % self._invocation_id
      logging.info('Invocation completed. Link: %s', link)
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('Failed to complete invocation: %s', e)

  def _process_record(
      self,
      record,
      parent_workunit_id=None,
      is_root=False,
      module_name=None,
      module_args=None,
  ):
    """Process a TestRecord and its children recursively."""

    current_workunit_id = None
    current_module_name = module_name
    current_module_args = module_args

    # 1. Determine level and create record in AnTS
    if is_root:
      current_workunit_id = self._workunit_id
    elif record.HasField('description'):
      # Module Level
      try:
        context = invocation_context_pb2.Context()
        record.description.Unpack(context)
        current_module_name = record.test_record_id
        current_module_args = []
        # Try to find module name in configuration_description or metadata
        if context.configuration_description.module_name:
          current_module_name = context.configuration_description.module_name
        else:
          # Check metadata list which contains Metadata objects with key/value
          for meta in context.metadata:
            if meta.key == 'module-id':
              current_module_name = meta.value[0]
              break

        # Extract module parameters (e.g. abi)
        for meta in context.metadata:
          logging.debug('Module metadata: %s = %s', meta.key, meta.value)
          if meta.key == 'module-abi':
            for val in meta.value:
              current_module_args.append({'name': 'module-abi', 'value': val})
          elif meta.key == 'module-parameter':
            for val in meta.value:
              current_module_args.append({'name': 'parameter', 'value': val})

        wu_body = {
            'invocationId': self._invocation_id,
            'parentId': parent_workunit_id,
            'description': f'Module: {current_module_name}',
            'type': 'TF_MODULE',
        }
        res = self._client.insert_work_unit(wu_body)
        current_workunit_id = (
            res['id'] if isinstance(res, dict) else res.work_unit_id
        )
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error(
            'Failed to process module record %s: %s', record.test_record_id, e
        )
    elif record.children:
      # Run Level
      wu_body = {
          'invocationId': self._invocation_id,
          'parentId': parent_workunit_id,
          'description': f'Run: {record.test_record_id}',
          'type': 'TF_TEST_RUN',
      }
      res = self._client.insert_work_unit(wu_body)
      current_workunit_id = (
          res['id'] if isinstance(res, dict) else res.work_unit_id
      )
    else:
      # Test Level
      try:
        status = self._map_status(record.status)
        tr_body = {
            'invocationId': self._invocation_id,
            'workUnitId': parent_workunit_id,
            'testStatus': status,
            'testIdentifier': {
                'module': current_module_name,
                'testClass': record.test_record_id.split('#')[0],
                'method': (
                    record.test_record_id.split('#')[1]
                    if '#' in record.test_record_id
                    else ''
                ),
            },
            'debugInfo': (
                {'trace': record.debug_info.trace}
                if record.HasField('debug_info')
                else {}
            ),
        }
        # Handle module parameters if we found them
        if current_module_args:
          tr_body['testIdentifier']['moduleParameters'] = current_module_args

        self._test_results_buffer.append(tr_body)
        if len(self._test_results_buffer) >= 200:
          self._flush_test_results()
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error(
            'Failed to buffer test record %s: %s', record.test_record_id, e
        )

    # 2. Upload Artifacts associated with this level
    for log_name, _ in record.artifacts.items():
      log_path = self._find_log_file(log_name)
      if log_path:
        self._upload_log(
            log_name,
            log_path,
            workunit_id=current_workunit_id or parent_workunit_id,
        )

    # 3. Process Children
    for child_ref in record.children:
      if child_ref.HasField('inline_test_record'):
        self._process_record(
            child_ref.inline_test_record,
            current_workunit_id or parent_workunit_id,
            module_name=current_module_name,
            module_args=current_module_args,
        )

    # 4. Final flush for this branch
    if is_root:
      self._flush_test_results()

  def _flush_test_results(self):
    """Upload buffered test results in one batch."""
    if not self._test_results_buffer:
      return

    try:
      logging.info(
          'Flushing %d test results to AnTS', len(self._test_results_buffer)
      )
      # BatchInsertEntry has a 'token' and 'testResult' field
      batch_body = {
          'testResults': [
              {'testResult': tr, 'token': str(i)}
              for i, tr in enumerate(self._test_results_buffer)
          ]
      }

      # V4 Shadowing
      ants_v4_helper.log_shadow_testresult_batchinsert(
          self._test_results_buffer
      )

      self._client.batch_insert_test_results(batch_body)

      self._test_results_buffer = []
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('Failed to flush test results batch: %s', e)
      # Fallback to individual inserts if batch fails
      for tr in self._test_results_buffer:
        try:
          ants_v4_helper.log_shadow_testresult_insert(tr)
          self._client.insert_test_result(tr)
        except Exception as e2:  # pylint: disable=broad-exception-caught
          logging.error(
              'Failed to insert individual test result after batch failure: %s',
              e2,
          )
      self._test_results_buffer = []

  def _upload_remaining_files(self):
    """Scan the entire results directory for files that haven't been uploaded."""
    results_dir = self._proto_path.parent
    logging.info('Performing final sweep of %s', results_dir)

    # We want to upload everything EXCEPT the proto itself and the uploader log
    exclude_files = {self._proto_path.name, 'atest_background_uploader.log'}

    for root, _, files in os.walk(results_dir):
      for file in files:
        if file in exclude_files:
          continue

        path = pathlib.Path(root) / file
        # Check if this physical path was already uploaded
        if path.resolve() in self._uploaded_physical_paths:
          continue

        logging.debug('Sweep found new log: %s', path)
        self._upload_log(file, path, workunit_id=self._workunit_id)

  def _find_log_file(self, log_name):
    """Find a physical log file in logs_dir matching the logical log_name."""
    # 1. Exact match
    path = self._logs_dir / log_name
    if path.exists():
      return path

    # 2. Fuzzy match (rglob) - Tradefed often appends random suffixes
    # logical: host_log -> physical: host_log_12345.txt
    for match in self._logs_dir.rglob(f'{log_name}*'):
      if match.is_file():
        return match

    return None

  def _map_status(self, proto_status):
    """Map Tradefed Proto status to AnTS status."""
    mapping = {
        1: 'pass',
        2: 'fail',
        3: 'ignored',
        4: 'assumptionFailure',
        5: 'testError',
        6: 'testSkipped',
    }
    status = mapping.get(proto_status, 'testError')
    logging.debug(
        'Mapping proto status %s to AnTS status %s', proto_status, status
    )
    return status

  def _upload_log(self, log_name, log_path, workunit_id=None):
    """Upload log blob and associate with WU in one go."""
    # 1. Determine types based on extension
    extension = log_path.suffix.lower()
    content_type = 'text/plain'
    artifact_type = 'HOST_LOG'

    if extension == '.gz':
      content_type = 'application/gzip'
    elif extension == '.xml':
      content_type = 'text/xml'
      artifact_type = 'HARNESS_CONFIG'
    elif extension == '.perfetto-trace':
      artifact_type = 'PERFETTO'
      content_type = 'application/octet-stream'

    metadata = {
        'name': log_path.name,  # Use physical filename with extension
        'invocationId': self._invocation_id,
        'artifactType': artifact_type,
        'contentType': content_type,
    }
    if workunit_id:
      metadata['workUnitId'] = workunit_id

    try:
      # Generate a resource ID if not already uploaded, or reuse the one we have
      resource_id = self._uploaded_artifacts.get(log_name)
      if not resource_id:
        # Preserve extension: filename_timestamp.ext
        timestamp = int(os.path.getmtime(log_path))
        resource_id = f'{log_path.stem}_{timestamp}{log_path.suffix}'

      # The v3 API uses update for both initial upload and association updates
      ants_v4_helper.log_shadow_testartifact_update(
          resource_id=resource_id, artifact_dict=metadata
      )
      if rollout_control.write_to_ants_v4.is_enabled():
        try:
          self._client.upload_test_artifact(
              resource_id=resource_id,
              invocation_id=self._invocation_id,
              work_unit_id=workunit_id or self._workunit_id,
              artifact_path=log_path,
              metadata=metadata,
          )
          logging.info(
              '[AnTS V4] Success uploading test artifact %s.', resource_id
          )
          self._uploaded_artifacts[log_name] = resource_id
          self._uploaded_physical_paths.add(log_path.resolve())
          return resource_id
        except Exception as e:  # pylint: disable=broad-exception-caught
          err_str = str(e).lower()
          if (
              'alreadyexists' in err_str
              or 'status 409' in err_str
              or 'aborted' in err_str
          ):
            logging.error(
                '[AnTS V4] upload_test_artifact encountered state conflict'
                ' before failing: %s',
                e,
            )
            raise
          logging.error(
              '[AnTS V4 Fallback] upload_test_artifact failed with %s. Falling'
              ' back to V3.',
              e,
          )
          metrics.LocalDetectEvent(
              detect_type=atest_enum.DetectType.ANTS_V4_TEST_ARTIFACT_UPDATE_WRITE_FALLBACK,
              result=1,
          )
          self._client.client.testartifact().update(
              resourceId=resource_id,
              invocationId=self._invocation_id,
              workUnitId=workunit_id or self._workunit_id,
              body=metadata,
              legacyTestResultId=self._legacy_test_result_id,
              media_body=http.MediaFileUpload(log_path),
          ).execute(num_retries=3)
          self._uploaded_artifacts[log_name] = resource_id
          self._uploaded_physical_paths.add(log_path.resolve())
          return resource_id
      else:
        self._client.client.testartifact().update(
            resourceId=resource_id,
            invocationId=self._invocation_id,
            workUnitId=workunit_id or self._workunit_id,
            body=metadata,
            legacyTestResultId=self._legacy_test_result_id,
            media_body=http.MediaFileUpload(log_path),
        ).execute(num_retries=3)

        self._uploaded_artifacts[log_name] = resource_id
        self._uploaded_physical_paths.add(log_path.resolve())
        return resource_id
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.error('Failed to upload/associate log %s: %s', log_path, e)
      return None


def main(argv):

  parser = argparse.ArgumentParser()
  parser.add_argument('--proto-path', required=True)
  parser.add_argument('--logs-dir', required=True)
  parser.add_argument('--atest-run-id', required=True)
  parser.add_argument('--invocation-id')
  parser.add_argument('--workunit-id')
  parser.add_argument('--local-build-id')
  parser.add_argument('--build-target')
  args = parser.parse_args(argv)

  logs_dir = pathlib.Path(args.logs_dir)
  # Setup logging to file in the results directory
  log_file = logs_dir.parent / 'atest_background_uploader.log'
  logging.basicConfig(
      filename=log_file,
      level=logging.DEBUG,
      format='%(asctime)s %(levelname)s %(message)s',
  )
  logging.info('Starting background uploader for run %s', args.atest_run_id)

  try:
    engine = ReplayEngine(
        args.atest_run_id,
        args.logs_dir,
        args.proto_path,
        invocation_id=args.invocation_id,
        workunit_id=args.workunit_id,
        local_build_id=args.local_build_id,
        build_target=args.build_target,
    )
    engine.upload()
  except Exception as e:  # pylint: disable=broad-exception-caught
    logging.exception('Background uploader failed: %s', e)


def start(results_dir, run_id, extra_args):
  """Start the background uploader in a detached process.

  Args:
      results_dir: The directory where results and logs are stored.
      run_id: The Atest run ID.
      extra_args: Dict of extra args containing upload IDs.
  """
  proto_path = pathlib.Path(results_dir) / 'test_record.proto'
  logs_dir = pathlib.Path(results_dir) / 'log'

  # Use direct fork to avoid Process-related resource management issues.
  pid = os.fork()
  if pid != 0:
    return

  # Create a new session and become the session leader.
  os.setsid()

  # Second fork to ensure the process cannot acquire a controlling terminal.
  if os.fork() != 0:
    os._exit(0)

  # Redirect standard file descriptors to /dev/null.
  devnull_in = os.open(os.devnull, os.O_RDONLY)
  devnull_out = os.open(os.devnull, os.O_WRONLY)
  devnull_err = os.open(os.devnull, os.O_WRONLY)
  os.dup2(devnull_in, sys.__stdin__.fileno())
  os.dup2(devnull_out, sys.__stdout__.fileno())
  os.dup2(devnull_err, sys.__stderr__.fileno())

  try:
    with resources.as_file(
        resources.files('atest').joinpath('atest_background_uploader')
    ) as uploader_path:
      os.chmod(uploader_path, 0o755)

      cmd = [
          uploader_path.as_posix(),
          '--proto-path',
          str(proto_path),
          '--logs-dir',
          str(logs_dir),
          '--atest-run-id',
          str(run_id),
      ]

      if extra_args.get(constants.INVOCATION_ID):
        cmd.extend(['--invocation-id', extra_args[constants.INVOCATION_ID]])
      if extra_args.get(constants.WORKUNIT_ID):
        cmd.extend(['--workunit-id', extra_args[constants.WORKUNIT_ID]])
      if extra_args.get(constants.LOCAL_BUILD_ID):
        cmd.extend(['--local-build-id', extra_args[constants.LOCAL_BUILD_ID]])
      if extra_args.get(constants.BUILD_TARGET):
        cmd.extend(['--build-target', extra_args[constants.BUILD_TARGET]])

      # Start uploader. Use run() instead of Popen() because we are in a
      # double-forked process that can block, and we need the
      # resources.as_file context manager to stay alive until the
      # uploader finishes.
      subprocess.run(
          cmd,
          stdout=devnull_out,
          stderr=devnull_err,
          stdin=devnull_in,
          check=False,
      )
  except Exception as e:  # pylint: disable=broad-exception-caught
    # We don't have a terminal here, but we can try to log it.
    logging.error('Failed to start background uploader: %s', e)
  finally:
    os._exit(0)


if __name__ == '__main__':
  main(sys.argv[1:])
