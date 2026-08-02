# Copyright 2023, The Android Open Source Project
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

"""Mobly test runner."""

import argparse
import dataclasses
import datetime
import logging
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Set
import uuid

from atest import atest_configs
from atest import atest_enum
from atest import atest_utils
from atest import constants
from atest import result_reporter
from atest.logstorage import logstorage_utils
from atest.mobly.rerun_options import RerunOptions
from atest.mobly.sponge import atest_sponge_client
from atest.mobly.test_result_uploaders import ants_test_result_uploader
from atest.mobly.test_result_uploaders import resultdb_test_result_uploader
from atest.test_finders import test_info
from atest.test_runners import test_runner_base
import yaml


_ERROR_TEST_FILE_NOT_FOUND = (
    'Required test file %s not found. If this is your first run, please ensure '
    'that the build step is performed.'
)
_ERROR_NO_MOBLY_TEST_PKG = (
    'No Mobly test package found. Ensure that the Mobly test module is '
    'correctly configured.'
)
_ERROR_NO_TEST_SUMMARY = 'No Mobly test summary found.'
_ERROR_INVALID_TEST_SUMMARY = (
    'Invalid Mobly test summary. Make sure that it contains a final "Summary" '
    'section.'
)
_ERROR_INVALID_TESTPARAMS = (
    'Invalid testparam values. Make sure that they follow the PARAM=VALUE '
    'format.'
)

# TODO(b/287136126): Use host python once compatibility issue is resolved.
PYTHON_3_11 = 'python3.11'

FILE_REQUIREMENTS_TXT = 'requirements.txt'
FILE_SUFFIX_APK = '.apk'

CONFIG_KEY_TESTBEDS = 'TestBeds'
CONFIG_KEY_NAME = 'Name'
CONFIG_KEY_CONTROLLERS = 'Controllers'
CONFIG_KEY_TEST_PARAMS = 'TestParams'
CONFIG_KEY_FILES = 'files'
CONFIG_KEY_ANDROID_DEVICE = 'AndroidDevice'
CONFIG_KEY_MOBLY_PARAMS = 'MoblyParams'
CONFIG_KEY_LOG_PATH = 'LogPath'
LOCAL_TESTBED = 'LocalTestBed'
MOBLY_LOGS_DIR = 'mobly_logs'
CONFIG_FILE = 'mobly_config.yaml'
LATEST_DIR = 'latest'
TEST_SUMMARY_YAML = 'test_summary.yaml'

CVD_SERIAL_PATTERN = r'.+:([0-9]+)$'

SUMMARY_KEY_TYPE = 'Type'
SUMMARY_TYPE_RECORD = 'Record'
SUMMARY_KEY_TEST_CLASS = 'Test Class'
SUMMARY_KEY_TEST_NAME = 'Test Name'
SUMMARY_KEY_BEGIN_TIME = 'Begin Time'
SUMMARY_KEY_END_TIME = 'End Time'
SUMMARY_KEY_RESULT = 'Result'
SUMMARY_RESULT_PASS = 'PASS'
SUMMARY_RESULT_FAIL = 'FAIL'
SUMMARY_RESULT_SKIP = 'SKIP'
SUMMARY_RESULT_ERROR = 'ERROR'
SUMMARY_KEY_DETAILS = 'Details'
SUMMARY_KEY_STACKTRACE = 'Stacktrace'

TEST_STORAGE_PASS = 'pass'
TEST_STORAGE_FAIL = 'fail'
TEST_STORAGE_IGNORED = 'ignored'
TEST_STORAGE_ERROR = 'testError'
TEST_STORAGE_STATUS_UNSPECIFIED = 'testStatusUnspecified'

WORKUNIT_ATEST_MOBLY_RUNNER = 'ATEST_MOBLY_RUNNER'
WORKUNIT_ATEST_MOBLY_TEST_RUN = 'ATEST_MOBLY_TEST_RUN'

