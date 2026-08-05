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

"""Atest AnTS V4 REST API client implementation."""

import json
import logging
import time
import urllib.parse
import httplib2


class AntsV4Client:
  """Client for interacting with AnTS V4 OnePlatform API."""

  def __init__(
      self, creds, host='https://androidteststorage.pa.googleapis.com'
  ):
    self._host = host
    self._http = creds.authorize(httplib2.Http()) if creds else httplib2.Http()

  def _request(self, method, path, body=None, params=None):
    """Perform HTTP request to the OnePlatform endpoint with retry policy."""
    url = f'{self._host}{path}'
    if params:
      url += '?' + urllib.parse.urlencode(params)

    headers = {'Content-Type': 'application/json'}
    body_str = json.dumps(body) if body is not None else None

    max_attempts = 5
    backoff = 1.0
    max_backoff = 32.0
    backoff_multiplier = 2.0
    retryable_statuses = (500, 502, 503, 504)

    for attempt in range(1, max_attempts + 1):
      if attempt == 1:
        logging.debug('AntsV4Client: %s %s', method, url)
      else:
        logging.debug(
            'AntsV4Client (attempt %d/%d): %s %s',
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
            'AntsV4Client request %s %s failed with exception %s. Retrying...',
            method,
            url,
            e,
        )
        time.sleep(backoff)
        backoff = min(backoff * backoff_multiplier, max_backoff)
        continue

      logging.debug('AntsV4Client response status: %s', response.status)
      if response.status in (200, 201, 204):
        if content:
          return json.loads(content.decode('utf-8'))
        return None

      if response.status in retryable_statuses and attempt < max_attempts:
        logging.warning(
            'AntsV4Client request %s %s failed with retryable status %s.'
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

  def _wrap_body(self, body):
    """Wrap entity payload in {'body': body} for OnePlatform RPCs."""
    if isinstance(body, dict) and 'body' in body:
      return body
    return {'body': body}

  # --- Invocation Service ---

  def get_invocation(self, invocation_id):
    """Get metadata for an existing invocation ID."""
    if hasattr(invocation_id, 'resource_id'):
      invocation_id = invocation_id.resource_id
    return self._request('GET', f'/v4/invocations/{invocation_id}')

  def insert_invocation(self, body):
    """Register a new invocation."""
    return self._request('POST', '/v4/invocations', body=self._wrap_body(body))

  def list_invocations(self, invocation_id, max_results=10):
    """List invocations matching an ID."""
    params = {
        'invocation_id': invocation_id,
        'max_results': max_results,
    }
    return self._request('GET', '/v4/invocations', params=params)

  def update_invocation(self, invocation_id, body):
    """Update an invocation."""
    return self._request(
        'PUT', f'/v4/invocations/{invocation_id}', body=self._wrap_body(body)
    )

  # --- WorkUnit Service ---

  def get_work_unit(self, work_unit_id):
    """Get metadata for a work unit."""
    return self._request('GET', f'/v4/workunits/{work_unit_id}')

  def insert_work_unit(self, body):
    """Insert a work unit."""
    return self._request('POST', '/v4/workunits', body=self._wrap_body(body))

  def list_work_units(self, invocation_id, max_results=1000):
    """List work units for an invocation."""
    params = {
        'invocation_id': invocation_id,
        'max_results': max_results,
    }
    return self._request('GET', '/v4/workunits', params=params)

  def update_work_unit(self, work_unit_id, body):
    """Update a work unit."""
    return self._request(
        'PUT', f'/v4/workunits/{work_unit_id}', body=self._wrap_body(body)
    )

  # --- TestResult Service ---

  def get_test_result(self, test_result_id):
    """Get a test result."""
    return self._request('GET', f'/v4/tests/{test_result_id}')

  def insert_test_result(self, body):
    """Insert a single test result."""
    return self._request('POST', '/v4/tests', body=self._wrap_body(body))

  def list_test_results(self, invocation_id, max_results=1000):
    """List test results for an invocation."""
    params = {
        'invocation_id': invocation_id,
        'max_results': max_results,
    }
    return self._request('GET', '/v4/tests', params=params)

  def batch_insert_test_results(self, body):
    """Batch insert test results."""
    return self._request(
        'POST', '/v4/tests/batchInsert', body=self._wrap_body(body)
    )

  def bulk_insert_test_results(self, body):
    """Bulk insert test results."""
    return self._request(
        'POST', '/v4/tests/bulkInsert', body=self._wrap_body(body)
    )

  def update_test_result(self, test_result_id, body):
    """Update an existing test result."""
    return self._request(
        'PUT', f'/v4/tests/{test_result_id}', body=self._wrap_body(body)
    )

  # --- TestArtifact Service ---

  def get_test_artifact(self, resource_id):
    """Get metadata for a test artifact."""
    return self._request('GET', f'/v4/testArtifacts/{resource_id}')

  def get_test_artifact_download_url(self, resource_id, invocation_id):
    """Get direct GCS download URL for a test artifact."""
    params = {'invocation_id': invocation_id}
    return self._request(
        'GET', f'/v4/testArtifacts/{resource_id}/url', params=params
    )

  def get_test_artifact_upload_url(
      self, resource_id, invocation_id, work_unit_id=None, result_id=None
  ):
    """Get GCS upload URL and upload token for a test artifact."""
    params = {'invocation_id': invocation_id}
    if work_unit_id:
      params['work_unit_id'] = work_unit_id
    if result_id:
      params['result_id'] = result_id
    return self._request(
        'GET', f'/v4/testArtifacts/{resource_id}:uploadUrl', params=params
    )

  def clone_test_artifact(
      self,
      resource_id,
      invocation_id,
      upload_token=None,
      google_file_pointer=None,
      body=None,
  ):
    """Clone a staged or existing file to finalize upload."""
    req_body = {'invocation_id': invocation_id}
    if upload_token:
      req_body['upload_token'] = upload_token
    if google_file_pointer:
      req_body['google_file_pointer'] = google_file_pointer
    if body:
      req_body['body'] = body
    return self._request(
        'POST', f'/v4/testArtifacts/{resource_id}:clone', body=req_body
    )

  def list_test_artifacts(self, invocation_id, max_results=1000):
    """List test artifacts."""
    params = {
        'invocation_id': invocation_id,
        'max_results': max_results,
    }
    return self._request('GET', '/v4/testArtifacts', params=params)

  def update_test_artifact(self, resource_id, invocation_id, body):
    """Update test artifact metadata."""
    body['invocation_id'] = invocation_id
    return self._request('PUT', f'/v4/testArtifacts/{resource_id}', body=body)
