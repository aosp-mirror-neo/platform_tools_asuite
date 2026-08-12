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

"""AI debugging utilities for test failures."""

import json
import logging
import os
import re
import subprocess
import sys
import time

from atest import atest_utils as au
from atest import constants
from atest.atest_enum import AiDebuggingStat
from atest.atest_enum import DetectType
from atest.metrics import metrics

# The officially supported corp version of Jetski CLI
JETSKI_BINARY = '/google/bin/releases/jetski-devs/tools/cli'

# The model to use for the analysis (use a flash model for speed)
JETSKI_MODEL = 'Gemini 3.6 Flash'


PROMPT_TEMPLATE = """You are a senior software engineer and an expert in debugging Android test failures. Please analyze the following data/signals to identify the root cause of the failure.

=== CRITICAL INSTRUCTIONS ===
This is an automatic diagnostic query. You must ONLY analyze the existing data provided in this prompt. Do NOT attempt to build any targets, compile any code, or run any tests. Focus entirely on static analysis of the failure details, modified files list, and logs provided.
=== END OF CRITICAL INSTRUCTIONS ===

Please follow the steps below to debug:
1. Start with the Stack Trace:
    a. Identify the Failing Point: Pinpoint the exact line of code and the class/method where the exception occurred.
    b. Trace the Call Stack: Examine the sequence of method calls leading to the failure.

2. Understand Test Intent & Code Logic (Primary Focus):
    a. Understand the Test's Goal: Articulate what the test is designed to achieve.
    b. Analyze Test Logic for Soundness: Evaluate the test's assumptions and steps.
    c. Locate the Failing Code: Find the code corresponding to the line of failure.
    d. Deep Dive into Code Logic: Analyze the code around the failure.

3. Examine the Modified Files:
    You are provided with a list of modified files. You should read and analyze the changes in these files to see if they introduced the failure.

4. Analyze the Logs:
    You are provided with a list of relevant log files. You should read the relevant parts of these logs to understand the failure context. Focus on signal, ignore noise.

5. Root Cause Hypothesis Prioritization:
    Always prioritize an internal code defect (test flaw, app logic defect, API misuse) over environmental issues.

=== ENVIRONMENT ===
Atest command used: {{atest_command}}
Android root directory: {{build_top}}
Current Directory: {{current_dir}}
=== END OF ENVIRONMENT ===

=== TEST FAILURE TO ANALYZE ===
{{test_failure_to_analyze}}
=== END OF TEST FAILURE TO ANALYZE ===

=== OTHER TEST FAILURES ===
{{other_test_failures}}
=== END OF OTHER TEST FAILURES ===

=== MODIFIED FILES ===
{{modified_files}}
=== END OF MODIFIED FILES ===

=== RELEVANT LOG FILES ===
{{log_files}}
=== END OF RELEVANT LOG FILES ===

## Output format

Please provide the analysis in the following plain text format with clear delimiters. Do NOT output JSON.

Use these exact delimiters to separate sections:
---ROOT_CAUSE---
One sentence final verdict with specific identifiers (e.g., class name, method name, file name, line number).

---EXPLANATION---
Step-by-step explanation of how the test failed, including evidence and next steps.

---SUGGESTED_FIX---
Optional, a git diff illustrating the fix.
CRITICAL: The git diff must be a valid unified diff that can be applied. Ensure that:
1. The file paths in `--- a/path` and `+++ b/path` are correct relative to the Android root directory.
2. The line numbers and counts in the `@@ -start,count +start,count @@` header are mathematically correct. The `count` must exactly equal the number of context lines + deleted/added lines in that chunk.
3. Context lines start with a single space.

---END---
Use this delimiter to mark the end of the suggested fix section and separate it from any trailing text.

Example format:
---ROOT_CAUSE---
The test failed because RenderService died due to a missing feature configuration for ID 0x67E in RenderService.java at line 123.

---EXPLANATION---
1. Test started...
2. Assert failed...

---SUGGESTED_FIX---
```diff
--- a/platform_testing/tests/example/instrumentation/src/android/test/example/helloworld/HelloWorldTest.java
+++ b/platform_testing/tests/example/instrumentation/src/android/test/example/helloworld/HelloWorldTest.java
@@ -59,4 +59,4 @@ public class HelloWorldTest {
     public void testHelloWorld() {
         Log.d(TAG, "testHelloWorld()");
-        Assert.assertEquals("Hello", "world");
+        Assert.assertEquals("Hello", "Hello");
     }
```
---END---

At the very end of your response, you MUST always add a "Suggested operations:" section to guide the user on what to do next:
Suggested operations:
1) Fix the issue
2) Re-run the test
3) Analyze the next failure (include this ONLY if there are other failures)
"""


