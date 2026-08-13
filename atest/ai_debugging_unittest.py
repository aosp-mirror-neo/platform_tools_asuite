#!/usr/bin/env python3
#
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

"""Unittests for ai_debugging."""

import io
import json
import unittest
from unittest import mock

from atest import ai_debugging


class AIDebuggingUnittest(unittest.TestCase):
  """Unit test for ai_debugging.py"""

  @mock.patch('os.environ.get')
  @mock.patch('atest.ai_debugging._get_cog_modified_files')
  @mock.patch('atest.ai_debugging._get_repo_modified_files')
  def test_get_modified_files_cog(self, mock_repo, mock_cog, _):
    """Test _get_modified_files for Cog workspace."""
    build_top = '/google/cog/cloud/user/ws/android'
    ai_debugging._get_modified_files(build_top)
    mock_cog.assert_called_once_with(build_top)
    mock_repo.assert_not_called()

  @mock.patch('os.environ.get')
  @mock.patch('atest.ai_debugging._get_cog_modified_files')
  @mock.patch('atest.ai_debugging._get_repo_modified_files')
  def test_get_modified_files_repo(self, mock_repo, mock_cog, _):
    """Test _get_modified_files for Repo workspace."""
    build_top = '/home/user/android'
    ai_debugging._get_modified_files(build_top)
    mock_repo.assert_called_once_with(build_top)
    mock_cog.assert_not_called()

  @mock.patch('subprocess.check_output')
  def test_get_cog_modified_files(self, mock_check_output):
    """Test _get_cog_modified_files parsing."""
    mock_check_output.return_value = (
        b'Working copy changes:\n'
        b'A my_repo/my_project/src/file_a.py\n'
        b'M my_repo/my_project/src/file_b.py\n'
        b'Working copy  (@) : @  (no description set)\n'
    )
    files = ai_debugging._get_cog_modified_files('/google/cog/cloud/user/ws/my_repo')
    self.assertEqual(
        files,
        [
            'my_project/src/file_a.py',
            'my_project/src/file_b.py',
        ],
    )

  @mock.patch('subprocess.check_output')
  def test_get_repo_modified_files(self, mock_check_output):
    """Test _get_repo_modified_files parsing."""
    mock_check_output.return_value = (
        b'project my_project/\n'
        b'  M src/file_a.py\n'
        b'  A src/file_b.py\n'
        b'project other_project/\n'
        b' ?? docs/readme.md\n'
    )
    files = ai_debugging._get_repo_modified_files('/home/user/android')
    self.assertEqual(
        files,
        [
            'my_project/src/file_a.py',
            'my_project/src/file_b.py',
            'other_project/docs/readme.md',
        ],
    )

  @mock.patch('atest.atest_utils.find_files')
  def test_get_log_files(self, mock_find_files):
    """Test _get_log_files with deduplication."""
    mock_find_files.side_effect = [
        ['/path/host_log_1.txt', '/path/host_log_2.txt'],  # Host logs
        ['/path/stderr_1.txt', '/path/host_log_1.txt'],    # Module logs (has duplicate)
        ['/path/device_logcat_1.txt'],                     # Logcat logs
    ]
    mock_failure = mock.MagicMock()
    mock_failure.group_name = 'my_module'

    logs = ai_debugging._get_log_files([mock_failure], '/log_path')
    self.assertEqual(
        logs,
        [
            '/path/host_log_1.txt',
            '/path/host_log_2.txt',
            '/path/stderr_1.txt',
            '/path/device_logcat_1.txt',
        ],
    )

  @mock.patch('atest.ai_debugging._get_modified_files')
  @mock.patch('atest.ai_debugging._get_log_files')
  @mock.patch('os.path.abspath')
  @mock.patch('sys.argv', ['atest', 'my_test'])
  def test_build_prompt(self, mock_abspath, mock_get_logs, mock_get_modified):
    """Test _build_prompt replacements and truncation."""
    mock_abspath.return_value = '/current/dir'
    mock_get_modified.return_value = ['file1.py', 'file2.py']
    mock_get_logs.return_value = ['log1.txt', 'log2.txt']

    # Mock 105 failures to test truncation
    failures = []
    for i in range(105):
      f = mock.MagicMock()
      f.test_name = f'test_{i}'
      if i == 0:
        f.details = 'stack_0'
      failures.append(f)

    prompt = ai_debugging._build_prompt(failures, '/log_path', '/build_top')

    self.assertIn('Atest command used: atest my_test', prompt)
    self.assertIn('Android root directory: /build_top', prompt)
    self.assertIn('Current Directory: /current/dir', prompt)
    self.assertIn('Test: test_0\nStacktrace:\nstack_0\n', prompt)
    self.assertIn('file1.py\nfile2.py', prompt)
    self.assertIn('log1.txt\nlog2.txt', prompt)

    # Check other failures (truncated to 100)
    self.assertIn('- test_1', prompt)
    self.assertIn('- test_100', prompt)
    self.assertNotIn('- test_101', prompt) # Truncated

  @mock.patch('subprocess.Popen')
  def test_run_analysis(self, mock_popen):
    """Test _run_analysis sets up Popen command and env correctly."""
    mock_process = mock.MagicMock()
    mock_process.communicate.return_value = ('{"conversation_id": "123"}', None)
    mock_popen.return_value = mock_process

    stdout = ai_debugging._run_analysis('my_prompt', '/build_top')

    self.assertEqual(stdout, '{"conversation_id": "123"}')
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    cmd = args[0]
    self.assertEqual(cmd[0], ai_debugging.JETSKI_BINARY)
    self.assertEqual(cmd[cmd.index('--model') + 1], ai_debugging.JETSKI_MODEL)
    self.assertEqual(cmd[cmd.index('-p') + 1], 'my_prompt')
    self.assertEqual(kwargs['cwd'], '/build_top')
    self.assertEqual(kwargs['env']['GEMINI_CLI_TRUST_WORKSPACE'], 'true')
    self.assertEqual(kwargs['env']['ANDROID_QUIET_BUILD'], '1')

  @mock.patch('atest.atest_utils.mark_cyan', lambda x: f'c({x})')
  @mock.patch('atest.atest_utils.mark_magenta', lambda x: f'm({x})')
  @mock.patch('atest.atest_utils.mark_yellow', lambda x: f'y({x})')
  @mock.patch('atest.atest_utils.mark_red', lambda x: f'r({x})')
  @mock.patch('atest.atest_utils.mark_green', lambda x: f'g({x})')
  @mock.patch('atest.atest_utils.mark_blue', lambda x: f'b({x})')
  def test_print_analysis_success(self):
    """Test _print_analysis outputs correct format on success."""
    stdout_json = json.dumps({
        'conversation_id': '123-abc',
        'response': (
            '---ROOT_CAUSE---\n'
            'Diagnosed root cause\n'
            '---EXPLANATION---\n'
            'Evidence details\n'
            '---SUGGESTED_FIX---\n'
            '```diff\n- old\n+ new\n```'
        ),
    })

    out = io.StringIO()
    ai_debugging._print_analysis(stdout_json, out)
    output = out.getvalue()

    self.assertIn('c(Root Cause:) Diagnosed root cause', output)
    self.assertIn('c(Explanation:) Evidence details', output)
    self.assertIn('c(Suggested Fix:)\n```diff\nr(- old)\ng(+ new)\n```', output)
    self.assertIn(
        'm(To resume this conversation in order to apply fixes, re-run the '
        'test, or analyze other failures, run:)',
        output,
    )
    self.assertIn(f'{ai_debugging.JETSKI_BINARY} --conversation 123-abc', output)
    self.assertTrue(output.endswith('\n\n'))

  @mock.patch('atest.atest_utils.mark_cyan', lambda x: f'c({x})')
  @mock.patch('atest.atest_utils.mark_magenta', lambda x: f'm({x})')
  @mock.patch('atest.atest_utils.mark_yellow', lambda x: f'y({x})')
  @mock.patch('atest.atest_utils.mark_red', lambda x: f'r({x})')
  @mock.patch('atest.atest_utils.mark_green', lambda x: f'g({x})')
  @mock.patch('atest.atest_utils.mark_blue', lambda x: f'b({x})')
  def test_print_analysis_complex(self):
    """Test _print_analysis handles complex responses with whitespace and CRLF."""
    stdout_json = json.dumps({
        'conversation_id': '123-abc',
        'response': (
            'Some raw text here...\r\n'
            '\t---ROOT_CAUSE---   \r\n'
            'Diagnosed root cause with "quotes" and \\backslashes\\ and don\'t in [`File.java`](file:///path/to/File.java#L12).\r\n'
            '---EXPLANATION--- \r\n'
            'Evidence [details](http://example.com/details).\r\n'
            'More explanation text.\r\n'
            '  ---SUGGESTED_FIX---  \r\n'
            '```diff\r\n'
            '--- a/file.py\r\n'
            '+++ b/file.py\r\n'
            '@@ -1,2 +1,2 @@\r\n'
            '- old\r\n'
            '+ new\r\n'
            '```\r\n'
            '  ---END---  \r\n'
            'Suggested operations:\r\n1) Fix'
        ),
    })

    out = io.StringIO()
    ai_debugging._print_analysis(stdout_json, out)
    output = out.getvalue()

    self.assertIn('c(Root Cause:) Diagnosed root cause with "quotes" and \\backslashes\\ and don\'t in y(File.java).', output)
    self.assertIn('c(Explanation:) Evidence details.\nMore explanation text.', output)
    self.assertIn(
        'c(Suggested Fix:)\n'
        '```diff\n'
        'r(--- a/file.py)\n'
        'g(+++ b/file.py)\n'
        'b(@@ -1,2 +1,2 @@)\n'
        'r(- old)\n'
        'g(+ new)\n'
        '```',
        output,
    )
    self.assertNotIn('Suggested operations', output)

  def test_print_analysis_fail(self):
    """Test _print_analysis outputs could not determine on bad JSON."""
    out = io.StringIO()
    ai_debugging._print_analysis('bad json', out)
    output = out.getvalue()
    self.assertIn('Jetski could not determine the root cause.', output)
    self.assertTrue(output.endswith('\n\n'))

  @mock.patch('atest.atest_utils.is_agentic_invocation', return_value=False)
  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('os.environ.get', return_value='/build_top')
  @mock.patch('atest.ai_debugging.metrics.LocalDetectEvent')
  @mock.patch('atest.ai_debugging._build_prompt')
  @mock.patch('atest.ai_debugging._run_analysis')
  @mock.patch('atest.ai_debugging._print_analysis')
  def test_auto_debug_failures_run(
      self, mock_print, mock_run, mock_build, mock_local_detect, *args
  ):
    """Test auto_debug_failures executes full flow and logs metrics."""
    mock_build.return_value = 'prompt'
    mock_run.return_value = 'stdout'
    mock_print.return_value = True

    failures = [mock.MagicMock()]
    ai_debugging.auto_debug_failures(failures, '/log_path', mock.MagicMock())

    mock_build.assert_called_once_with(failures, '/log_path', '/build_top')
    mock_run.assert_called_once_with('prompt', '/build_top')
    mock_print.assert_called_once_with('stdout', mock.ANY)

    # Expect 2 calls to LocalDetectEvent (ANALYSIS_SUCCESS and duration)
    self.assertEqual(mock_local_detect.call_count, 2)
    mock_local_detect.assert_any_call(
        detect_type=ai_debugging.DetectType.AI_DEBUGGING_STAT,
        result=ai_debugging.AiDebuggingStat.ANALYSIS_SUCCESS,
    )
    duration_calls = [
        c for c in mock_local_detect.call_args_list
        if c.kwargs.get('detect_type') == ai_debugging.DetectType.AI_DEBUGGING_DURATION_MS
    ]
    self.assertEqual(len(duration_calls), 1)
    self.assertGreaterEqual(duration_calls[0].kwargs.get('result'), 0)

  @mock.patch('atest.atest_utils.is_agentic_invocation', return_value=False)
  @mock.patch('os.path.exists', return_value=True)
  @mock.patch('os.environ.get', return_value='/build_top')
  @mock.patch('atest.ai_debugging.metrics.LocalDetectEvent')
  @mock.patch('atest.ai_debugging._build_prompt')
  @mock.patch('atest.ai_debugging._run_analysis')
  @mock.patch('atest.ai_debugging._print_analysis')
  def test_auto_debug_failures_metrics_on_failure(
      self, mock_print, mock_run, mock_build, mock_local_detect, *args
  ):
    """Test metrics are logged correctly on analysis failure."""
    mock_build.return_value = 'prompt'
    mock_run.side_effect = Exception('run failed')

    failures = [mock.MagicMock()]
    ai_debugging.auto_debug_failures(failures, '/log_path', mock.MagicMock())

    # Expect 1 call to LocalDetectEvent (ANALYSIS_FAILURE)
    self.assertEqual(mock_local_detect.call_count, 1)
    mock_local_detect.assert_any_call(
        detect_type=ai_debugging.DetectType.AI_DEBUGGING_STAT,
        result=ai_debugging.AiDebuggingStat.ANALYSIS_FAILURE,
    )


if __name__ == '__main__':
  unittest.main()
