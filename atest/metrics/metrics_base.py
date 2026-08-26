# Copyright 2018, The Android Open Source Project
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

"""Metrics base class."""

from __future__ import print_function

import getpass
import logging
import os
import socket
import subprocess
import time
import uuid

from atest import constants
from atest.metrics import clearcut_client
from atest.proto import clientanalytics_pb2
from atest.proto import external_user_log_pb2
from atest.proto import internal_user_log_pb2

INTERNAL_USER = 0
EXTERNAL_USER = 1

ATEST_EVENTS = {
    INTERNAL_USER: internal_user_log_pb2.AtestLogEventInternal,
    EXTERNAL_USER: external_user_log_pb2.AtestLogEventExternal,
}
# log source
ATEST_LOG_SOURCE = {INTERNAL_USER: 971, EXTERNAL_USER: 934}


def get_user_email():
  """Get user mail in git config.

  Returns:
      user's email.
  """
  try:
    output = subprocess.check_output(
        ['git', 'config', '--get', 'user.email'], universal_newlines=True
    )
    return output.strip() if output else ''
  except OSError:
    # OSError can be raised when running atest_unittests on a host
    # without git being set up.
    logging.debug(
        'Unable to determine if this is an external run, git is not found.'
    )
  except subprocess.CalledProcessError:
    logging.debug(
        'Unable to determine if this is an external run, email '
        'is not found in git config.'
    )
  return ''


def get_user_type():
  """Get user type.

  Determine the internal user by passing at least one check:
    - whose git mail domain is from google
    - whose hostname is from google
  Otherwise is external user.

  Returns:
      INTERNAL_USER if user is internal, EXTERNAL_USER otherwise.
  """
  email = get_user_email()
  if email.endswith(constants.INTERNAL_EMAIL):
    return INTERNAL_USER

  try:
    hostname = socket.getfqdn()
    if hostname and any((x in hostname) for x in constants.INTERNAL_HOSTNAME):
      return INTERNAL_USER
  except IOError:
    logging.debug(
        'Unable to determine if this is an external run, hostname is not found.'
    )
  return EXTERNAL_USER


def get_user_key():
  """Get user key."""
  key = uuid.uuid5(uuid.NAMESPACE_DNS, get_user_email())
  return key


def is_agent_invocation(invoker_info_name=None, invoker_info_session_id=None):
  """Checks if caller is agent (jetski, gemini) or human.

  go/invoker-info is used as a heuristic for case when tool is invoked by an
  agent.

  Args:
      invoker_info_name: The invoker name string or None to read from env.
      invoker_info_session_id: The session id string or None to read from env.

  Returns:
      A tuple of (caller enum, session_id string or None).
  """
  if invoker_info_name is None:
    invoker_info_name = os.environ.get('INVOKER_INFO_NAME')
  if invoker_info_session_id is None:
    invoker_info_session_id = os.environ.get('INVOKER_INFO_SESSION_ID')

  if invoker_info_name is not None and (
      'jetski' in invoker_info_name or 'gemini' in invoker_info_name
  ):
    return (
        internal_user_log_pb2.AtestLogEventInternal.AGENT,
        invoker_info_session_id,
    )
  return internal_user_log_pb2.AtestLogEventInternal.HUMAN, None


def is_abfs_workspace(repo_path):
  """Checks if repo_path is located within an ABFS workspace.

  Args:
      repo_path: A path to check.

  Returns:
      True if repo_path is located within an ABFS workspace, False otherwise.
  """
  cur = os.path.abspath(repo_path)
  while True:
    if os.path.exists(os.path.join(cur, '.abfs.ws')):
      return True
    parent = os.path.dirname(cur)
    if parent == cur:
      return False
    cur = parent


def is_repo_workspace(repo_path):
  """Checks if repo_path is located within a repo workspace.

  Args:
      repo_path: A path to check.

  Returns:
      True if repo_path is located within a repo workspace, False otherwise.
  """
  cur = os.path.abspath(repo_path)
  while True:
    if os.path.isdir(os.path.join(cur, '.repo')):
      return True
    parent = os.path.dirname(cur)
    if parent == cur:
      return False
    cur = parent


def current_workspace_type():
  """Returns the type of the current workspace.

  Returns:
      The type of the current workspace.
  """
  cwd = os.getcwd()
  if is_abfs_workspace(cwd):
    return internal_user_log_pb2.AtestLogEventInternal.ABFS
  if cwd.startswith('/google/cog/'):
    return internal_user_log_pb2.AtestLogEventInternal.COG
  if is_repo_workspace(cwd):
    return internal_user_log_pb2.AtestLogEventInternal.LOCAL_GIT
  return internal_user_log_pb2.AtestLogEventInternal.WORKSPACE_TYPE_UNSPECIFIED


class MetricsBase:
  """Class for separating allowed fields and sending metric."""

  _run_id = str(uuid.uuid4())
  user_type = get_user_type()
  if user_type == INTERNAL_USER:
    _user_key = getpass.getuser()
  else:
    try:
      # pylint: disable=protected-access
      _user_key = str(get_user_key())
      # pylint: disable=broad-except
    except Exception:
      _user_key = str(uuid.UUID(int=0))

  _log_source = ATEST_LOG_SOURCE[user_type]
  cc = clearcut_client.Clearcut(_log_source)
  tool_name = None
  sub_tool_name = ''

  def __new__(cls, **kwargs):
    """Send metric event to clearcut.

    Args:
        **kwargs: A dict of named arguments.

    Returns:
        A Clearcut instance.
    """
    # pylint: disable=no-member
    if not cls.tool_name:
      logging.debug('There is no tool_name, and metrics stops sending.')
      return None
    allowed = (
        {constants.EXTERNAL}
        if cls.user_type == EXTERNAL_USER
        else {constants.EXTERNAL, constants.INTERNAL}
    )
    fields = [
        k
        for k, v in vars(cls).items()
        if not k.startswith('_') and v in allowed
    ]
    fields_and_values = {}
    for field in fields:
      if field in kwargs:
        fields_and_values[field] = kwargs.pop(field)
    params = {
        'user_key': cls._user_key,
        'run_id': cls._run_id,
        'user_type': cls.user_type,
        'tool_name': cls.tool_name,
        'sub_tool_name': cls.sub_tool_name,
        cls._EVENT_NAME: fields_and_values,
    }
    if cls.user_type == INTERNAL_USER:
      caller, session_id = is_agent_invocation()
      params['caller'] = caller
      if session_id:
        params['session_id'] = session_id
      params['workspace_type'] = current_workspace_type()
    log_event = cls._build_full_event(ATEST_EVENTS[cls.user_type](**params))
    cls.cc.log(log_event)
    return cls.cc

  @classmethod
  def get_run_id(cls) -> str:
    """Returns the unique run id set for the current invocation."""
    return cls._run_id

  @classmethod
  def _build_full_event(cls, atest_event):
    """This is all protobuf building you can ignore.

    Args:
        cls: this class object.
        atest_event: A client_pb2.AtestLogEvent instance.

    Returns:
        A clientanalytics_pb2.LogEvent instance.
    """
    log_event = clientanalytics_pb2.LogEvent()
    log_event.event_time_ms = int(time.time() * 1000)
    log_event.source_extension = atest_event.SerializeToString()
    return log_event
