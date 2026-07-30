"""AnTS test result uploader for Mobly tests."""

import logging
import os
import time
from typing import Any, Dict

from atest import atest_enum
from atest import constants
from atest import result_reporter
from atest import rollout_control
from atest.logstorage import ants_v4_helper
from atest.logstorage import logstorage_utils
from atest.metrics import metrics
from atest.mobly.rerun_options import RerunOptions
from atest.mobly.utils import add_result_link

try:
  from googleapiclient import errors  # pylint: disable=g-import-not-at-top
  from googleapiclient import http  # pylint: disable=g-import-not-at-top
except ModuleNotFoundError as err:
  logging.debug('Import error due to: %s', err)

WORKUNIT_ATEST_MOBLY_RUNNER = 'ATEST_MOBLY_RUNNER'
FILE_UPLOAD_RETRIES = 3
WORKUNIT_ATEST_MOBLY_TEST_RUN = 'ATEST_MOBLY_TEST_RUN'


class AntsTestResultUploader:
  """Uploader for Android Build test storage."""

  def __init__(
      self,
      extra_args: Dict[str, Any],
      user_enabled_upload: bool,
  ):
    """Set up the build client."""
    self._build_client = None
    self._legacy_client = None
    self._legacy_result_id = None
    self._test_results = {}

    upload_start = time.monotonic()
    creds, self._invocation = (
        logstorage_utils.do_upload_flow(extra_args)
        if user_enabled_upload and logstorage_utils.credential_exists()
        else (None, None)
    )

    self._root_workunit = None
    self._current_workunit = None

    if creds:
      metrics.LocalDetectEvent(
          detect_type=atest_enum.DetectType.UPLOAD_FLOW_MS,
          result=int((time.monotonic() - upload_start) * 1000),
      )
      self._build_client = logstorage_utils.BuildClient(creds)
      self._legacy_client = logstorage_utils.BuildClient(
          creds,
          api_version=constants.STORAGE_API_VERSION_LEGACY,
          url=constants.DISCOVERY_SERVICE_LEGACY,
      )
      self._setup_root_workunit()
    else:
      logging.debug('Result upload is disabled.')

  def _setup_root_workunit(self):
    """Create and populate fields for the root workunit."""
    self._root_workunit = self._build_client.insert_work_unit(self._invocation)
    self._root_workunit['type'] = WORKUNIT_ATEST_MOBLY_RUNNER
    self._root_workunit['runCount'] = 0

  @property
  def enabled(self):
    """Returns True if the uploader is enabled."""
    return self._build_client is not None

  @property
  def invocation(self):
    """The invocation of the current run."""
    return self._invocation

  @property
  def current_workunit(self):
    """The workunit of the current iteration."""
    return self._current_workunit

  def start_new_workunit(self):
    """Create and start a new workunit for the iteration."""
    if not self.enabled:
      return
    self._current_workunit = self._build_client.insert_work_unit(
        self._invocation
    )
    self._current_workunit['type'] = WORKUNIT_ATEST_MOBLY_TEST_RUN
    self._current_workunit['parentId'] = self._root_workunit.work_unit_id

  def set_workunit_iteration_details(
      self, iteration_num: int, rerun_options: RerunOptions
  ):
    """Set iteration-related fields in the current workunit.

    Args:
        iteration_num: Index of the current iteration.
        rerun_options: Rerun options for the test.
    """
    if not self.enabled:
      return
    details = {}
    if rerun_options.retry_any_failure:
      details['childAttemptNumber'] = iteration_num
    else:
      details['childRunNumber'] = iteration_num
    self._current_workunit.update(details)

  def _finalize_workunit(self, workunit: Dict[str, Any]):
    """Finalize the specified workunit."""
    workunit['schedulerState'] = 'completed'
    logging.debug('Finalizing workunit: %s', workunit)
    ants_v4_helper.log_shadow_workunit_update(workunit)
    self._build_client.update_work_unit(workunit['id'], workunit)
    if workunit is not self._root_workunit:
      self._root_workunit['runCount'] += 1

  def finalize_current_workunit(self):
    """Finalize the workunit for the current iteration."""
    if not self.enabled:
      return
    self._test_results.clear()
    self._finalize_workunit(self._current_workunit)
    self._current_workunit = None

  def record_test_result(self, test_result):
    """Record a test result to be uploaded."""
    test_identifier = test_result['testIdentifier']
    class_method = f'{test_identifier["testClass"]}.{test_identifier["method"]}'
    self._test_results[class_method] = test_result

  def upload_test_results(self):
    """Bulk upload all recorded test results."""
    if not (self.enabled and self._test_results):
      return
    invocation_id = (
        self._invocation.get('invocationId')
        if isinstance(self._invocation, dict)
        else getattr(self._invocation, 'invocation_id', None)
    )
    ants_v4_helper.log_shadow_testresult_bulkinsert(
        list(self._test_results.values()),
        invocation_id=invocation_id,
    )
    response = self._build_client.bulk_insert_test_results(
        invocation_id,
        {'testResults': list(self._test_results.values())},
    )
    logging.debug('Uploaded test results: %s', response)

  def _upload_single_file(
      self, path: str, base_dir: str, legacy_result_id: str | None
  ):
    """Upload a single test file to build storage."""
    invocation_id = (
        self._invocation.get('invocationId')
        if isinstance(self._invocation, dict)
        else getattr(self._invocation, 'invocation_id', None)
    )
    workunit_id = self._current_workunit['id']
    name = os.path.join(workunit_id, os.path.relpath(path, base_dir))
    metadata = {
        'invocationId': invocation_id,
        'workUnitId': workunit_id,
        'name': name,
    }
    logging.debug('Uploading test artifact file %s', name)

    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        self._build_client.upload_test_artifact(
            resource_id=name,
            invocation_id=invocation_id,
            work_unit_id=workunit_id,
            artifact_path=path,
            metadata=metadata,
        )
        logging.info(
            '[AnTS V4] Mobly success uploading test artifact %s.', name
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_TEST_ARTIFACT_UPDATE_WRITE,
            result=2,
        )
        return
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] Mobly upload_test_artifact state conflict: %s', e
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] Mobly upload_test_artifact failed: %s. Falling'
            ' back to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_TEST_ARTIFACT_UPDATE_WRITE,
            result=1,
        )

    if not legacy_result_id:
      legacy_result_id = self._init_legacy_test_result()

    try:
      ants_v4_helper.log_shadow_testartifact_update(
          resource_id=name, artifact_dict=metadata
      )
      self._build_client.client.testartifact().update(
          resourceId=name,
          invocationId=invocation_id,
          workUnitId=workunit_id,
          body=metadata,
          legacyTestResultId=legacy_result_id,
          media_body=http.MediaFileUpload(path),
      ).execute(num_retries=FILE_UPLOAD_RETRIES)
    except errors.HttpError as e:
      logging.debug('Failed to upload file %s with error: %s', name, e)

  def _init_legacy_test_result(self) -> str:
    """Initialize legacy test result for Mobly V3 Scotty uploads."""
    if self._legacy_result_id:
      return self._legacy_result_id
    ants_v4_helper.log_shadow_testresult_insert({'status': 'completePass'})
    res = (
        self._legacy_client.client.testresult()
        .insert(
            buildId=self.invocation['primaryBuild']['buildId'],
            target=self.invocation['primaryBuild']['buildTarget'],
            attemptId='latest',
            body={
                'status': 'completePass',
            },
        )
        .execute()
    )
    self._legacy_result_id = res['id']
    return self._legacy_result_id

  def upload_test_artifacts(self, log_dir: str):
    """Upload test artifacts and associate them to the workunit.

    Args:
        log_dir: The directory of logs to upload.
    """
    if not self.enabled:
      return

    legacy_result_id = None
    if not rollout_control.write_to_ants_v4.is_enabled():
      legacy_result_id = self._init_legacy_test_result()

    for root, _, file_names in os.walk(log_dir):
      for file_name in file_names:
        self._upload_single_file(
            os.path.join(root, file_name), log_dir, legacy_result_id
        )

  def finalize_invocation(self):
    """Set the root work unit and invocation as complete."""
    if not self.enabled:
      return
    self._finalize_workunit(self._root_workunit)
    self.invocation['runner'] = 'mobly'
    self.invocation['schedulerState'] = 'completed'
    logging.debug('Finalizing invocation: %s', self.invocation)
    self._build_client.update_invocation(self.invocation)
    self._build_client = None

  def add_result_link(self, reporter: result_reporter.ResultReporter):
    """Add the invocation link to the result reporter.

    Args:
        reporter: The result reporter to add to.
    """
    add_result_link(
        constants.RESULT_LINK % self._invocation['invocationId'], reporter
    )
