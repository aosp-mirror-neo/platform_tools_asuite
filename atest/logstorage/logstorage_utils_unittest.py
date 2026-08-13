# Copyright (C) 2024 The Android Open Source Project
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

from unittest import mock
from atest import constants
from atest.logstorage import logstorage_utils
from pyfakefs import fake_filesystem_unittest


class LogstorageUtilsTest(fake_filesystem_unittest.TestCase):

  def setUp(self):
    super().setUp()
    self.setUpPyfakefs()

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_request_upload_returns_True(self):
    res = logstorage_utils.is_upload_enabled(self._get_request_upload_args())

    self.assertTrue(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_disable_upload_returns_False(self):
    res = logstorage_utils.is_upload_enabled(self._get_disable_upload_args())

    self.assertFalse(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', None)
  @mock.patch('atest.constants.TOKEN_FILE_PATH', None)
  def test_is_upload_enabled_missing_credentials_returns_False(self):
    res = logstorage_utils.is_upload_enabled(self._get_request_upload_args())

    self.assertFalse(res)

  @mock.patch('atest.constants.GTF_TARGETS', {})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_missing_google_tradefed_returns_False(self):
    res = logstorage_utils.is_upload_enabled(self._get_request_upload_args())

    self.assertFalse(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_previously_requested_returns_True(self):
    logstorage_utils.is_upload_enabled(self._get_request_upload_args())

    res = logstorage_utils.is_upload_enabled(
        self._get_unspecified_upload_args()
    )

    self.assertTrue(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_previously_disabled_returns_False(self):
    logstorage_utils.is_upload_enabled(self._get_request_upload_args())
    logstorage_utils.is_upload_enabled(self._get_disable_upload_args())

    res = logstorage_utils.is_upload_enabled(
        self._get_unspecified_upload_args()
    )

    self.assertFalse(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  def test_is_upload_enabled_never_requested_returns_False(self):
    res = logstorage_utils.is_upload_enabled(
        self._get_unspecified_upload_args()
    )

    self.assertFalse(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.background_result_upload.is_enabled'
  )
  def test_is_background_upload_enabled(self, mock_is_enabled):
    mock_is_enabled.return_value = True
    res = logstorage_utils.is_background_upload_enabled(
        self._get_unspecified_upload_args()
    )

    self.assertTrue(res)

  @mock.patch('atest.constants.GTF_TARGETS', {'google-tradefed'})
  @mock.patch('atest.constants.CREDENTIAL_FILE_NAME', 'creds.txt')
  @mock.patch('atest.constants.TOKEN_FILE_PATH', 'token.txt')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.background_result_upload.is_enabled'
  )
  def test_is_background_upload_enabled_feature_disabled_returns_False(
      self, mock_is_enabled
  ):
    mock_is_enabled.return_value = False
    res = logstorage_utils.is_background_upload_enabled(
        self._get_unspecified_upload_args()
    )

    self.assertFalse(res)

  def _get_unspecified_upload_args(self):
    """Returns arg dict with no upload flag."""
    return {}

  def _get_disable_upload_args(self):
    """Returns arg dict with disable upload flag."""
    return {constants.DISABLE_UPLOAD_RESULT: True}

  def _get_request_upload_args(self):
    """Returns arg dict with request upload flag."""
    return {constants.REQUEST_UPLOAD_RESULT: True}

  @mock.patch('logging.info')
  @mock.patch('logging.warning')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_invocation_dual_read_v4(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_warn,
      mock_info,
  ):
    mock_is_enabled.return_value = False
    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    self.assertEqual(client.creds, mock_creds)

    v3_inv_list = [{'invocationId': 'inv-123', 'revision': 'rev-2'}]
    mock_list_exec = mock.MagicMock()
    mock_list_exec.execute.return_value = {'invocations': v3_inv_list}
    client.client.invocation.return_value.list.return_value = mock_list_exec

    mock_v4_client = mock_v4_client_cls.return_value
    v4_inv_list = [{'invocationId': 'inv-123', 'revision': 'rev-2'}]
    mock_v4_client.list_invocations.return_value = {'invocations': v4_inv_list}

    invocation = {'invocationId': 'inv-123'}
    client.update_invocation(invocation)

    mock_v4_client.list_invocations.assert_called_once_with(
        'inv-123', max_results=10
    )
    # Verifies that real compare_invocation_list_responses ran and logged 0
    # warnings/diffs.
    mock_warn.assert_not_called()
    mock_info.assert_called()

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('logging.warning')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_invocation_dual_read_v4_mismatch(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_warn,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = False
    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)

    v3_inv_list = [{'invocationId': 'inv-123', 'schedulerState': 'RUNNING'}]
    mock_list_exec = mock.MagicMock()
    mock_list_exec.execute.return_value = {'invocations': v3_inv_list}
    client.client.invocation.return_value.list.return_value = mock_list_exec

    mock_v4_client = mock_v4_client_cls.return_value
    v4_inv_list = [{'invocationId': 'inv-123', 'schedulerState': 'CANCELLED'}]
    mock_v4_client.list_invocations.return_value = {'invocations': v4_inv_list}

    client.update_invocation({'invocationId': 'inv-123'})
    # Verifies that when V4 returns differing invocation properties,
    # a mismatch warning is logged.
    mock_warn.assert_called()

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v3_invocation_dict')
  @mock.patch('atest.logstorage.converters.to_v4_invocation_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_invocation_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_to_v3,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_to_v3.return_value = {'invocationId': 'inv-123', 'status': 'PASS'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_invocation.return_value = {'invocationId': 'inv-123'}

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_build_record = {
        'buildId': 'L1234567',
        'target': {'name': 'test_target'},
        'branch': 'aosp-main',
    }
    res = client.insert_invocation(mock_build_record)

    mock_v4_client.insert_invocation.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_INVOCATION_INSERT_WRITE,
        result=2,
    )
    client.client.invocation.return_value.insert.assert_not_called()
    self.assertEqual(res.invocation_id, 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_invocation_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_invocation_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_invocation.side_effect = RuntimeError('500 Internal')

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'invocationId': 'inv-123', 'v3': True}
    client.client.invocation.return_value.insert.return_value = mock_v3_exec

    mock_build_record = {
        'buildId': 'L1234567',
        'target': {'name': 'test_target'},
        'branch': 'aosp-main',
    }
    res = client.insert_invocation(mock_build_record)

    mock_v4_client.insert_invocation.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_INVOCATION_INSERT_WRITE,
        result=1,
    )
    client.client.invocation.return_value.insert.assert_called_once()
    self.assertEqual(res.invocation_id, 'inv-123')

  @mock.patch('atest.logstorage.converters.to_v4_invocation_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_invocation_exclusive_v4_conflict_raises(
      self, mock_build, mock_is_enabled, mock_v4_client_cls, mock_to_v4
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_invocation.side_effect = RuntimeError(
        '409 AlreadyExists'
    )

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)

    mock_build_record = {
        'buildId': 'L1234567',
        'target': {'name': 'test_target'},
        'branch': 'aosp-main',
    }
    with self.assertRaises(RuntimeError):
      client.insert_invocation(mock_build_record)
    client.client.invocation.return_value.insert.assert_not_called()

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v3_work_unit_dict')
  @mock.patch('atest.logstorage.converters.to_v4_work_unit_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_work_unit_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_to_v3,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_work_unit.return_value = {
        'id': 'wu-123',
        'invocation_id': 'inv-123',
    }

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_inv_record = {'invocationId': 'inv-123'}
    res = client.insert_work_unit(mock_inv_record)

    mock_v4_client.insert_work_unit.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_WORK_UNIT_INSERT_WRITE,
        result=2,
    )
    client.client.workunit.return_value.insert.assert_not_called()
    self.assertEqual(res.work_unit_id, 'wu-123')
    self.assertEqual(res.invocation_id, 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_work_unit_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_work_unit_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_work_unit.side_effect = RuntimeError('500 Internal')

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {
        'id': 'wu-123',
        'invocationId': 'inv-123',
    }
    client.client.workunit.return_value.insert.return_value = mock_v3_exec

    mock_inv_record = {'invocationId': 'inv-123'}
    res = client.insert_work_unit(mock_inv_record)

    mock_v4_client.insert_work_unit.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_WORK_UNIT_INSERT_WRITE,
        result=1,
    )
    client.client.workunit.return_value.insert.assert_called_once()
    self.assertEqual(res.work_unit_id, 'wu-123')

  @mock.patch('atest.logstorage.converters.to_v4_work_unit_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_work_unit_exclusive_v4_conflict_raises(
      self, mock_build, mock_is_enabled, mock_v4_client_cls, mock_to_v4
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_work_unit.side_effect = RuntimeError(
        '409 AlreadyExists'
    )

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)

    mock_inv_record = {'invocationId': 'inv-123'}
    with self.assertRaises(RuntimeError):
      client.insert_work_unit(mock_inv_record)
    client.client.workunit.return_value.insert.assert_not_called()

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_invocation_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_invocation_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.list_invocations.return_value = {'invocations': []}
    mock_v4_client.update_invocation.return_value = {
        'invocationId': 'inv-123',
        'schedulerState': 'COMPLETED',
    }

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_inv_record = {'invocationId': 'inv-123'}
    res = client.update_invocation(mock_inv_record)

    mock_v4_client.update_invocation.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_INVOCATION_UPDATE_WRITE,
        result=2,
    )
    client.client.invocation.return_value.update.assert_not_called()
    self.assertEqual(res.invocation_id, 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_invocation_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_invocation_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.get_invocation.return_value = {'invocationId': 'inv-123'}
    mock_v4_client.update_invocation.side_effect = RuntimeError('500 Internal')

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'invocationId': 'inv-123'}
    client.client.invocation.return_value.update.return_value = mock_v3_exec

    mock_inv_record = {'invocationId': 'inv-123'}
    res = client.update_invocation(mock_inv_record)

    mock_v4_client.update_invocation.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_INVOCATION_UPDATE_WRITE,
        result=1,
    )
    client.client.invocation.return_value.update.assert_called_once()
    self.assertEqual(res.invocation_id, 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_work_unit_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_work_unit_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'id': 'wu-123', 'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.update_work_unit.return_value = {
        'id': 'wu-123',
        'invocationId': 'inv-123',
    }

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    res = client.update_work_unit('wu-123', {'id': 'wu-123'})

    mock_v4_client.update_work_unit.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_WORK_UNIT_UPDATE_WRITE,
        result=2,
    )
    client.client.workunit.return_value.update.assert_not_called()
    self.assertEqual(res.work_unit_id, 'wu-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_work_unit_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_work_unit_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'id': 'wu-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.update_work_unit.side_effect = RuntimeError('500 Error')

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'id': 'wu-123'}
    client.client.workunit.return_value.update.return_value = mock_v3_exec

    res = client.update_work_unit('wu-123', {'id': 'wu-123'})

    mock_v4_client.update_work_unit.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_WORK_UNIT_UPDATE_WRITE,
        result=1,
    )
    client.client.workunit.return_value.update.assert_called_once()
    self.assertEqual(res.work_unit_id, 'wu-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_test_result_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_test_result_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_test_result.return_value = {
        'invocation_id': 'inv-123',
        'work_unit_id': 'wu-123',
    }

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_tr_record = {'invocationId': 'inv-123', 'workUnitId': 'wu-123'}
    res = client.insert_test_result(mock_tr_record)

    mock_v4_client.insert_test_result.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_TEST_RESULT_INSERT_WRITE,
        result=2,
    )
    client.client.testresult.return_value.insert.assert_not_called()
    self.assertEqual(res.get('invocation_id'), 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_test_result_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_insert_test_result_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4.return_value = {'invocationId': 'inv-123'}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.insert_test_result.side_effect = RuntimeError('500 Internal')

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'invocationId': 'inv-123'}
    client.client.testresult.return_value.insert.return_value = mock_v3_exec

    mock_tr_record = {'invocationId': 'inv-123'}
    res = client.insert_test_result(mock_tr_record)

    mock_v4_client.insert_test_result.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_TEST_RESULT_INSERT_WRITE,
        result=1,
    )
    client.client.testresult.return_value.insert.assert_called_once()
    self.assertEqual(res.get('invocationId'), 'inv-123')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_batch_test_results_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_batch_insert_test_results_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4_batch,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4_batch.return_value = {'testResults': [{'invocationId': 'inv-1'}]}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.batch_insert_test_results.return_value = {'status': 'OK'}

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    res = client.batch_insert_test_results([{'invocationId': 'inv-1'}])

    mock_v4_client.batch_insert_test_results.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_BATCH_TEST_RESULT_INSERT_WRITE,
        result=2,
    )
    client.client.testresult.return_value.batchinsert.assert_not_called()
    self.assertEqual(res, {'status': 'OK'})

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_batch_test_results_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_batch_insert_test_results_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4_batch,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4_batch.return_value = {'testResults': []}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.batch_insert_test_results.side_effect = RuntimeError(
        '500 Error'
    )

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'status': 'V3_OK'}
    client.client.testresult.return_value.batchinsert.return_value = (
        mock_v3_exec
    )

    res = client.batch_insert_test_results([{'invocationId': 'inv-1'}])

    mock_v4_client.batch_insert_test_results.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=(
            logstorage_utils.atest_enum.DetectType.ANTS_V4_BATCH_TEST_RESULT_INSERT_WRITE
        ),
        result=1,
    )

    client.client.testresult.return_value.batchinsert.assert_called_once()
    self.assertEqual(res, {'status': 'V3_OK'})

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_batch_test_results_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_bulk_insert_test_results_exclusive_v4_success(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4_batch,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4_batch.return_value = {'testResults': [{'invocationId': 'inv-1'}]}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.bulk_insert_test_results.return_value = {'status': 'OK'}

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    res = client.bulk_insert_test_results('inv-1', [{'invocationId': 'inv-1'}])

    mock_v4_client.bulk_insert_test_results.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_BULK_TEST_RESULT_INSERT_WRITE,
        result=2,
    )
    client.client.testresult.return_value.bulkinsert.assert_not_called()
    self.assertEqual(res, {'status': 'OK'})

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('atest.logstorage.converters.to_v4_batch_test_results_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.write_to_ants_v4.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_bulk_insert_test_results_exclusive_v4_fallback_to_v3(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_to_v4_batch,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_to_v4_batch.return_value = {'testResults': []}
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.bulk_insert_test_results.side_effect = RuntimeError(
        '500 Error'
    )

    mock_creds = mock.MagicMock()
    client = logstorage_utils.BuildClient(mock_creds)
    mock_v3_exec = mock.MagicMock()
    mock_v3_exec.execute.return_value = {'status': 'V3_OK'}
    client.client.testresult.return_value.bulkinsert.return_value = mock_v3_exec

    client.bulk_insert_test_results('inv-1', [{'invocationId': 'inv-1'}])

    mock_v4_client.bulk_insert_test_results.assert_called_once()
    mock_detect_event.assert_called_once_with(
        detect_type=(
            logstorage_utils.atest_enum.DetectType.ANTS_V4_BULK_TEST_RESULT_INSERT_WRITE
        ),
        result=1,
    )

    client.client.testresult.return_value.bulkinsert.assert_called_once()

  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.ants_v4_source_of_truth.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_get_invocation_ants_v4_source_of_truth_success(
      self, mock_build, mock_is_enabled, mock_v4_client_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.get_invocation.return_value = {
        'invocationId': 'inv-v4',
        'runner': 'atest',
    }

    client = logstorage_utils.BuildClient(mock.MagicMock())
    mock_get_exec = mock.MagicMock()
    mock_get_exec.execute.return_value = {
        'invocationId': 'inv-v4',
        'runner': 'atest',
    }
    client.client.invocation.return_value.get.return_value = mock_get_exec

    res = client.get_invocation('inv-v4')

    mock_v4_client.get_invocation.assert_called_once_with('inv-v4')
    client.client.invocation.return_value.get.assert_called_once_with(
        resourceId='inv-v4'
    )
    self.assertEqual(res.invocation_id, 'inv-v4')

  @mock.patch('atest.metrics.metrics.LocalDetectEvent')
  @mock.patch('logging.warning')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.ants_v4_source_of_truth.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_get_invocation_ants_v4_source_of_truth_mismatch_logs_metric(
      self,
      mock_build,
      mock_is_enabled,
      mock_v4_client_cls,
      mock_warn,
      mock_detect_event,
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.get_invocation.return_value = {
        'invocationId': 'inv-1',
        'schedulerState': 'COMPLETED',
    }

    client = logstorage_utils.BuildClient(mock.MagicMock())
    mock_get_exec = mock.MagicMock()
    mock_get_exec.execute.return_value = {
        'invocationId': 'inv-1',
        'schedulerState': 'RUNNING',
    }
    client.client.invocation.return_value.get.return_value = mock_get_exec

    res = client.get_invocation('inv-1')

    mock_warn.assert_called()
    mock_detect_event.assert_called_once_with(
        detect_type=logstorage_utils.atest_enum.DetectType.ANTS_V4_INVOCATION_READ_MISMATCH,
        result=1,
    )
    # Verifies source of truth is V4 (COMPLETED state)
    self.assertEqual(res.scheduler_state, 'COMPLETED')

  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.ants_v4_source_of_truth.is_enabled'
  )
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_update_invocation_ants_v4_source_of_truth(
      self, mock_build, mock_is_enabled, mock_v4_client_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_client_cls.return_value
    v4_inv_list = [{'invocationId': 'inv-123', 'revision': 'v4-rev-10'}]
    mock_v4_client.list_invocations.return_value = {'invocations': v4_inv_list}

    client = logstorage_utils.BuildClient(mock.MagicMock())
    v3_inv_list = [{'invocationId': 'inv-123', 'revision': 'v3-rev-5'}]
    mock_list_exec = mock.MagicMock()
    mock_list_exec.execute.return_value = {'invocations': v3_inv_list}
    client.client.invocation.return_value.list.return_value = mock_list_exec

    inv = {'invocationId': 'inv-123'}
    client.update_invocation(inv)

    mock_v4_client.list_invocations.assert_called_once_with(
        'inv-123', max_results=10
    )
    mock_list_exec.execute.assert_called_once()

  @mock.patch('httplib2.Http')
  @mock.patch(
      'builtins.open', new_callable=mock.mock_open, read_data=b'content'
  )
  @mock.patch('atest.logstorage.converters.to_v4_test_artifact_dict')
  @mock.patch('atest.logstorage.ants_v4_client.AntsV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  def test_upload_test_artifact_v4_success(
      self,
      mock_build,
      mock_v4_client_cls,
      mock_to_v4_artifact,
      mock_file,
      mock_http_cls,
  ):
    mock_v4_client = mock_v4_client_cls.return_value
    mock_v4_client.get_test_artifact_upload_url.return_value = {
        'signedUrl': 'http://gcs/upload',
        'uploadToken': 'tok-123',
    }
    mock_v4_client.clone_test_artifact.return_value = {'resourceId': 'res-1'}
    mock_to_v4_artifact.return_value = {'contentType': 'text/plain'}

    mock_http = mock_http_cls.return_value
    mock_resp = mock.MagicMock()
    mock_resp.status = 200
    mock_http.request.return_value = (mock_resp, b'OK')

    client = logstorage_utils.BuildClient(mock.MagicMock())
    res = client.upload_test_artifact(
        resource_id='res-1',
        invocation_id='inv-123',
        work_unit_id='wu-123',
        artifact_path='/tmp/log.txt',
        metadata={'contentType': 'text/plain'},
    )

    mock_v4_client.get_test_artifact_upload_url.assert_called_once_with(
        resource_id='res-1',
        invocation_id='inv-123',
        work_unit_id='wu-123',
        result_id=None,
    )
    mock_http.request.assert_called_once_with(
        'http://gcs/upload',
        method='PUT',
        body=b'content',
        headers={'Content-Type': 'text/plain'},
    )
    mock_v4_client.clone_test_artifact.assert_called_once_with(
        resource_id='res-1',
        invocation_id='inv-123',
        upload_token='tok-123',
        body={'contentType': 'text/plain'},
    )
    self.assertEqual(res, {'resourceId': 'res-1'})

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_list_branch_v4_success(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.list_all_branches.return_value = {'branches': ['git_main']}

    client = logstorage_utils.BuildClient(mock.MagicMock())
    res = client.list_branch()

    mock_v4_client.list_all_branches.assert_called_once()
    self.assertEqual(res, {'branches': ['git_main']})

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_list_branch_v4_fallback_to_v3(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.list_all_branches.side_effect = Exception('V4 Error')

    client = logstorage_utils.BuildClient(mock.MagicMock())
    client.client = mock.MagicMock()
    client.client.branch().list.return_value.execute.return_value = {
        'branches': ['v3_main']
    }

    res = client.list_branch()

    client.client.branch().list.assert_called_once_with(maxResults=10000)
    self.assertEqual(res, {'branches': ['v3_main']})

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_list_target_v4_success(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.list_all_targets.return_value = {
        'targets': [{'name': 'target1'}]
    }

    client = logstorage_utils.BuildClient(mock.MagicMock())
    res = client.list_target('git_main')

    mock_v4_client.list_all_targets.assert_called_once_with(branch='git_main')
    self.assertEqual(res, {'targets': [{'name': 'target1'}]})

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_get_branch_v4_success(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.get_branch.return_value = {'name': 'git_main'}

    client = logstorage_utils.BuildClient(mock.MagicMock())
    res = client.get_branch('git_main')

    mock_v4_client.get_branch.assert_called_once_with(branch='git_main')
    self.assertEqual(res, {'name': 'git_main'})

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_insert_local_build_v4_success(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.insert_local_build.return_value = {
        'build': {'buildId': 'L123'},
        'buildId': 'L123',
    }

    client = logstorage_utils.BuildClient(mock.MagicMock())
    res = client.insert_local_build('ext-123', 'target1', 'git_main')

    mock_v4_client.insert_local_build.assert_called_once_with(
        external_id='ext-123', target='target1', branch='git_main'
    )
    self.assertEqual(
        res,
        {
            'build': {'buildId': 'L123'},
            'buildId': 'L123',
            'target': {'name': 'target1', 'target': 'target1'},
            'branch': 'git_main',
        },
    )

  @mock.patch('atest.logstorage.build_v4_client.BuildV4Client')
  @mock.patch('atest.logstorage.logstorage_utils.build')
  @mock.patch(
      'atest.logstorage.logstorage_utils.rollout_control.use_build_api_v4.is_enabled'
  )
  def test_insert_build_attempts_v4_success(
      self, mock_is_enabled, mock_build, mock_v4_cls
  ):
    mock_is_enabled.return_value = True
    mock_v4_client = mock_v4_cls.return_value
    mock_v4_client.insert_build_attempts.return_value = {
        'buildAttempt': {'id': '0'}
    }

    client = logstorage_utils.BuildClient(mock.MagicMock())
    build_record = {
        'buildId': 'L123',
        'target': {'name': 'target1', 'target': 'target1'},
    }
    res = client.insert_build_attempts(build_record)

    mock_v4_client.insert_build_attempts.assert_called_once_with(build_record)
    self.assertEqual(res, {'buildAttempt': {'id': '0'}})
