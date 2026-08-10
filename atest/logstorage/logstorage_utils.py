# Copyright (C) 2020 The Android Open Source Project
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


"""Utility functions for logstorage."""

from __future__ import print_function

import logging
import os
import threading
import time
from typing import Any
import uuid

from atest import atest_enum
from atest import atest_utils
from atest import constants
from atest import rollout_control
from atest.logstorage import ants_v4_client
from atest.logstorage import ants_v4_helper
from atest.logstorage import atest_gcp_utils
from atest.logstorage import build_v4_client
from atest.logstorage import converters
from atest.logstorage import records
from atest.metrics import metrics
from atest.metrics import metrics_base
from googleapiclient.discovery import build
import httplib2

UPLOAD_REQUESTED_FILE_NAME = 'UPLOAD_REQUESTED'


def is_credential_available() -> bool:
  """Checks whether the credential needed for log upload is available."""
  return constants.CREDENTIAL_FILE_NAME and constants.TOKEN_FILE_PATH


def credential_exists() -> bool:
  """Checks whether the credential file exists."""
  return is_credential_available() and constants.GTF_TARGETS


def update_upload_preference(args: dict[str, str]) -> bool:
  """Update the upload preference and return whether upload is requested.

  If True, ResultDB uploads will be enabled always, and AnTS uploads will
  be enabled only if credential_exists().

  Args:
      args: Dict of arguments passed to atest.

  Returns:
      True if upload is requested by user, False otherwise.
  """
  config_folder_path = atest_utils.get_config_folder()
  config_folder_path.mkdir(parents=True, exist_ok=True)
  upload_requested_file = config_folder_path.joinpath(
      UPLOAD_REQUESTED_FILE_NAME
  )

  is_request_upload = args.get(constants.REQUEST_UPLOAD_RESULT)
  is_disable_upload = args.get(constants.DISABLE_UPLOAD_RESULT)
  is_previously_requested = upload_requested_file.exists()

  # Note: is_request_upload and is_disable_upload are from mutually exclusive
  # args so they won't be True simutaniously.
  if not is_disable_upload and is_previously_requested:  # Previously enabled
    atest_utils.colorful_print(
        'AnTS result uploading is enabled. (To disable, use'
        ' --disable-upload-result flag)',
        constants.GREEN,
    )
    return True

  if is_request_upload and not is_previously_requested:  # First time enable
    atest_utils.colorful_print(
        'AnTS result uploading is switched on and will apply to the current and'
        ' future TradeFed test runs. To disable it, run a test with the'
        ' --disable-upload-result flag.',
        constants.GREEN,
    )
    upload_requested_file.touch()
    return True

  if is_disable_upload and is_previously_requested:  # First time disable
    atest_utils.colorful_print(
        'AnTS result uploading is switched off and will apply to the current'
        ' and future TradeFed test runs. To re-enable it, run a test with the'
        ' --request-upload-result flag.',
        constants.GREEN,
    )
    upload_requested_file.unlink()
    config_folder_path.joinpath(constants.CREDENTIAL_FILE_NAME).unlink(
        missing_ok=True
    )
    return False

  return False


def is_upload_enabled(args: dict[str, str]) -> bool:
  """Determines whether log upload is enabled."""
  if not credential_exists():
    return False
  return update_upload_preference(args)


def is_background_upload_enabled(args: dict[str, str]) -> bool:
  """Determines whether background log uploading is enabled."""
  # Background upload can handle its own credential fetching via GCPHelper,
  # so we only need to check if the basic configuration is available.
  if not rollout_control.background_result_upload.is_enabled():
    return False
  if not is_credential_available():
    return False
  return not is_upload_enabled(args)


def do_upload_flow(
    extra_args: dict[str, str], invocation_properties: dict[str, str] = None
) -> tuple[Any, dict[str, Any]]:
  """Run upload flow.

  Asking user's decision and do the related steps.

  Args:
      extra_args: Dict of extra args to add to test run.
      invocation_properties: Additional invocation properties to write into the
        invocation.

  Returns:
      A tuple of credential object and invocation information dict.
  """
  invocation_properties = invocation_properties or {}
  return atest_gcp_utils.do_upload_flow(
      extra_args, BuildClient, invocation_properties
  )


