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

# pylint: disable=import-outside-toplevel

"""Result Reporter.

The result reporter formats and prints test results.

----
Example Output for command to run following tests:
CtsAnimationTestCases:EvaluatorTest, HelloWorldTests, and WmTests

Running Tests ...

CtsAnimationTestCases
---------------------

android.animation.cts.EvaluatorTest.UnitTests (7 Tests)
[1/7] android.animation.cts.EvaluatorTest#testRectEvaluator: PASSED (153ms)
[2/7] android.animation.cts.EvaluatorTest#testIntArrayEvaluator: PASSED (0ms)
[3/7] android.animation.cts.EvaluatorTest#testIntEvaluator: PASSED (0ms)
[4/7] android.animation.cts.EvaluatorTest#testFloatArrayEvaluator: PASSED (1ms)
[5/7] android.animation.cts.EvaluatorTest#testPointFEvaluator: PASSED (1ms)
[6/7] android.animation.cts.EvaluatorTest#testArgbEvaluator: PASSED (0ms)
[7/7] android.animation.cts.EvaluatorTest#testFloatEvaluator: PASSED (1ms)

HelloWorldTests
---------------

android.test.example.helloworld.UnitTests(2 Tests)
[1/2] android.test.example.helloworld.HelloWorldTest#testHalloWelt: PASSED (0ms)
[2/2] android.test.example.helloworld.HelloWorldTest#testHelloWorld: PASSED
(1ms)

WmTests
-------

com.android.tradefed.targetprep.UnitTests (1 Test)
RUNNER ERROR: com.android.tradefed.targetprep.TargetSetupError:
Failed to install WmTests.apk on 127.0.0.1:54373. Reason:
    error message ...


Summary
-------
CtsAnimationTestCases: Passed: 7, Failed: 0
HelloWorldTests: Passed: 2, Failed: 0
WmTests: Passed: 0, Failed: 0 (Completed With ERRORS)

1 test failed

If `class_level_report` is specified, the summary is aggregated by test classes.
The above example will be like:

Running Tests ...

CtsAnimationTestCases:android.animation.cts.EvaluatorTest.UnitTests
-------------------------------------------------------------------

android.animation.cts.EvaluatorTest.UnitTests (7 Tests)
[1/7] android.animation.cts.EvaluatorTest#testRectEvaluator: PASSED (153ms)
[2/7] android.animation.cts.EvaluatorTest#testIntArrayEvaluator: PASSED (0ms)
[3/7] android.animation.cts.EvaluatorTest#testIntEvaluator: PASSED (0ms)
[4/7] android.animation.cts.EvaluatorTest#testFloatArrayEvaluator: PASSED (1ms)
[5/7] android.animation.cts.EvaluatorTest#testPointFEvaluator: PASSED (1ms)
[6/7] android.animation.cts.EvaluatorTest#testArgbEvaluator: PASSED (0ms)
[7/7] android.animation.cts.EvaluatorTest#testFloatEvaluator: PASSED (1ms)

HelloWorldTests:android.test.example.helloworld.UnitTests
---------------------------------------------------------

android.test.example.helloworld.UnitTests(2 Tests)
[1/2] android.test.example.helloworld.HelloWorldTest#testHalloWelt: PASSED (0ms)
[2/2] android.test.example.helloworld.HelloWorldTest#testHelloWorld: PASSED
(1ms)

WmTests:com.android.tradefed.targetprep.UnitTests
-------------------------------------------------

com.android.tradefed.targetprep.UnitTests (1 Test)
RUNNER ERROR: com.android.tradefed.targetprep.TargetSetupError:
Failed to install WmTests.apk on 127.0.0.1:54373. Reason:
    error message ...


Summary
-------
CtsAnimationTestCases:android.animation.cts.EvaluatorTest.UnitTests: Passed: 7,
Failed: 0
HelloWorldTests:android.test.example.helloworld.UnitTests: Passed: 2, Failed: 0
WmTests:com.android.tradefed.targetprep.UnitTests: Passed: 0, Failed: 0
(Completed With ERRORS)
"""