def _get_cog_modified_files(build_top: str) -> list[str]:
  """Get the list of modified files for Cog."""
  files = []
  try:
    status_out = subprocess.check_output(
        ['git', 'citc', 'cli.status'],
        cwd=build_top,
        stderr=subprocess.DEVNULL
    ).decode('utf-8')
    repo_prefix = os.path.basename(build_top) + '/'
    in_changes = False
    for line in status_out.splitlines():
      line = line.strip()
      if line.startswith('Working copy changes:'):
        in_changes = True
        continue
      if in_changes and line:
        if line.startswith('Working copy') and '(@)' in line:
          break
        if line.startswith('Parent commit'):
          break
        parts = line.split(None, 1)
        if len(parts) == 2:
          filepath = parts[1]
          if filepath.startswith(repo_prefix):
            filepath = filepath[len(repo_prefix):]
          files.append(filepath)
  except Exception as e:
    logging.warning('Failed to get Cog modified files: %s', e)
  return files


def _get_repo_modified_files(build_top: str) -> list[str]:
  """Get the list of modified files for Repo."""
  files = []
  try:
    status_out = subprocess.check_output(
        ['repo', 'status'],
        cwd=build_top,
        stderr=subprocess.DEVNULL
    ).decode('utf-8')
    project = ''
    for line in status_out.splitlines():
      if line.startswith('project '):
        project = line[8:].strip()
      elif line.startswith(' ') and project:
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
          files.append(os.path.join(project, parts[1]))
  except Exception as e:
    logging.warning('Failed to get Repo modified files: %s', e)
  return files


def _get_modified_files(build_top: str) -> list[str]:
  """Get the list of modified files (supports Cog and Repo)."""
  is_cog = build_top.startswith('/google/cog')
  if is_cog:
    return _get_cog_modified_files(build_top)
  return _get_repo_modified_files(build_top)


def _get_log_files(failed_results, log_path: str) -> list[str]:
  """Get the list of relevant log files for the failed tests."""
  log_files = []
  if not log_path:
    return []

  # 1. TF Host Log
  find_logs = au.find_files(log_path, file_name=constants.TF_HOST_LOG)
  log_files.extend(find_logs)

  # 2. Module stderr logs
  for r in failed_results:
    if getattr(r, 'group_name', None):
      log_name = r.group_name + '-stderr_*.txt'
      module_logs = au.find_files(log_path, file_name=log_name)
      log_files.extend(module_logs)

  # 3. Device Logcat logs
  logcat_logs = au.find_files(log_path, file_name='*device_logcat_*')
  log_files.extend(logcat_logs)

  return list(dict.fromkeys(log_files))


def _build_prompt(failed_results, log_path: str, build_top: str) -> str:
  """Build the prompt for Jetski."""
  first_failure = failed_results[0]
  failure_details = f'Test: {first_failure.test_name}\n'
  if getattr(first_failure, 'details', None):
    failure_details += f'Stacktrace:\n{first_failure.details}\n'

  # Add up to 100 other failures to provide context for any follow-up.
  other_failures = failed_results[1:101]
  other_failures_str = 'None'
  if other_failures:
    other_failures_str = '\n'.join(f'- {f.test_name}' for f in other_failures)

  modified_files = _get_modified_files(build_top)
  log_files = _get_log_files([first_failure], log_path)
  atest_command = ' '.join(sys.argv)
  current_dir = os.path.abspath('.')

  return (
      PROMPT_TEMPLATE.replace('{{atest_command}}', atest_command)
      .replace('{{build_top}}', build_top)
      .replace('{{current_dir}}', current_dir)
      .replace('{{test_failure_to_analyze}}', failure_details)
      .replace('{{other_test_failures}}', other_failures_str)
      .replace('{{modified_files}}', '\n'.join(modified_files))
      .replace('{{log_files}}', '\n'.join(log_files))
  )


def _run_analysis(prompt: str, build_top: str) -> str:
  """Run Jetski CLI analysis using the constructed prompt."""
  cmd = [
      JETSKI_BINARY,
      '--output-format',
      'json',
      '--model',
      JETSKI_MODEL,
      '-p',
      prompt,
  ]
  env = os.environ.copy()
  # Trust workspace automatically (no prompt).
  env['GEMINI_CLI_TRUST_WORKSPACE'] = 'true'
  # Keep background build output silent.
  env['ANDROID_QUIET_BUILD'] = '1'
  env['SOONG_UI_SUPPRESS_OUTPUT'] = '1'
  env['SOONG_UI_SKIP_ACTION_PROGRESS'] = '1'

  process = subprocess.Popen(
      cmd,
      stdout=subprocess.PIPE,
      stderr=subprocess.STDOUT,
      text=True,
      env=env,
      cwd=build_top,
  )
  stdout, _ = process.communicate()
  return stdout


