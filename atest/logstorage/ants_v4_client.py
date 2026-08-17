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

from __future__ import annotations

import http.client
import json
import logging
import os
import ssl
import threading
import time
from typing import Any, Callable
import urllib.parse

from atest.logstorage.httplib2 import ca_certs_locater
import httplib2
from oauth2client import client as oauth2_client


class AntsV4Client:
  """Client for interacting with AnTS V4 OnePlatform API."""

  def __init__(
      self,
      creds: Any,
      host: str = 'https://androidteststorage.pa.googleapis.com',
      credential_refresh_fn: Callable[[], Any] | None = None,
  ):
    self._host = host
    self._creds = creds
    self._credential_refresh_fn = credential_refresh_fn
    self._auth_lock = threading.Lock()
    self._local = threading.local()

  def _refresh_credentials(self, old_creds: Any = None) -> bool:
    """Safely refreshes SSO/OAuth access token via callback."""
    if not self._credential_refresh_fn:
      return False
    with self._auth_lock:
      if old_creds is not None and self._creds is not old_creds:
        return True
      logging.info('Refreshing GCP access token for AntsV4Client...')
      try:
        new_creds = self._credential_refresh_fn()
        if new_creds:
          self._creds = new_creds
          self._local = threading.local()
          logging.info('Successfully refreshed access token for AntsV4Client.')
          return True
      except Exception as e:  # pylint: disable=broad-exception-caught
        logging.warning('Failed to refresh access token: %s', e)
    return False

  def _get_http(self):
    local = self._local
    if not hasattr(local, 'http'):
      http_client = httplib2.Http()
      creds = self._creds
      local.http = creds.authorize(http_client) if creds else http_client
    return local.http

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
      used_creds = self._creds
      logging.debug(
          'AntsV4Client (attempt %d/%d): %s %s',
          attempt,
          max_attempts,
          method,
          url,
      )
      try:
        response, content = self._get_http().request(
            url, method=method, body=body_str, headers=headers
        )
      except oauth2_client.Error as auth_e:
        if attempt < max_attempts:
          logging.warning(
              'AntsV4Client request %s %s hit auth exception (%s).'
              ' Attempting token refresh...',
              method,
              url,
              auth_e,
          )
          if self._refresh_credentials(used_creds):
            continue
        raise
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

      if response.status == 401 and attempt < max_attempts:
        logging.warning(
            'AntsV4Client request %s %s returned 401 Unauthorized.'
            ' Attempting token refresh...',
            method,
            url,
        )
        if self._refresh_credentials(used_creds):
          continue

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

  def batch_insert_test_results(self, body, invocation_id=None):
    """Batch insert test results."""
    params = {}
    clean_body = dict(body) if isinstance(body, dict) else body
    if not invocation_id and isinstance(clean_body, dict):
      invocation_id = clean_body.pop('invocation_id', None) or clean_body.pop(
          'invocationId', None
      )
    elif isinstance(clean_body, dict):
      clean_body.pop('invocation_id', None)
      clean_body.pop('invocationId', None)

    if invocation_id:
      params['invocation_id'] = invocation_id
    return self._request(
        'POST',
        '/v4/tests/batchInsert',
        body=self._wrap_body(clean_body),
        params=params or None,
    )

  def bulk_insert_test_results(self, body, invocation_id=None):
    """Bulk insert test results."""
    params = {}
    clean_body = dict(body) if isinstance(body, dict) else body
    if not invocation_id and isinstance(clean_body, dict):
      invocation_id = clean_body.pop('invocation_id', None) or clean_body.pop(
          'invocationId', None
      )
    elif isinstance(clean_body, dict):
      clean_body.pop('invocation_id', None)
      clean_body.pop('invocationId', None)

    if invocation_id:
      params['invocation_id'] = invocation_id
    return self._request(
        'POST',
        '/v4/tests/bulkInsert',
        body=self._wrap_body(clean_body),
        params=params or None,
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
    res_id_quoted = urllib.parse.quote(resource_id)
    return self._request(
        'GET', f'/v4/testArtifacts/{res_id_quoted}:uploadUrl', params=params
    )

  def clone_test_artifact(
      self,
      resource_id,
      invocation_id,
      upload_token=None,
      google_file_pointer=None,
      body=None,
      work_unit_id=None,
      result_id=None,
  ):
    """Clone a staged or existing file to finalize upload."""
    params = {'invocation_id': invocation_id}
    if work_unit_id:
      params['work_unit_id'] = work_unit_id
    if result_id:
      params['result_id'] = result_id
    if upload_token:
      params['upload_token'] = upload_token
    if google_file_pointer:
      params['google_file_pointer'] = google_file_pointer

    clone_body = self._wrap_body(body) if body else {}
    res_id_quoted = urllib.parse.quote(resource_id)
    return self._request(
        'POST',
        f'/v4/testArtifacts/{res_id_quoted}:clone',
        body=clone_body,
        params=params,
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
    req_body = dict(body) if isinstance(body, dict) else {}
    req_body['invocation_id'] = invocation_id
    return self._request(
        'PUT', f'/v4/testArtifacts/{resource_id}', body=req_body
    )

  def upload_artifact(
      self,
      resource_id,
      invocation_id,
      artifact_path,
      work_unit_id=None,
      result_id=None,
      metadata=None,
  ):
    """Uploads a file directly to AnTS V4 GCS via uploadUrl."""
    if not os.path.exists(artifact_path):
      logging.warning('Artifact path does not exist: %s', artifact_path)
      return None

    # 1. Get upload URL
    res = self.get_test_artifact_upload_url(
        resource_id, invocation_id, work_unit_id, result_id
    )
    if not res:
      return None
    upload_url = res.get('signedUrl') or res.get('signed_url')
    upload_token = res.get('uploadToken') or res.get('upload_token')
    if not upload_url or not upload_token:
      return None

    # 2. PUT data
    file_size = os.path.getsize(artifact_path)

    # Large files over 100MB should be logged, maybe chunked later
    if file_size > 100 * 1024 * 1024:
      logging.info(
          'Uploading large artifact: %s (%.1f MB)',
          artifact_path,
          file_size / (1024 * 1024),
      )

    headers = {
        'Content-Length': str(file_size),
    }

    ctx = ssl.create_default_context()
    try:
      ca_file = ca_certs_locater.get()
      if ca_file and os.path.exists(ca_file):
        ctx.load_verify_locations(cafile=ca_file)
    except Exception as e:  # pylint: disable=broad-exception-caught
      logging.warning('Failed to load CA certs: %s', e)

    url_parts = urllib.parse.urlparse(upload_url)

    max_retries = 3
    for attempt in range(1, max_retries + 1):
      try:
        conn = http.client.HTTPSConnection(url_parts.netloc, context=ctx)
        try:
          path_query = url_parts.path
          if url_parts.query:
            path_query += '?' + url_parts.query

          with open(artifact_path, 'rb') as f:
            conn.request('PUT', path_query, body=f, headers=headers)
          response = conn.getresponse()

          if response.status in (200, 201):
            break

          error_body = response.read().decode('utf-8')
        finally:
          conn.close()

        if response.status >= 500 and attempt < max_retries:
          time.sleep(2 * attempt)
          continue
        else:
          raise RuntimeError(
              f'GCS upload failed {response.status}. Response: {error_body}'
          )
      except Exception as e:  # pylint: disable=broad-exception-caught
        if attempt == max_retries:
          logging.error('Failed to upload artifact %s: %s', artifact_path, e)
          return None
        time.sleep(2 * attempt)

    # 3. Finalize with clone
    return self.clone_test_artifact(
        resource_id=resource_id,
        invocation_id=invocation_id,
        upload_token=upload_token,
        body=metadata,
        work_unit_id=work_unit_id,
        result_id=result_id,
    )