FILE_UPLOAD_RETRIES = 3
MILLI_TO_NANO_MULTIPLIER = 1_000_000

_MOBLY_RESULT_TO_RESULT_REPORTER_STATUS = {
    SUMMARY_RESULT_PASS: test_runner_base.PASSED_STATUS,
    SUMMARY_RESULT_FAIL: test_runner_base.FAILED_STATUS,
    SUMMARY_RESULT_SKIP: test_runner_base.IGNORED_STATUS,
    SUMMARY_RESULT_ERROR: test_runner_base.FAILED_STATUS,
}

_MOBLY_RESULT_TO_TEST_STORAGE_STATUS = {
    SUMMARY_RESULT_PASS: TEST_STORAGE_PASS,
    SUMMARY_RESULT_FAIL: TEST_STORAGE_FAIL,
    SUMMARY_RESULT_SKIP: TEST_STORAGE_IGNORED,
    SUMMARY_RESULT_ERROR: TEST_STORAGE_ERROR,
}


@dataclasses.dataclass
class MoblyTestFiles:
  """Data class representing required files for a Mobly test.

  Attributes:
      mobly_pkg: The executable Mobly test package. Main build output of
        python_test_host.
      requirements_txt: Optional file with name `requirements.txt` used to
        declare pip dependencies.
      test_apks: Files ending with `.apk`. APKs used by the test.
      misc_data: All other files contained in the test target's `data`.
  """

  mobly_pkg: str
  requirements_txt: Optional[str]
  test_apks: List[str]
  misc_data: List[str]


class MoblyTestRunnerError(Exception):
  """Errors encountered by the MoblyTestRunner."""