def _print_analysis(stdout: str, out_stream) -> None:
  """Parse and print Jetski analysis output."""
  conversation_id = None
  success = False
  try:
    outer_data = json.loads(stdout)
    conversation_id = outer_data.get('conversation_id')
    response_str = outer_data.get('response', '')

    def extract_section(text, header):
      pattern = rf'\s*---{header}---\s*(.*?)(?=\s*---[A-Z_]+---|\Z)'
      match = re.search(pattern, text, re.DOTALL)
      return match.group(1).strip().replace('\r\n', '\n') if match else ''

    def strip_markdown_links(s):
      return re.sub(r'\[(.*?)\]\((?:file|https?|http)://.*?\)', r'\1', s)

    def highlight_code_blocks(s):
      return re.sub(r'`(.*?)`', lambda m: au.mark_yellow(m.group(1)), s)

    def colorify_diff(text):
      lines = text.splitlines()
      colored_lines = []
      for line in lines:
        if line.startswith('--- ') or (line.startswith('-') and not line.startswith('---')):
          colored_lines.append(au.mark_red(line))
        elif line.startswith('+++ ') or (line.startswith('+') and not line.startswith('+++')):
          colored_lines.append(au.mark_green(line))
        elif line.startswith('@@'):
          colored_lines.append(au.mark_blue(line))
        else:
          colored_lines.append(line)
      return '\n'.join(colored_lines)

    root_cause = highlight_code_blocks(
        strip_markdown_links(extract_section(response_str, 'ROOT_CAUSE'))
    )
    explanation = highlight_code_blocks(
        strip_markdown_links(extract_section(response_str, 'EXPLANATION'))
    )
    suggested_fix = colorify_diff(extract_section(response_str, 'SUGGESTED_FIX'))

    if root_cause:
      print(f'\n{au.mark_cyan("Root Cause:")} {root_cause}', file=out_stream)
      success = True
    if explanation:
      print(f'\n{au.mark_cyan("Explanation:")} {explanation}', file=out_stream)
      success = True
    if suggested_fix:
      print(f'\n{au.mark_cyan("Suggested Fix:")}\n{suggested_fix}', file=out_stream)
      success = True

  except Exception as e:
    logging.warning('Failed to parse Jetski output: %s', e)

  if not success:
    print('\nJetski could not determine the root cause.', file=out_stream)

  if conversation_id:
    msg = (
        'To resume this conversation in order to apply fixes, re-run the '
        'test, or analyze other failures, run:'
    )
    resume_cmd = f'{JETSKI_BINARY} --conversation {conversation_id}'
    print(f'\n{au.mark_magenta(msg)}\n{resume_cmd}', file=out_stream)

  print('', file=out_stream)
  return success


def auto_debug_failures(failed_results, log_path: str, out_stream):
  """Automatically debug test failures using Jetski CLI."""
  if au.is_agentic_invocation():
    return

  if not failed_results:
    return

  if not os.path.exists(JETSKI_BINARY):
    msg = (
        f"\nJetski CLI ('{JETSKI_BINARY}') not found. "
        'Skipping automatic debugging.'
    )
    print(au.mark_yellow(msg), file=out_stream)
    return

  build_top = os.environ.get('ANDROID_BUILD_TOP')
  if not build_top:
    logging.warning('ANDROID_BUILD_TOP environment variable not set. Skipping Jetski analysis.')
    return

  # Only analyze the first test failure.
  first_failure = failed_results[0]
  prompt = _build_prompt(failed_results, log_path, build_top)
  print(
      au.mark_cyan(
          f'\nAnalyzing test failure ({first_failure.test_name}) with Jetski...'
      ),
      file=out_stream,
  )

  start_time = time.time()
  success = False
  try:
    stdout = _run_analysis(prompt, build_top)
    duration_ms = int((time.time() - start_time) * 1000)
    metrics.LocalDetectEvent(
        detect_type=DetectType.AI_DEBUGGING_DURATION_MS, result=duration_ms
    )
    success = _print_analysis(stdout, out_stream)
  except Exception as e:
    print(
        au.mark_red(f'\nFailed to run Jetski analysis: {e}'),
        file=out_stream,
    )
  finally:
    status = (
        AiDebuggingStat.ANALYSIS_SUCCESS if success
        else AiDebuggingStat.ANALYSIS_FAILURE
    )
    metrics.LocalDetectEvent(
        detect_type=DetectType.AI_DEBUGGING_STAT, result=status
    )