from collections import Counter
from collections import defaultdict
from pathlib import Path
import sys
import zipfile

from atest import atest_enum
from atest import atest_utils as au
from atest import constants
from atest.crystalball import metric_printer
from atest.metrics import metrics
from atest.test_runners import atest_tf_test_runner
from atest.test_runners import test_runner_base

UNSUPPORTED_FLAG = 'UNSUPPORTED_RUNNER'
FAILURE_FLAG = 'RUNNER_FAILURE'
ITER_SUMMARY = defaultdict(list)
ITER_COUNTS = defaultdict(Counter)


class RunStat:
  """Class for storing stats of a test run."""

  def __init__(
      self,
      passed: int = 0,
      failed: int = 0,
      ignored: int = 0,
      run_errors: bool = False,
      assumption_failed: int = 0,
  ):
    """Initialize a new instance of RunStat class.

    Args:
        passed: Count of passing tests.
        failed: Count of failed tests.
        ignored: Count of ignored tests.
        run_errors: A boolean if there were run errors
        assumption_failed: Count of assumption failure tests.
    """
    # TODO: b/109822985 - Track group and run estimated totals for updating
    # summary line
    self.passed = passed
    self.failed = failed
    self.ignored = ignored
    self.assumption_failed = assumption_failed
    self.perf_info = metric_printer.PerfInfo()
    # Run errors are not for particular tests, they are runner errors.
    self.run_errors = run_errors

  def update(self, status):
    """Update stats based on the test status.

    Args:
        status: A string of the test status.
    """
    if status == test_runner_base.ERROR_STATUS:
      self.run_errors = True
      return

    status_map = {
        test_runner_base.PASSED_STATUS: 'passed',
        test_runner_base.IGNORED_STATUS: 'ignored',
        test_runner_base.ASSUMPTION_FAILED: 'assumption_failed',
        test_runner_base.FAILED_STATUS: 'failed',
    }
    if status in status_map:
      attr = status_map[status]
      setattr(self, attr, getattr(self, attr) + 1)

  @property
  def total(self):
    """Getter for total tests actually ran. Accessed via self.total."""
    return self.passed + self.failed