class MoblyTestRunner(test_runner_base.TestRunnerBase):
  """Mobly test runner class."""

  NAME: str = 'MoblyTestRunner'
  # Unused placeholder value. Mobly tests will be run from Python virtualenv
  EXECUTABLE: str = '.'

  # Temporary files and directories used by the runner.
  _temppaths: List[str] = []

  def __init__(
      self,
      results_dir: str,
      extra_args: Dict[str, Any],
      **kwargs,
  ):
    super().__init__(results_dir, **kwargs)
    self._skip_test_build = extra_args.get(constants.SKIP_BUILDING_TEST, False)
    self._sponge_client = None

  def run_tests(
      self,
      test_infos: List[test_info.TestInfo],
      extra_args: Dict[str, Any],
      reporter: result_reporter.ResultReporter,
  ) -> int:
    """Runs the list of test_infos.

    Should contain code for kicking off the test runs using
    test_runner_base.run(). Results should be processed and printed
    via the reporter passed in.

    Args:
        test_infos: List of TestInfo.
        extra_args: Dict of extra args to add to test run.
        reporter: An instance of result_report.ResultReporter.

    Returns:
        0 if tests succeed, non-zero otherwise.
    """
    mobly_args = self._parse_custom_args(
        extra_args.get(constants.CUSTOM_ARGS, [])
    )

    ret_code = atest_enum.ExitCode.SUCCESS
    rerun_options = self._get_rerun_options(extra_args)

    reporter.silent = False
    user_enabled_upload = logstorage_utils.update_upload_preference(
        extra_args
    )
    ants_uploader = ants_test_result_uploader.AntsTestResultUploader(
        extra_args, user_enabled_upload
    )
    resultdb_uploader = resultdb_test_result_uploader.ResultDBUploader(
        user_enabled_upload,
        base_log_path=self.results_dir,
        is_prod=True,
    )
    if user_enabled_upload:
      if ants_uploader.invocation is not None:
        # use the ants invocation id if available
        ants_invocation_id = ants_uploader.invocation['invocationId']
      else:
        # ants uploader maybe not be enabled if credentials are not found
        # it's still possible to upload to ResultDB in this case
        # use a random UUID if ants uploader is not enabled
        ants_invocation_id = str(uuid.uuid4())
      resultdb_uploader.set_ants_invocation_id(ants_invocation_id)

    # Initialize Sponge client.
    self._sponge_client = atest_sponge_client.AtestSpongeClient(
        is_prod=True,
        sponge_api_key=constants.MOBLY_SPONGE_API_KEY,
        sponge_authorization_token=str(uuid.uuid4()),
        gcs_bucket=constants.MOBLY_SPONGE_GCS_BUCKET,
        results_dir=self.results_dir,
        user_enabled_upload=user_enabled_upload,
    )

    if self._sponge_client.enabled:
      self._sponge_client.preprocess_invocation()

    try:
      for tinfo in test_infos:
        # Pre-test setup
        test_files = self._get_test_files(tinfo)
        py_executable = self._setup_python_env(test_files.requirements_txt)
        if atest_configs.GLOBAL_ARGS and atest_configs.GLOBAL_ARGS.serial:
          serials = atest_configs.GLOBAL_ARGS.serial
        else:
          serials = self._get_cvd_serials()
        if constants.DISABLE_INSTALL not in extra_args:
          self._install_apks(test_files.test_apks, serials)
        mobly_config = self._generate_mobly_config(
            mobly_args, serials, test_files
        )

        # Generate command and run
        test_cases = self._get_test_cases_from_spec(tinfo)
        mobly_command = self._get_mobly_command(
            py_executable,
            test_files.mobly_pkg,
            mobly_config,
            test_cases,
            mobly_args,
        )
        ret_code |= self._run_and_handle_results(
            mobly_command,
            tinfo,
            rerun_options,
            mobly_args,
            reporter,
            ants_uploader,
            resultdb_uploader,
        )
    finally:
      if ants_uploader.enabled:
        ants_uploader.finalize_invocation()
        ants_uploader.add_result_link(reporter)
      if resultdb_uploader.enabled:
        if resultdb_uploader.upload():
          logging.debug('Successfully uploaded test results to ResultDB.')
          resultdb_uploader.add_result_link(reporter)
        else:
          logging.error('Failed to upload test results to ResultDB.')
      if self._sponge_client.enabled:
        self._sponge_client.add_result_link(reporter)
        self._sponge_client.postprocess_invocation()
      self._cleanup()
    return ret_code

  def host_env_check(self) -> None:
    """Checks that host env has met requirements."""

  def get_test_runner_build_reqs(
      self, test_infos: List[test_info.TestInfo]
  ) -> Set[str]:
    """Returns a set of build targets required by the test runner."""
    build_targets = set()
    if self._skip_test_build:
      return build_targets
    build_targets.update(test_runner_base.gather_build_targets(test_infos))
    return build_targets

  # pylint: disable=unused-argument
  def generate_run_commands(
      self,
      test_infos: List[test_info.TestInfo],
      extra_args: Dict[str, Any],
      _port: Optional[int] = None,
  ) -> List[str]:
    """Generates a list of run commands from TestInfos.

    Args:
        test_infos: A set of TestInfo instances.
        extra_args: A Dict of extra args to append.
        _port: Unused.

    Returns:
        A list of run commands to run the tests.
    """
    # TODO: to be implemented
    return []

  def _parse_custom_args(self, argv: list[str]) -> argparse.Namespace:
    """Parse custom CLI args into Mobly runner options."""
    parser = argparse.ArgumentParser(prog='atest ... --')
    parser.add_argument(
        '--config',
        help=(
            'Path to a custom Mobly testbed config. Overrides all other '
            'configuration options.'
        ),
    )
    parser.add_argument(
        '--testbed',
        help=(
            'Selects the name of the testbed to use for the test. Only '
            'use this option in conjunction with --config. Defaults to '
            '"LocalTestBed".'
        ),
    )
    parser.add_argument(
        '--testparam',
        metavar='PARAM=VALUE',
        help=(
            'A test param for Mobly, specified in the format '
            '"param=value". These values can then be accessed as '
            'TestClass.user_params in the test. This option is '
            'repeatable.'
        ),
        action='append',
    )
    return parser.parse_known_args(argv)[0]

  def _get_rerun_options(self, extra_args: dict[str, Any]) -> RerunOptions:
    """Get rerun options from extra_args."""
    iters = extra_args.get(constants.ITERATIONS, 1)
    reruns = extra_args.get(constants.RERUN_UNTIL_FAILURE, 0)
    retries = extra_args.get(constants.RETRY_ANY_FAILURE, 0)
    return RerunOptions(
        max(iters, reruns, retries), bool(reruns), bool(retries)
    )

  def _get_test_files(self, tinfo: test_info.TestInfo) -> MoblyTestFiles:
    """Gets test resource files from a given TestInfo."""
    mobly_pkg = None
    requirements_txt = None
    test_apks = []
    misc_data = []
    logging.debug('Getting test resource files for %s', tinfo.test_name)
    for path in (tinfo.data.get(constants.MODULE_INSTALLED) or []):
      path_str = str(path.expanduser().absolute())
      if not path.is_file():
        raise MoblyTestRunnerError(_ERROR_TEST_FILE_NOT_FOUND % path_str)
      if path.name == tinfo.test_name:
        mobly_pkg = path_str
      elif path.name == FILE_REQUIREMENTS_TXT:
        requirements_txt = path_str
      elif path.suffix == FILE_SUFFIX_APK:
        test_apks.append(path_str)
      else:
        misc_data.append(path_str)
      logging.debug('Found test resource file %s.', path_str)
    if mobly_pkg is None:
      raise MoblyTestRunnerError(_ERROR_NO_MOBLY_TEST_PKG)
    return MoblyTestFiles(mobly_pkg, requirements_txt, test_apks, misc_data)

  def _generate_mobly_config(
      self,
      mobly_args: argparse.Namespace,
      serials: List[str],
      test_files: MoblyTestFiles,
  ) -> str:
    """Creates a Mobly YAML config given the test parameters.

    If --config is specified, use that file as the testbed config.

    If --serial is specified, the test will use those specific devices,
    otherwise it will use all ADB-connected devices.

    For each --testparam specified in custom args, the test will add the
    param as a key-value pair under the testbed config's 'TestParams'.
    Values are limited to strings.

    Test resource paths (e.g. APKs) will be added to 'files' under
    'TestParams' so they could be accessed from the test script.

    Also set the Mobly results dir to <atest_results>/mobly_logs.

    Args:
        mobly_args: Custom args for the Mobly runner.
        serials: List of device serials.
        test_files: Files used by the Mobly test.

    Returns:
        Path to the generated config.
    """
    if mobly_args.config:
      config_path = os.path.abspath(os.path.expanduser(mobly_args.config))
      logging.debug('Using existing custom Mobly config at %s', config_path)
      with open(config_path, encoding='utf-8') as f:
        config = yaml.safe_load(f)
    else:
      local_testbed = {
          CONFIG_KEY_NAME: LOCAL_TESTBED,
          CONFIG_KEY_CONTROLLERS: {
              CONFIG_KEY_ANDROID_DEVICE: serials if serials else '*',
          },
          CONFIG_KEY_TEST_PARAMS: {},
      }
      if mobly_args.testparam:
        try:
          local_testbed[CONFIG_KEY_TEST_PARAMS].update(
              dict([param.split('=', 1) for param in mobly_args.testparam])
          )
        except ValueError as e:
          raise MoblyTestRunnerError(_ERROR_INVALID_TESTPARAMS) from e
      if test_files.test_apks or test_files.misc_data:
        files = {}
        files.update({
            Path(test_apk).stem: [test_apk] for test_apk in test_files.test_apks
        })
        files.update({
            Path(misc_file).name: [misc_file]
            for misc_file in test_files.misc_data
        })
        local_testbed[CONFIG_KEY_TEST_PARAMS][CONFIG_KEY_FILES] = files
      config = {
          CONFIG_KEY_TESTBEDS: [local_testbed],
      }
    # Use ATest logs directory as the Mobly log path
    log_path = os.path.join(self.results_dir, MOBLY_LOGS_DIR)
    config[CONFIG_KEY_MOBLY_PARAMS] = {
        CONFIG_KEY_LOG_PATH: log_path,
    }
    os.makedirs(log_path, exist_ok=True)
    config_path = os.path.join(log_path, CONFIG_FILE)
    logging.debug('Generating Mobly config at %s', config_path)
    with open(config_path, 'w', encoding='utf-8') as f:
      yaml.safe_dump(config, f, indent=4)
    return config_path

  def _setup_python_env(self, requirements_txt: Optional[str]) -> Optional[str]:
    """Sets up the local Python environment.

    If a requirements_txt file exists, creates a Python virtualenv and
    install dependencies. Otherwise, run the Mobly test binary directly.

    Args:
        requirements_txt: Path to the requirements.txt file, where the PyPI
          dependencies are declared. None if no such file exists.

    Returns:
        The virtualenv executable, or None.
    """
    if requirements_txt is None:
      logging.debug(
          'No requirements.txt file found. Running Mobly test package directly.'
      )
      return None
    venv_dir = tempfile.mkdtemp(prefix='venv_')
    logging.debug('Creating virtualenv at %s.', venv_dir)
    subprocess.check_call([PYTHON_3_11, '-m', 'venv', venv_dir])
    self._temppaths.append(venv_dir)
    venv_executable = os.path.join(venv_dir, 'bin', 'python')

    # Install requirements
    logging.debug('Installing dependencies from %s.', requirements_txt)
    cmd = [venv_executable, '-m', 'pip', 'install', '-r', requirements_txt]
    subprocess.check_call(cmd)
    return venv_executable

  def _get_cvd_serials(self) -> List[str]:
    """Gets the serials of cvd devices available for the test.

    Returns:
        A list of device serials.
    """
    if not (
        atest_configs.GLOBAL_ARGS.acloud_create
        or atest_configs.GLOBAL_ARGS.start_avd
    ):
      return []
    devices = atest_utils.get_adb_devices()
    return [
        device for device in devices if re.match(CVD_SERIAL_PATTERN, device)
    ]

  def _install_apks(self, apks: List[str], serials: List[str]) -> None:
    """Installs test APKs to devices.

    This can be toggled off by omitting the --install option.

    If --serial is specified, the APK will be installed to those specific
    devices, otherwise it will install to all ADB-connected devices.

    Args:
        apks: List of APK paths.
        serials: List of device serials.
    """
    serials = serials or atest_utils.get_adb_devices()
    for apk in apks:
      for serial in serials:
        logging.debug('Installing APK %s to device %s.', apk, serial)
        subprocess.check_call(['adb', '-s', serial, 'install', '-r', '-g', apk])

  def _get_test_cases_from_spec(self, tinfo: test_info.TestInfo) -> List[str]:
    """Get the list of test cases to run from the user-specified filters.

    Syntax for test_runner tests:
      MODULE:.#TEST_CASE_1[,TEST_CASE_2,TEST_CASE_3...]
      e.g.: `atest hello-world-test:.#test_hello,test_goodbye` ->
        [test_hello, test_goodbye]

    Syntax for suite_runner tests:
      MODULE:TEST_CLASS#TEST_CASE_1[,TEST_CASE_2,TEST_CASE_3...]
      e.g.: `atest hello-world-suite:HelloWorldTest#test_hello,test_goodbye`
        -> [HelloWorldTest.test_hello, HelloWorldTest.test_goodbye]

    Args:
        tinfo: The TestInfo of the test.

    Returns: List of test cases for the Mobly command.
    """
    if not tinfo.data.get('filter', None):
      return []
    (test_filter,) = tinfo.data['filter']
    if test_filter.methods:
      # If an actual class name is specified, assume this is a
      # suite_runner test and use 'CLASS.METHOD' for the Mobly test
      # selector.
      if test_filter.class_name.isalnum():
        return [
            '%s.%s' % (test_filter.class_name, method)
            for method in test_filter.methods
        ]
      # If the class name is a placeholder character (like '.'), assume
      # this is a test_runner test and use just 'METHOD' for the Mobly
      # test selector.
      return list(test_filter.methods)
    return [test_filter.class_name]

  def _get_mobly_command(
      self,
      py_executable: str,
      mobly_pkg: str,
      config_path: str,
      test_cases: List[str],
      mobly_args: argparse.ArgumentParser,
  ) -> List[str]:
    """Generates a single Mobly test command.

    Args:
        py_executable: Path to the Python executable.
        mobly_pkg: Path to the Mobly test package.
        config_path: Path to the Mobly config.
        test_cases: List of test cases to run.
        mobly_args: Custom args for the Mobly runner.

    Returns:
        The full Mobly test command.
    """
    command = [py_executable] if py_executable is not None else []
    command += [
        mobly_pkg,
        '-c',
        config_path,
        '--test_bed',
        mobly_args.testbed or LOCAL_TESTBED,
    ]
    if test_cases:
      command += ['--tests', *test_cases]
    return command

  # pylint: disable=broad-except
  # pylint: disable=too-many-arguments
  def _run_and_handle_results(
      self,
      mobly_command: List[str],
      tinfo: test_info.TestInfo,
      rerun_options: RerunOptions,
      mobly_args: argparse.ArgumentParser,
      reporter: result_reporter.ResultReporter,
      ants_uploader: ants_test_result_uploader.AntsTestResultUploader,
      resultdb_uploader: resultdb_test_result_uploader.ResultDBUploader,
  ) -> int:
    """Runs for the specified number of iterations and handles results.

    Args:
        mobly_command: Mobly command to run.
        tinfo: The TestInfo of the test.
        rerun_options: Rerun options for the test.
        mobly_args: Custom args for the Mobly runner.
        reporter: The ResultReporter for the test.
        uploader: The MoblyResultUploader used to store results for upload.

    Returns:
        0 if tests succeed, non-zero otherwise.
    """
    logging.debug(
        'Running Mobly test %s for %d iteration(s). '
        'rerun-until-failure: %s, retry-any-failure: %s.',
        tinfo.test_name,
        rerun_options.iterations,
        rerun_options.rerun_until_failure,
        rerun_options.retry_any_failure,
    )
    ret_code = atest_enum.ExitCode.SUCCESS

    # Create a Sponge target and configured target for the test.
    if self._sponge_client.enabled:
      self._sponge_client.preprocess_target(tinfo.test_name)

    for iteration_num in range(rerun_options.iterations):
      # Set up result reporter and uploader
      reporter.runners.clear()
      reporter.pre_test = None
      ants_uploader.start_new_workunit()

      # Run the Mobly test command
      curr_ret_code = self._run_mobly_command(mobly_command)
      ret_code |= curr_ret_code

      # Process the test results from the latest test run.
      latest_log_dir = os.path.join(
          self.results_dir,
          MOBLY_LOGS_DIR,
          mobly_args.testbed or LOCAL_TESTBED,
          LATEST_DIR,
        )
      # Get the real path of the latest log directory to avoid symlink issues
      # when uploading artifacts.
      latest_log_dir = os.readlink(latest_log_dir)
      summary_file = os.path.join(latest_log_dir, TEST_SUMMARY_YAML)
      test_results = self._process_test_results_from_summary(
          latest_log_dir,
          summary_file,
          tinfo,
          iteration_num,
          rerun_options.iterations,
          ants_uploader,
          resultdb_uploader,
      )
      for test_result in test_results:
        reporter.process_test_result(test_result)
      reporter.set_current_iteration_summary(iteration_num)
      try:
        ants_uploader.upload_test_results()
        ants_uploader.upload_test_artifacts(latest_log_dir)
        ants_uploader.set_workunit_iteration_details(iteration_num, rerun_options)
        ants_uploader.finalize_current_workunit()
      except Exception as e:
        logging.debug('Failed to upload test results. Error: %s', e)

      # Break if run ending conditions are met
      if (rerun_options.rerun_until_failure and curr_ret_code != 0) or (
          rerun_options.retry_any_failure and curr_ret_code == 0
      ):
        break

    # Finalize the Sponge target and configured target.
    if self._sponge_client.enabled:
      self._sponge_client.postprocess_target()
    return ret_code

  def _run_mobly_command(self, mobly_cmd: List[str]) -> int:
    """Runs the Mobly test command.

    Args:
        mobly_cmd: Mobly command to run.

    Returns:
        Return code of the Mobly command.
    """
    proc = self.run(
        shlex.join(mobly_cmd),
        output_to_stdout=bool(atest_configs.GLOBAL_ARGS.verbose),
    )
    return self.wait_for_subprocess(proc)

  # pylint: disable=too-many-locals
  def _process_test_results_from_summary(
      self,
      log_dir: str,
      summary_file: str,
      tinfo: test_info.TestInfo,
      iteration_num: int,
      total_iterations: int,
      ants_uploader: ants_test_result_uploader.AntsTestResultUploader,
      resultdb_uploader: resultdb_test_result_uploader.ResultDBUploader,
  ) -> List[test_runner_base.TestResult]:
    """Parses the Mobly summary file into test results for the ResultReporter

    as well as the MoblyResultUploader.

    Args:
        log_dir: The directory containing the Mobly logs.
        summary_file: The path to the Mobly summary file.
        tinfo: The TestInfo of the test.
        iteration_num: The index of the current iteration.
        total_iterations: The total number of iterations.
        uploader: The MoblyResultUploader used to store results for upload.
    """
    if not os.path.isfile(summary_file):
      raise MoblyTestRunnerError(_ERROR_NO_TEST_SUMMARY)

    # Find and parse 'Summary' section
    logging.debug('Processing results from summary file %s.', summary_file)
    with open(summary_file, 'r', encoding='utf-8') as f:
      summary = list(yaml.safe_load_all(f))

    # Populate test results
    reported_results = []
    records = [
        entry
        for entry in summary
        if entry[SUMMARY_KEY_TYPE] == SUMMARY_TYPE_RECORD
    ]
    for test_index, record in enumerate(records):
      # Add result for result reporter
      time_elapsed_ms = 0
      if (
          record.get(SUMMARY_KEY_END_TIME) is not None
          and record.get(SUMMARY_KEY_BEGIN_TIME) is not None
      ):
        time_elapsed_ms = (
            record[SUMMARY_KEY_END_TIME] - record[SUMMARY_KEY_BEGIN_TIME]
        )
      test_run_name = record[SUMMARY_KEY_TEST_CLASS]
      test_name = (
          f'{record[SUMMARY_KEY_TEST_CLASS]}.{record[SUMMARY_KEY_TEST_NAME]}'
      )
      if total_iterations > 1:
        test_run_name = f'{test_run_name} (#{iteration_num + 1})'
        test_name = f'{test_name} (#{iteration_num + 1})'
      reported_result = {
          'runner_name': self.NAME,
          'group_name': tinfo.test_name,
          'test_run_name': test_run_name,
          'test_name': test_name,
          'status': get_result_reporter_status_from_mobly_result(
              record[SUMMARY_KEY_RESULT]
          ),
          'details': record[SUMMARY_KEY_STACKTRACE],
          'test_count': test_index + 1,
          'group_total': len(records),
          'test_time': str(datetime.timedelta(milliseconds=time_elapsed_ms)),
          # Below values are unused
          'runner_total': None,
          'additional_info': {},
      }
      reported_results.append(test_runner_base.TestResult(**reported_result))

      # Add result for upload (if enabled)
      if ants_uploader.enabled:
        uploaded_result = {
            'invocationId': ants_uploader.invocation['invocationId'],
            'workUnitId': ants_uploader.current_workunit['id'],
            'testIdentifier': {
                'module': tinfo.test_name,
                'testClass': record[SUMMARY_KEY_TEST_CLASS],
                'method': record[SUMMARY_KEY_TEST_NAME],
            },
            'testStatus': get_test_storage_status_from_mobly_result(
                record[SUMMARY_KEY_RESULT]
            ),
            'timing': {
                'creationTimestamp': record[SUMMARY_KEY_BEGIN_TIME],
                'completeTimestamp': record[SUMMARY_KEY_END_TIME],
            },
        }
        if record[SUMMARY_KEY_RESULT] != SUMMARY_RESULT_PASS:
          uploaded_result['debugInfo'] = {
              'errorMessage': record[SUMMARY_KEY_DETAILS],
              'trace': record[SUMMARY_KEY_STACKTRACE],
          }
        ants_uploader.record_test_result(uploaded_result)

      if resultdb_uploader.enabled:
        start_time_ms = 0
        if record.get(SUMMARY_KEY_BEGIN_TIME) is not None:
          start_time_ms = record[SUMMARY_KEY_BEGIN_TIME]

        artifact_paths = []
        for root, _, file_names in os.walk(log_dir):
          for file_name in file_names:
            # get relative path to latest_log_dir
            file_path = os.path.join(root, file_name)
            # get the relative path to the results_dir since the
            # resultdb_uploader exe will be invoked from the results_dir
            relative_path = os.path.relpath(file_path, self.results_dir)
            artifact_paths.append(relative_path)

        ants_work_unit_id = (
            ants_uploader.current_workunit['id']
            if ants_uploader.current_workunit
            else str(uuid.uuid4())
        )

        uploaded_result = {
          'ants_work_unit_id': ants_work_unit_id,
          'module_name': tinfo.test_name,
          'class_name': record[SUMMARY_KEY_TEST_CLASS],
          'method_name': record[SUMMARY_KEY_TEST_NAME],
          'status': record[SUMMARY_KEY_RESULT],
          'start_time': int(start_time_ms * MILLI_TO_NANO_MULTIPLIER),
          'duration': int(time_elapsed_ms * MILLI_TO_NANO_MULTIPLIER),
          'artifact_paths': artifact_paths,
        }
        if record[SUMMARY_KEY_RESULT] != SUMMARY_RESULT_PASS:
          uploaded_result['summary_html'] = (
            f'<p><b>Error Message: </b>{record[SUMMARY_KEY_DETAILS]}</p>'
            f'<p><b>Stack Trace: </b>{record[SUMMARY_KEY_STACKTRACE]}</p>'
          )
        resultdb_uploader.add_test_result(uploaded_result)

    # Upload test result to Sponge and GCS
    if self._sponge_client.enabled:
      self._sponge_client.upload_test_result(
          log_dir, summary_file, iteration_num
      )
    return reported_results

  def _cleanup(self) -> None:
    """Cleans up temporary host files/directories."""
    logging.debug('Cleaning up temporary dirs/files.')
    for temppath in self._temppaths:
      if os.path.isdir(temppath):
        shutil.rmtree(temppath)
      else:
        os.remove(temppath)
    self._temppaths.clear()


def get_result_reporter_status_from_mobly_result(result: str):
  """Maps Mobly result to a ResultReporter status."""
  return _MOBLY_RESULT_TO_RESULT_REPORTER_STATUS.get(
      result, test_runner_base.ERROR_STATUS
  )


def get_test_storage_status_from_mobly_result(result: str):
  """Maps Mobly result to a test storage status."""
  return _MOBLY_RESULT_TO_TEST_STORAGE_STATUS.get(
      result, TEST_STORAGE_STATUS_UNSPECIFIED
  )
