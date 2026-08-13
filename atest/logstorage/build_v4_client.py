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

"""Atest Android Build V4 REST API client implementation."""

import json
import logging
import time
import urllib.parse
from atest import constants
import httplib2


class BuildV4Client:
  """Client for interacting with Android Build V4 OnePlatform API."""

  def __init__(
      self,
      creds=None,
      host=None,
      user_project=None,
  ):
    self._host = host or getattr(
        constants, 'BUILD_SERVICE_URL', 'https://androidbuild-pa.googleapis.com'
    )
    self._user_project = user_project or getattr(
        constants, 'BUILD_API_USER_PROJECT', 'android-build-fetch-artifact'
    )
    self._http = creds.authorize(httplib2.Http()) if creds else httplib2.Http()

  def _request(self, method, path, body=None, params=None):
    """Perform HTTP request to the OnePlatform endpoint with retry policy."""
    url = f'{self._host}{path}'
    if params:
      url += '?' + urllib.parse.urlencode(
          {k: v for k, v in params.items() if v is not None}
      )

    headers = {'Content-Type': 'application/json'}
    if self._user_project:
      headers['X-Goog-User-Project'] = self._user_project

    body_str = json.dumps(body) if body is not None else None

    max_attempts = 5
    backoff = 1.0
    max_backoff = 32.0
    backoff_multiplier = 2.0
    retryable_statuses = (500, 502, 503, 504)

    for attempt in range(1, max_attempts + 1):
      if attempt == 1:
        logging.debug('BuildV4Client: %s %s', method, url)
      else:
        logging.debug(
            'BuildV4Client (attempt %d/%d): %s %s',
            attempt,
            max_attempts,
            method,
            url,
        )

      try:
        response, content = self._http.request(
            url, method=method, body=body_str, headers=headers
        )
      except Exception as e:  # pylint: disable=broad-exception-caught
        if attempt == max_attempts:
          raise
        logging.warning(
            'BuildV4Client request %s %s failed with exception %s. Retrying...',
            method,
            url,
            e,
        )
        time.sleep(backoff)
        backoff = min(backoff * backoff_multiplier, max_backoff)
        continue

      logging.debug('BuildV4Client response status: %s', response.status)
      if response.status in (200, 201, 204):
        if content:
          return json.loads(content.decode('utf-8'))
        return None

      if response.status in retryable_statuses and attempt < max_attempts:
        logging.warning(
            'BuildV4Client request %s %s failed with retryable status %s.'
            ' Retrying in %.1fs...',
            method,
            url,
            response.status,
            backoff,
        )
        time.sleep(backoff)
        backoff = min(backoff * backoff_multiplier, max_backoff)
        continue

      raise RuntimeError(
          f'Request to {url} failed with status {response.status}: '
          f"{content.decode('utf-8') if content else ''}"
      )

  # --- Branch Service ---

  def list_branches(self, page_size=100, page_token=None):
    """List branches."""
    params = {'pageSize': page_size}
    if page_token:
      params['pageToken'] = page_token
    return self._request('GET', '/v4/branches', params=params)

  def list_all_branches(self, page_size=100):
    """List all branches by iterating through pages with normalized keys."""
    branches = []
    page_token = None
    while True:
      res = self.list_branches(page_size=page_size, page_token=page_token)
      if not res:
        break
      branches.extend(res.get('branches', []))
      page_token = res.get('nextPageToken')
      if not page_token:
        break

    for b in branches:
      if isinstance(b, dict):
        if 'name' in b and 'branch' not in b:
          b['branch'] = b['name']
        elif 'branch' in b and 'name' not in b:
          b['name'] = b['branch']

    return {'branches': branches}

  def get_branch(self, branch):
    """Get metadata for a specific branch."""
    return self._request(
        'GET', f'/v4/branches/{urllib.parse.quote(branch, safe="")}'
    )

  # --- Target Service ---

  def list_targets(self, branch, page_size=100, page_token=None):
    """List targets in a branch."""
    params = {'pageSize': page_size}
    if page_token:
      params['pageToken'] = page_token
    return self._request(
        'GET',
        f'/v4/branches/{urllib.parse.quote(branch, safe="")}/targets',
        params=params,
    )

  def list_all_targets(self, branch, page_size=100):
    """List all targets in a branch with pagination and normalized keys."""
    targets = []
    page_token = None
    while True:
      res = self.list_targets(
          branch, page_size=page_size, page_token=page_token
      )
      if not res:
        break
      targets.extend(res.get('targets', []))
      page_token = res.get('nextPageToken')
      if not page_token:
        break

    for t in targets:
      if isinstance(t, dict):
        if 'name' in t and 'target' not in t:
          t['target'] = t['name']
        elif 'target' in t and 'name' not in t:
          t['name'] = t['target']

    return {'targets': targets}

  def get_target(self, branch, target):
    """Get metadata for a specific target."""
    return self._request(
        'GET',
        f'/v4/branches/{urllib.parse.quote(branch, safe="")}/targets/{urllib.parse.quote(target, safe="")}',
    )

  # --- Build & BuildAttempt Services ---

  def insert_local_build(self, external_id, target, branch):
    """Insert a local build record."""
    body = {
        'externalId': external_id,
        'branch': branch,
        'target': {
            'name': target,
            'target': target,
        },
        'buildAttemptStatus': 'complete',
    }
    params = {'buildType': 'LOCAL'}
    res = self._request('POST', '/v4/builds', body=body, params=params)
    if res and isinstance(res, dict):
      build_obj = (
          res.get('build') if isinstance(res.get('build'), dict) else res
      )
      if 'buildId' in build_obj and 'buildId' not in res:
        res['buildId'] = build_obj['buildId']
      elif 'id' in build_obj and 'buildId' not in res:
        res['buildId'] = build_obj['id']
      if 'target' not in res or isinstance(res['target'], str):
        res['target'] = {'name': target, 'target': target}
      if 'branch' not in res:
        res['branch'] = branch
    return res

  def insert_build_attempts(self, build_record):
    """Insert a build attempt record."""
    build_id = (
        build_record.get('buildId')
        or build_record.get('build_id')
        or build_record.get('id')
        or build_record.get('build', {}).get('buildId')
    )
    target = (
        build_record.get('target')
        or build_record.get('buildTarget')
        or build_record.get('build_target')
    )
    if isinstance(target, dict):
      target = target.get('name') or target.get('target')

    body = {
        'buildAttempt': {
            'status': 'complete',
            'successful': True,
        }
    }
    return self._request(
        'POST',
        f'/v4/builds/{urllib.parse.quote(str(build_id), safe="")}/{urllib.parse.quote(str(target), safe="")}/attempts',
        body=body,
    )