class BuildClient:
  """Build api helper class."""

  def __init__(
      self,
      creds,
      api_version=constants.STORAGE_API_VERSION,
      url=constants.DISCOVERY_SERVICE,
      credential_refresh_fn=None,
  ):
    """Init BuildClient class.

    Args:
        creds: An oauth2client.OAuth2Credentials instance.
        api_version: The storage API version string.
        url: The discovery service URL string.
        credential_refresh_fn: Optional callback to refresh credentials.
    """
    self.creds = creds
    self.api_version = api_version
    self.url = url
    self.credential_refresh_fn = credential_refresh_fn
    self._local = threading.local()
    self._build_v4_client = None
    self._ants_v4_client = None

  @property
  def client(self):
    """Thread-safe lazy initialization of Google Discovery Client."""
    if not hasattr(self._local, 'client'):
      http_auth = (
          self.creds.authorize(httplib2.Http())
          if self.creds
          else httplib2.Http()
      )
      self._local.client = build(
          serviceName=constants.STORAGE_SERVICE_NAME,
          version=self.api_version,
          cache_discovery=False,
          http=http_auth,
          discoveryServiceUrl=self.url,
      )
    return self._local.client

  @client.setter
  def client(self, value):
    """Thread-local setter for unit test mocking."""
    self._local.client = value

  def _get_build_v4_client(self):
    """Lazily initializes and returns the shared BuildV4Client instance."""
    if self._build_v4_client is None:
      self._build_v4_client = build_v4_client.BuildV4Client(creds=self.creds)
    return self._build_v4_client

  def _get_ants_v4_client(self):
    """Lazily initializes and returns the shared AntsV4Client instance."""
    if self._ants_v4_client is None:
      self._ants_v4_client = ants_v4_client.AntsV4Client(
          creds=self.creds,
          credential_refresh_fn=self.credential_refresh_fn,
      )
    return self._ants_v4_client

  def list_branch(self):
    """List all branch with V4 primary & V3 fallback."""
    if rollout_control.use_build_api_v4.is_enabled():
      try:
        return self._get_build_v4_client().list_all_branches()
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning('[Build API V4 Fallback] list_branch failed: %s', e)
    return self.client.branch().list(maxResults=10000).execute()

  def list_target(self, branch):
    """List all target in the branch with V4 primary & V3 fallback."""
    if rollout_control.use_build_api_v4.is_enabled():
      try:
        return self._get_build_v4_client().list_all_targets(branch=branch)
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning('[Build API V4 Fallback] list_target failed: %s', e)
    return self.client.target().list(branch=branch, maxResults=10000).execute()

  def get_branch(self, branch):
    """Get BuildInfo for specific branch with V4 primary & V3 fallback.

    Args:
        branch: A string of branch name to query.

    Returns:
        The branch BuildInfo response dict, or empty string if not found.
    """
    if rollout_control.use_build_api_v4.is_enabled():
      try:
        return self._get_build_v4_client().get_branch(branch=branch)
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning('[Build API V4 Fallback] get_branch failed: %s', e)
    try:
      return self.client.branch().get(resourceId=branch).execute()
    except Exception:  # pylint: disable=broad-exception-caught
      return ''

  def insert_local_build(self, external_id, target, branch):
    """Insert a build record with V4 primary & V3 fallback.

    Args:
        external_id: unique id of build record.
        target: build target.
        branch: build branch.

    Returns:
        A build record object.
    """
    if rollout_control.use_build_api_v4.is_enabled():
      try:
        res = self._get_build_v4_client().insert_local_build(
            external_id=external_id, target=target, branch=branch
        )
        if res:
          if 'buildId' not in res and 'id' in res:
            res['buildId'] = res['id']
          if 'target' not in res or isinstance(res['target'], str):
            res['target'] = {'name': target, 'target': target}
          if 'branch' not in res:
            res['branch'] = branch
        return res
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning(
            '[Build API V4 Fallback] insert_local_build failed: %s', e
        )
    body = {
        'buildId': '',
        'externalId': external_id,
        'branch': branch,
        'target': {'name': target, 'target': target},
        'buildAttemptStatus': 'complete',
    }
    return self.client.build().insert(buildType='local', body=body).execute()

  def insert_build_attempts(self, build_record):
    """Insert a build attempt record with V4 primary & V3 fallback.

    Args:
        build_record: build record.

    Returns:
        A build attempt object.
    """
    if rollout_control.use_build_api_v4.is_enabled():
      try:
        return self._get_build_v4_client().insert_build_attempts(build_record)
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning(
            '[Build API V4 Fallback] insert_build_attempts failed: %s', e
        )
    build_attempt = {'id': 0, 'status': 'complete', 'successful': True}
    target = build_record.get('target')
    if isinstance(target, dict):
      target_name = target.get('name') or target.get('target')
    else:
      target_name = str(target)
    return (
        self.client.buildattempt()
        .insert(
            buildId=build_record['buildId'],
            target=target_name,
            body=build_attempt,
        )
        .execute()
    )

  def insert_invocation(
      self,
      build_record: dict[str, Any],
      invocation_properties: dict[str, str] | None = None,
  ):
    """Insert a build invocation record.

    Args:
        build_record: build record.
        invocation_properties: Additional invocation properties to write into
          the invocation.

    Returns:
        A build invocation object.
    """
    if invocation_properties is None:
      invocation_properties = {}
    sponge_invocation_id = str(uuid.uuid4())
    user_email = metrics_base.get_user_email()
    invocation = {
        'primaryBuild': {
            'buildId': build_record['buildId'],
            'buildTarget': build_record['target']['name'],
            'branch': build_record['branch'],
        },
        'schedulerState': 'running',
        'runner': 'atest',
        'scheduler': 'atest',
        'users': [user_email],
        'properties': (
            [
                {
                    'name': 'sponge_invocation_id',
                    'value': sponge_invocation_id,
                },
                {
                    'name': 'test_uri',
                    'value': (
                        f'{constants.STORAGE2_TEST_URI}{sponge_invocation_id}'
                    ),
                },
            ]
            + [
                {'name': key, 'value': value}
                for key, value in invocation_properties.items()
            ]
        ),
    }
    ants_v4_helper.log_shadow_invocation_insert(invocation)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_invocation_dict(invocation)
        v4_response = v4_client.insert_invocation(v4_body)
        logging.info('[AnTS V4] Success inserting invocation.')
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_INSERT_WRITE,
            result=2,
        )
        return records.InvocationRecord.from_v4_dict(v4_response)
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] insert_invocation encountered state conflict before'
              ' failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] insert_invocation failed with %s. Falling back'
            ' to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_INSERT_WRITE,
            result=1,
        )
        v3_res = self.client.invocation().insert(body=invocation).execute()
        return records.InvocationRecord.from_v3_dict(v3_res)
    else:
      v3_res = self.client.invocation().insert(body=invocation).execute()
      return records.InvocationRecord.from_v3_dict(v3_res)

  def update_invocation(self, invocation):
    """Insert a build invocation record.

    Args:
        invocation: invocation record.

    Returns:
        A invocation object.
    """
    inv = (
        invocation
        if isinstance(invocation, records.InvocationRecord)
        else records.InvocationRecord.from_v3_dict(invocation)
    )
    # Because invocation revision will be update by TF, we need to fetch
    # latest invocation revision to update status correctly.
    invocations = []
    if rollout_control.ants_v4_source_of_truth.is_enabled():
      try:
        if self.creds:
          v4_client = self._get_ants_v4_client()
          invocations = v4_client.list_invocations(
              inv.invocation_id, max_results=10
          ).get('invocations', [])
      except Exception as v4_e:  # pylint: disable=broad-exception-caught
        logging.warning(
            '[AnTS V4 Read Error] Failed V4 list_invocations for %s: %s',
            inv.invocation_id,
            v4_e,
        )

    # Fall back to V3 if V4 is disabled or failed to return invocations.
    if not invocations:
      count = 0
      while count < 5:
        try:
          invocations = (
              self.client.invocation()
              .list(invocationId=inv.invocation_id, maxResults=10)
              .execute()
              .get('invocations', [])
          )
          if invocations:
            break
        except Exception as v3_e:  # pylint: disable=broad-exception-caught
          logging.warning(
              '[AnTS Dual Read Error] Failed V3 list_invocations for %s: %s',
              inv.invocation_id,
              v3_e,
          )
        time.sleep(0.5)
        count += 1

    if invocations:
      latest_revision = invocations[-1].get('revision', '')
      if latest_revision:
        logging.debug(
            'Get latest_revision:%s from invocations:%s',
            latest_revision,
            invocations,
        )
        inv.revision = str(latest_revision)
    ants_v4_helper.log_shadow_invocation_update(inv.to_dict())
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_invocation_dict(inv.to_dict())
        if inv.revision:
          v4_body['revision'] = inv.revision
        v4_response = v4_client.update_invocation(inv.invocation_id, v4_body)
        logging.info(
            '[AnTS V4] Success updating invocation %s.', inv.invocation_id
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_UPDATE_WRITE,
            result=2,
        )
        return records.InvocationRecord.from_v4_dict(v4_response)
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] update_invocation encountered state conflict before'
              ' failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] update_invocation failed with %s. Falling back'
            ' to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_INVOCATION_UPDATE_WRITE,
            result=1,
        )
        v3_res = (
            self.client.invocation()
            .update(resourceId=inv.invocation_id, body=inv.to_dict())
            .execute()
        )
        return records.InvocationRecord.from_v3_dict(v3_res)
    else:
      v3_res = (
          self.client.invocation()
          .update(resourceId=inv.invocation_id, body=inv.to_dict())
          .execute()
      )
      return records.InvocationRecord.from_v3_dict(v3_res)

  def get_invocation(self, invocation_id):
    """Get invocation for specific invocation_id.

    Args:
        invocation_id: A string of invocation id to query.

    Returns:
        The invocation record object.

    Raises:
        RuntimeError: If failed to get invocation.
    """
    if rollout_control.ants_v4_source_of_truth.is_enabled():
      try:
        if self.creds:
          v4_client = self._get_ants_v4_client()
          v4_res = v4_client.get_invocation(invocation_id)
          if v4_res:
            return records.InvocationRecord.from_v4_dict(v4_res)
      except Exception as v4_e:  # pylint: disable=broad-exception-caught
        logging.warning(
            '[AnTS V4 Read Error] Failed V4 get_invocation for %s: %s',
            invocation_id,
            v4_e,
        )

    v3_res = self.client.invocation().get(resourceId=invocation_id).execute()
    return records.InvocationRecord.from_v3_dict(v3_res)

  def insert_work_unit(self, invocation_record):
    """Insert a workunit record.

    Args:
        invocation_record: invocation record.

    Returns:
        the workunit object.
    """
    if isinstance(invocation_record, dict):
      workunit = dict(invocation_record)
    elif hasattr(invocation_record, 'to_dict'):
      workunit = invocation_record.to_dict()
    else:
      workunit = {'invocationId': invocation_record['invocationId']}
    ants_v4_helper.log_shadow_workunit_insert(workunit)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_work_unit_dict(workunit)
        v4_response = v4_client.insert_work_unit(v4_body)
        logging.info('[AnTS V4] Success inserting work unit.')
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_WORK_UNIT_INSERT_WRITE,
            result=2,
        )
        return records.WorkUnitRecord.from_v4_dict(v4_response)
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] insert_work_unit encountered state conflict before'
              ' failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] insert_work_unit failed with %s. Falling back'
            ' to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_WORK_UNIT_INSERT_WRITE,
            result=1,
        )
        v3_res = self.client.workunit().insert(body=workunit).execute()
        return records.WorkUnitRecord.from_v3_dict(v3_res)
    else:
      v3_res = self.client.workunit().insert(body=workunit).execute()
      return records.WorkUnitRecord.from_v3_dict(v3_res)

  def get_work_unit(self, work_unit_id: str):
    """Get metadata for a work unit.

    Args:
        work_unit_id: The work unit ID.

    Returns:
        The work unit object record.
    """
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_response = v4_client.get_work_unit(work_unit_id)
        return records.WorkUnitRecord.from_v4_dict(v4_response)
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error(
            '[AnTS V4 Fallback] get_work_unit failed with %s. Falling back'
            ' to V3.',
            e,
        )
        v3_res = self.client.workunit().get(resourceId=work_unit_id).execute()
        return records.WorkUnitRecord.from_v3_dict(v3_res)
    else:
      v3_res = self.client.workunit().get(resourceId=work_unit_id).execute()
      return records.WorkUnitRecord.from_v3_dict(v3_res)

  def update_work_unit(self, work_unit_id, body):
    """Update a work unit record.

    Args:
        work_unit_id: The work unit ID.
        body: The work unit record dict.

    Returns:
        the work unit object record.
    """
    ants_v4_helper.log_shadow_workunit_update(body)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_work_unit_dict(body)
        v4_response = v4_client.update_work_unit(work_unit_id, v4_body)
        logging.info('[AnTS V4] Success updating work unit %s.', work_unit_id)
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_WORK_UNIT_UPDATE_WRITE,
            result=2,
        )
        return records.WorkUnitRecord.from_v4_dict(v4_response)
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] update_work_unit encountered state conflict before'
              ' failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] update_work_unit failed with %s. Falling back'
            ' to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_WORK_UNIT_UPDATE_WRITE,
            result=1,
        )
        if isinstance(body, dict) and 'id' not in body:
          body['id'] = work_unit_id
        v3_res = (
            self.client.workunit()
            .update(resourceId=work_unit_id, body=body)
            .execute()
        )
        return records.WorkUnitRecord.from_v3_dict(v3_res)
    else:
      if isinstance(body, dict) and 'id' not in body:
        body['id'] = work_unit_id
      v3_res = (
          self.client.workunit()
          .update(resourceId=work_unit_id, body=body)
          .execute()
      )
      return records.WorkUnitRecord.from_v3_dict(v3_res)

  def insert_test_result(self, body):
    """Insert a test result record.

    Args:
        body: The test result record.

    Returns:
        the test result object.
    """
    ants_v4_helper.log_shadow_testresult_insert(body)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_test_result_dict(body)
        v4_response = v4_client.insert_test_result(v4_body)
        logging.info('[AnTS V4] Success inserting test result.')
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_TEST_RESULT_INSERT_WRITE,
            result=2,
        )
        return v4_response
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] insert_test_result encountered state conflict before'
              ' failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] insert_test_result failed with %s. Falling back'
            ' to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_TEST_RESULT_INSERT_WRITE,
            result=1,
        )
        return self.client.testresult().insert(body=body).execute()
    else:
      return self.client.testresult().insert(body=body).execute()

  def batch_insert_test_results(self, body):
    """Batch insert test result records.

    Args:
        body: The batch test result payload (dict or list).

    Returns:
        the batch response object.
    """
    v3_list = body.get('testResults') if isinstance(body, dict) else body
    inv_id = (
        body.get('invocation_id') or body.get('invocationId')
        if isinstance(body, dict)
        else None
    )
    ants_v4_helper.log_shadow_testresult_batchinsert(v3_list)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_batch_test_results_dict(body)
        v4_response = v4_client.batch_insert_test_results(
            v4_body, invocation_id=inv_id
        )
        logging.info('[AnTS V4] Success batch inserting test results.')
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_BATCH_TEST_RESULT_INSERT_WRITE,
            result=2,
        )
        return v4_response
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] batch_insert_test_results encountered state conflict'
              ' before failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] batch_insert_test_results failed with %s.'
            ' Falling back to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_BATCH_TEST_RESULT_INSERT_WRITE,
            result=1,
        )
        return (
            self.client.testresult()
            .batchinsert(body=body)
            .execute(num_retries=3)
        )
    else:
      return (
          self.client.testresult().batchinsert(body=body).execute(num_retries=3)
      )

  def bulk_insert_test_results(self, invocation_id: str, body: dict[str, Any]):
    """Bulk insert test result records.

    Args:
        invocation_id: The invocation ID.
        body: The bulk test result payload (dict or list).

    Returns:
        the bulk insert response object.
    """
    v3_list = body.get('testResults') if isinstance(body, dict) else body
    ants_v4_helper.log_shadow_testresult_bulkinsert(v3_list, invocation_id)
    if rollout_control.write_to_ants_v4.is_enabled():
      try:
        v4_client = self._get_ants_v4_client()
        v4_body = converters.to_v4_batch_test_results_dict(body)
        v4_body['invocation_id'] = invocation_id
        v4_response = v4_client.bulk_insert_test_results(v4_body)
        logging.info('[AnTS V4] Success bulk inserting test results.')
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_BULK_TEST_RESULT_INSERT_WRITE,
            result=2,
        )
        return v4_response
      except Exception as e:  # pylint: disable=broad-exception-caught
        err_str = str(e).lower()
        if (
            'alreadyexists' in err_str
            or 'status 409' in err_str
            or 'aborted' in err_str
        ):
          logging.error(
              '[AnTS V4] bulk_insert_test_results encountered state conflict'
              ' before failing: %s',
              e,
          )
          raise
        logging.error(
            '[AnTS V4 Fallback] bulk_insert_test_results failed with %s.'
            ' Falling back to V3.',
            e,
        )
        metrics.LocalDetectEvent(
            detect_type=atest_enum.DetectType.ANTS_V4_BULK_TEST_RESULT_INSERT_WRITE,
            result=1,
        )
        return (
            self.client.testresult()
            .bulkinsert(invocationId=invocation_id, body=body)
            .execute()
        )
    else:
      return (
          self.client.testresult()
          .bulkinsert(invocationId=invocation_id, body=body)
          .execute()
      )

  def insert_log_association(self, body):
    """Insert a log association record.

    Args:
        body: The log association record.

    Returns:
        the log association object.
    """
    return self.client.logassociation().insert(body=body).execute()

  def upload_test_artifact(
      self,
      resource_id: str,
      invocation_id: str,
      artifact_path: Any = None,
      work_unit_id: str | None = None,
      result_id: str | None = None,
      metadata: dict[str, str] | None = None,
  ):
    """Upload a test artifact using AnTS V4 GCS signed URL flow.

    Args:
        resource_id: The target artifact resource ID.
        invocation_id: The invocation ID.
        artifact_path: Path to the artifact file.
        work_unit_id: Optional work unit ID.
        result_id: Optional result ID.
        metadata: Optional artifact metadata dictionary.

    Returns:
        The response from AnTS V4 clone_test_artifact.
    """
    path_str = str(artifact_path) if artifact_path else ''
    meta = dict(metadata) if metadata else {}
    if not meta:
      meta = {
          'name': os.path.basename(path_str),
          'artifactType': 'HOST_LOG',
      }
    if 'name' not in meta and path_str:
      meta['name'] = os.path.basename(path_str)
    if 'invocationId' not in meta and 'invocation_id' not in meta:
      meta['invocationId'] = invocation_id
    if work_unit_id and 'workUnitId' not in meta and 'work_unit_id' not in meta:
      meta['workUnitId'] = work_unit_id
    if 'size' not in meta and path_str and os.path.exists(path_str):
      meta['size'] = os.path.getsize(path_str)

    v4_metadata = converters.to_v4_test_artifact_dict(meta)
    v4_client = self._get_ants_v4_client()
    return v4_client.upload_artifact(
        resource_id=resource_id,
        invocation_id=invocation_id,
        artifact_path=path_str,
        work_unit_id=work_unit_id,
        result_id=result_id,
        metadata=v4_metadata,
    )