class ResultReporter:
  """Result Reporter class.

  As each test is run, the test runner will call self.process_test_result()
  with a TestResult namedtuple that contains the following information:
  - runner_name:   Name of the test runner
  - group_name:    Name of the test group if any.
                   In Tradefed that's the Module name.
  - test_name:     Name of the test.
                   In Tradefed that's qualified.class#Method
  - status:        The strings FAILED or PASSED.
  - stacktrace:    The stacktrace if the test failed.
  - group_total:   The total tests scheduled to be run for a group.
                   In Tradefed this is provided when the Module starts.
  - runner_total:  The total tests scheduled to be run for the runner.
                   In Tradefed this is not available so is None.

  The Result Reporter will print the results of this test and then update
  its stats state.

  Test stats are stored in the following structure:
  - self.run_stats: Is RunStat instance containing stats for the overall run.
                    This include pass/fail counts across ALL test runners.

  - self.runners:  Is of the form: {RunnerName: {GroupName: RunStat Instance}}
                   Where {} is a dict.

                   The stats instance contains stats for each test group.
                   If the runner doesn't support groups, then the group
                   name will be None.

  For example this could be a state of ResultReporter:

  run_stats: RunStat(passed:10, failed:5)
  runners: {'AtestTradefedTestRunner':
                          {'Module1': RunStat(passed:1, failed:1),
                           'Module2': RunStat(passed:0, failed:4)},
            'RobolectricTestRunner': {None: RunStat(passed:5, failed:0)},
            'VtsTradefedTestRunner': {'Module1': RunStat(passed:4, failed:0)}}
  """

  STATUS_COLORS = {
      test_runner_base.PASSED_STATUS: constants.GREEN,
      test_runner_base.IGNORED_STATUS: constants.MAGENTA,
      test_runner_base.ASSUMPTION_FAILED: constants.MAGENTA,
  }

  def __init__(
      self,
      silent=False,
      collect_only=False,
      wait_for_debugger=False,
      args=None,
      test_infos=None,
      class_level_report=False,
      runner_errors_as_warnings=False,
  ):
    """Init ResultReporter.

    Args:
        silent: A boolean of silence or not.
        collect_only: A boolean of collect tests only or not.
        wait_for_debugger: A boolean of wait for debugger or not.
        args: An argparse.Namespace class instance holding parsed args.
        test_infos: A list of TestInfo instances.
        class_level_report: A boolean of class level report or not.
        runner_errors_as_warnings: A boolean of treating runner errors as
          warnings or not.
    """
    self.run_stats = RunStat()
    self.runners = {}
    self.failed_tests = []
    self.all_test_results = []
    self.pre_test = None
    self.log_path = None
    self.silent = silent
    self.rerun_options = ''
    self.collect_only = collect_only
    self.class_level_report = class_level_report
    self.runner_errors_as_warnings = runner_errors_as_warnings
    self.test_result_link = None
    self.device_count = 0
    self.wait_for_debugger = wait_for_debugger
    self._print_all_using_stderr = au.is_agentic_invocation()
    self._args = args
    self._test_infos = test_infos or []

  @property
  def out(self):
    """Returns the output stream based on silent flag."""
    return sys.stderr if self._print_all_using_stderr else sys.stdout

  def get_test_results_by_runner(self, runner_name):
    return [t for t in self.all_test_results if t.runner_name == runner_name]

  def process_test_result(self, test):
    """Given the results of a single test, update stats and print results.

    Args:
        test: A TestResult namedtuple.
    """
    runner_groups = self.runners.setdefault(test.runner_name, {})
    assert runner_groups != FAILURE_FLAG
    self.all_test_results.append(test)
    group_name = self._get_group_name(test)
    if group_name not in runner_groups:
      runner_groups[group_name] = RunStat()
      self._print_group_title(test)
    self._update_stats(test, runner_groups[group_name])
    self._print_result(test)

  def runner_failure(self, runner_name, failure_msg):
    """Report a runner failure.

    Use instead of process_test_result() when runner fails separate from
    any particular test, e.g. during setup of runner.

    Args:
        runner_name: A string of the name of the runner.
        failure_msg: A string of the failure message to pass to user.
    """
    self.runners[runner_name] = FAILURE_FLAG

    self._print_header(runner_name)
    print(
        au.mark_red(
            'Runner encountered a critical failure. Skipping.\nFAILURE:'
            f' {failure_msg}'
        ),
        file=self.out,
    )

  def register_unsupported_runner(self, runner_name):
    """Register an unsupported runner.

    Prints the following to the screen:

    RunnerName
    ----------
    This runner does not support normal results formatting.
    Below is the raw output of the test runner.

    RAW OUTPUT:
    <Raw Runner Output>

    Args:
       runner_name: A String of the test runner's name.
    """
    assert runner_name not in self.runners
    self.runners[runner_name] = UNSUPPORTED_FLAG
    self._print_header(runner_name)
    print(
        'This runner does not support normal results formatting. Below '
        'is the raw output of the test runner.\n\nRAW OUTPUT:',
        file=self.out,
    )

  def print_starting_text(self):
    """Print starting text for running tests."""
    if self.wait_for_debugger:
      print(
          au.mark_red(
              '\nDebugging Tests [you may need to attach a debugger for the'
              ' process to continue...]'
          ),
          file=self.out,
      )
    else:
      print(au.mark_cyan('\nRunning Tests...'), file=self.out)

  def set_current_iteration_summary(self, iteration_num: int) -> None:
    """Add the given iteration's current summary to the list of its existing summaries."""
    run_summary = []
    for runner_name, groups in self.runners.items():
      if groups == UNSUPPORTED_FLAG or groups == FAILURE_FLAG:
        continue
      for group_name, stats in groups.items():
        name = group_name or runner_name
        # If `name` contains all information in `test_run_name`, do not
        # attach the test run name.
        if self.all_test_results[-1].test_run_name not in name:
          test_run_name = self.all_test_results[-1].test_run_name
        else:
          test_run_name = None
        summary = self.process_summary(name, stats, test_run_name=test_run_name)
        run_summary.append(summary)
    ITER_SUMMARY[iteration_num].extend(run_summary)

  def get_iterations_summary(self) -> str:
    """Print the combined summary of all the iterations."""
    total_summary = '\n'.join(
        f'{key}: Passed: {value["passed"]}, Failed:'
        f' {value["failed"]}, Ignored: {value["ignored"]},'
        f' Assumption_failed: {value["assumption_failed"]}'
        for key, value in ITER_COUNTS.items()
    )
    return f"{au.delimiter('-', 7)}\nITERATIONS RESULT\n{total_summary}\n"

  def _print_iteration_summaries(self):
    """Print summaries for iterations if any."""
    multi_iterations = len(ITER_SUMMARY) > 1
    for iter_num, summary_list in ITER_SUMMARY.items():
      if multi_iterations:
        print(au.mark_blue(f'ITERATION {int(iter_num) + 1}'), file=self.out)
      for summary in summary_list:
        print(summary, file=self.out)
    if multi_iterations:
      print(self.get_iterations_summary(), file=self.out)

  def _process_runner_stats(self, runner_name, groups):
    """Process the stats for a single runner.

    Args:
        runner_name: A string of the runner name.
        groups: A dictionary of groups or a flag string.

    Returns:
        A tuple of (tests_ret, failed_sum_inc, run_error_count_inc).
    """
    if groups == UNSUPPORTED_FLAG:
      print(
          f'Pretty output does not support {runner_name}. '
          'See raw output above.',
          file=self.out,
      )
      return atest_enum.ExitCode.SUCCESS, 0, 0

    if groups == FAILURE_FLAG:
      print(f'{runner_name} Crashed. No results to report.', file=self.out)
      return atest_enum.ExitCode.TEST_FAILURE, 1, 0

    tests_ret = atest_enum.ExitCode.SUCCESS
    failed_sum_inc = 0
    run_error_count_inc = 0

    for group_name, stats in groups.items():
      name = group_name or runner_name
      summary = self.process_summary(name, stats)
      if stats.failed > 0:
        tests_ret = atest_enum.ExitCode.TEST_FAILURE
      if stats.run_errors:
        run_error_count_inc += 1
        if not self.runner_errors_as_warnings:
          tests_ret = atest_enum.ExitCode.TEST_FAILURE
          if not stats.failed:
            failed_sum_inc += 1
      if not ITER_SUMMARY:
        print(summary, file=self.out)

    return tests_ret, failed_sum_inc, run_error_count_inc

  # pylint: disable=too-many-branches
  def print_summary(self):
    """Print summary of all test runs.

    Returns:
        0 if all tests pass, non-zero otherwise.
    """
    if self.collect_only:
      return self.print_collect_tests()
    tests_ret = atest_enum.ExitCode.SUCCESS
    if not self.runners:
      return tests_ret
    if not self.device_count:
      device_detail = ''
    else:
      device_detail = (
          f'(Test executed with {self.device_count} '
          f'device{"s" if self.device_count > 1 else ""}.)'
      )
    print(f'{au.mark_cyan(f"Summary {device_detail}")}\n', file=self.out)
    print(au.delimiter('-', 7), file=self.out)

    self._print_iteration_summaries()

    failed_sum = len(self.failed_tests)
    run_error_count = 0
    for runner_name, groups in self.runners.items():
      ret, failed_inc, error_inc = self._process_runner_stats(
          runner_name, groups
      )
      if ret != atest_enum.ExitCode.SUCCESS:
        tests_ret = ret
      failed_sum += failed_inc
      run_error_count += error_inc

    if run_error_count > 0:
      metrics.LocalDetectEvent(
          detect_type=atest_enum.DetectType.RUN_ERROR_COUNT,
          result=run_error_count,
      )

    self.run_stats.perf_info.print_perf_info()
    print(file=self.out)
    if UNSUPPORTED_FLAG not in self.runners.values():
      if tests_ret == atest_enum.ExitCode.SUCCESS:
        if run_error_count > 0:
          print(
              au.mark_yellow(
                  'All tests passed (With some incomplete tests ignored).'
              ),
              file=self.out,
          )
        else:
          print(au.mark_green('All tests passed!'), file=self.out)
      else:
        message = f'{failed_sum} {"tests" if failed_sum > 1 else "test"} failed'
        print(au.mark_red(message), file=self.out)
        print('-' * len(message), file=self.out)
        self.print_failed_tests()

    metric_printer.PerfInfo.print_perf_test_metrics(
        self._test_infos, self.log_path, self._args
    )
    # TODO: b/174535786 - Error handling while uploading test results has
    # unexpected exceptions.
    if self.test_result_link:
      print(
          f'Test Result uploaded to {au.mark_green(self.test_result_link)}',
          file=self.out,
      )
    return tests_ret

  def print_collect_tests(self):
    """Print summary of collect tests only.

    Returns:
        0 if all tests collection done.
    """
    if not self.runners:
      return atest_enum.ExitCode.SUCCESS
    print(
        f'\n{au.mark_cyan("Summary: "+ constants.COLLECT_TESTS_ONLY)}',
        file=self.out,
    )
    print(au.delimiter('-', 26), file=self.out)
    for runner_name, groups in self.runners.items():
      if groups == UNSUPPORTED_FLAG or groups == FAILURE_FLAG:
        continue
      for group_name, _ in groups.items():
        name = group_name or runner_name
        print(name, file=self.out)
    return atest_enum.ExitCode.SUCCESS

  def print_failed_tests(self):
    """Print the failed tests if any."""
    if self.failed_tests:
      print('\n'.join(map(str, self.failed_tests)))

  def _get_tf_host_log_content(self, name):
    """Get the content of the Tradefed host log if applicable.

    Args:
        name: A string of test name.

    Returns:
        A string of the host log content.
    """
    if name != atest_tf_test_runner.AtestTradefedTestRunner.NAME:
      return ''

    if not self.log_path:
      return ''

    find_logs = au.find_files(self.log_path, file_name=constants.TF_HOST_LOG)
    if not find_logs:
      return ''

    host_log_content = [au.mark_red('\n\nTradefederation host log:\n')]
    for tf_log in find_logs:
      if zipfile.is_zipfile(tf_log):
        host_log_content.append(au.extract_zip_text(tf_log))
      else:
        host_log_content.append(Path(tf_log).read_text(encoding='utf-8'))
    return ''.join(host_log_content)

  def _update_iter_counts(self, name, stats):
    """Update the iteration counts with the stats of the current test run.

    Args:
        name: A string of the test name.
        stats: A RunStat instance.
    """
    for key in ['passed', 'failed', 'ignored', 'assumption_failed']:
      ITER_COUNTS[name][key] += getattr(stats, key)

  def _print_module_logs(self, name):
    """Print the content for the standard error file for a single module.

    Args:
        name: A string of test name.
    """
    if not name or not self.log_path:
      return

    parts = str(name).split()
    if len(parts) > 1:
      log_name = parts[1] + '-stderr_*.txt'
      module_logs = au.find_files(self.log_path, file_name=log_name)
      for log_file in module_logs:
        log_path = Path(log_file)
        print(
            f'  {au.mark_magenta(f"Logs in {log_path.name}:")}',
            file=self.out,
        )
        with log_path.open('r', encoding='utf-8') as f:
          for line in f:
            print(f'  {line}', end='', file=self.out)

  def process_summary(self, name, stats, test_run_name=None):
    """Process the summary line.

    Strategy:
        Error status happens ->
            SomeTests: Passed: 2, Failed: 0 <red>(Completed With ERRORS)</red>
            SomeTests: Passed: 2, <red>Failed</red>: 2 <red>(Completed With
            ERRORS)</red>
        More than 1 test fails ->
            SomeTests: Passed: 2, <red>Failed</red>: 5
        No test fails ->
            SomeTests: <green>Passed</green>: 2, Failed: 0

    Args:
        name: A string of test name.
        stats: A RunStat instance for a test group.
        test_run_name: A string of test run name (optional)

    Returns:
        A summary of the test result.
    """
    passed_label = 'Passed'
    failed_label = 'Failed'
    ignored_label = 'Ignored'
    assumption_failed_label = 'Assumption Failed'
    error_label = ''
    host_log_content = ''
    if stats.failed > 0:
      failed_label = au.mark_red(failed_label)
    if stats.run_errors:
      if self.runner_errors_as_warnings:
        error_label = au.mark_yellow(
            '(Incomplete probably due to infra issues)'
        )
      else:
        error_label = au.mark_red('(Completed With ERRORS)')
      host_log_content = self._get_tf_host_log_content(name)

      self._print_module_logs(name)
    elif stats.failed == 0:
      passed_label = au.mark_green(passed_label)
    self._update_iter_counts(name, stats)

    summary_name = f'{name}:{test_run_name}' if test_run_name else name
    summary = (
        f'{summary_name}: {passed_label}: {stats.passed}, '
        f'{failed_label}: {stats.failed}, '
        f'{ignored_label}: {stats.ignored}, '
        f'{assumption_failed_label}: {stats.assumption_failed} '
        f'{error_label} {host_log_content}'
    )
    return summary

  def _update_stats(self, test, group):
    """Given the results of a single test, update test run stats.

    Args:
        test: a TestResult namedtuple.
        group: a RunStat instance for a test group.
    """
    # TODO: b/109822985 - Track group and run estimated totals for updating
    # summary line
    self.run_stats.update(test.status)
    group.update(test.status)

    if test.status == test_runner_base.FAILED_STATUS:
      self.failed_tests.append(test.test_name)

    self.run_stats.perf_info.update_perf_info(test)

  def _print_header(self, heading):
    """Print a header with a delimiter line.

    Args:
        heading: A string to print as the header.
    """
    print(f'\n{heading}', file=self.out)
    print(au.delimiter('-', len(heading)), file=self.out)

  def _print_group_title(self, test):
    """Print the title line for a test group.

    Test Group/Runner Name
    ----------------------

    Args:
        test: A TestResult namedtuple.
    """
    if self.silent:
      return
    title = self._get_group_name(test) or test.runner_name
    self._print_header(title)

  def _print_run_header_if_needed(self, test):
    """Print the test run header if the test run has changed.

    Args:
        test: A TestResult namedtuple.
    """
    if not self.pre_test or (test.test_run_name != self.pre_test.test_run_name):
      print(
          f'{au.mark_blue(test.test_run_name)} ({test.group_total} '
          f'{"Test" if test.group_total == 1 else "Tests"})',
          file=self.out,
      )

  # pylint: disable=too-many-branches
  def _print_result(self, test):
    """Print the results of a single test.

       Looks like:
       fully.qualified.class#TestMethod: PASSED/FAILED

    Args:
        test: a TestResult namedtuple.
    """
    if self.silent:
      return
    self._print_run_header_if_needed(test)
    if test.status == test_runner_base.ERROR_STATUS:
      print(f'RUNNER ERROR: {test.details}\n', file=self.out)
      self.pre_test = test
      return
    if test.test_name:
      color = self.STATUS_COLORS.get(test.status, constants.RED)
      test_name_part = (
          f'[{test.test_count}/{test.group_total}] {test.test_name}'
      )
      if self.collect_only:
        print(test_name_part, file=self.out)
      else:
        print(
            f'{test_name_part}:'
            f' {au.colorize(test.status, color)} {test.test_time}',
            file=self.out,
        )
      if test.status == test_runner_base.PASSED_STATUS:
        metric_printer.PerfInfo.print_banchmark_result(test)
      if test.status == test_runner_base.FAILED_STATUS:
        print(f'\nSTACKTRACE:\n{test.details}', file=self.out)
    self.pre_test = test

  def _get_group_name(self, test):
    """Given a single test result, get its group name to use in the reporter."""
    if not self.class_level_report:
      return test.group_name
    module_name = test.group_name or ''
    test_class = (test.test_name or '').split('#')[0]
    if not test_class:
      return module_name
    return f'{module_name}:{test_class}'
