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

"""Module Finder class."""

from collections import Counter
import functools
import logging
import os
import pathlib
import shlex
import time
from typing import List
import xml.etree.ElementTree as ET

from atest import arg_parser
from atest import atest_configs
from atest import atest_error
from atest import atest_utils
from atest import constants
from atest.atest_enum import DetectType
from atest.metrics import metrics
from atest.test_finders import test_filter_utils
from atest.test_finders import test_finder_base
from atest.test_finders import test_finder_utils
from atest.test_finders import test_info
from atest.test_runners import atest_tf_test_runner
from atest.test_runners import mobly_test_runner
from atest.test_runners import robolectric_test_runner
from atest.test_runners import vts_tf_test_runner

# These are suites in LOCAL_COMPATIBILITY_SUITE that aren't really suites so
# we can ignore them.
_SUITES_TO_IGNORE = frozenset({'general-tests', 'device-tests', 'tests'})


class ModuleFinder(test_finder_base.TestFinderBase):
  """Module finder class."""

  NAME = 'MODULE'
  _TEST_RUNNER = atest_tf_test_runner.AtestTradefedTestRunner.NAME
  _MOBLY_RUNNER = mobly_test_runner.MoblyTestRunner.NAME
  _ROBOLECTRIC_RUNNER = robolectric_test_runner.RobolectricTestRunner.NAME
  _VTS_TEST_RUNNER = vts_tf_test_runner.VtsTradefedTestRunner.NAME
  _PERF_PROFILE_SUFFIX = '-profile'

  def __init__(self, module_info=None):
    super().__init__()
    self.root_dir = os.environ.get(constants.ANDROID_BUILD_TOP)
    self.module_info = module_info

  def _determine_modules_to_test(
      self, module_path: str, test_file_path: str = None
  ) -> set[str]:
    """Determine which module the user is trying to test.

    Returns the modules to test. If there are multiple possibilities, will
    ask the user. Otherwise will return the only module found.

    Args:
        module_path: String path of module to look for.
        test_file_path: String path of input file where the test is found.

    Returns:
        A set of the module names.
    """
    modules_to_test = set()

    if test_file_path:
      modules_to_test = self.module_info.get_modules_by_path_in_srcs(
          path=test_file_path,
          testable_modules_only=True,
      )

    # If a single module path matches contains the path of the given test file
    # in its MODULE_SRCS, do not continue to extract modules.
    if len(modules_to_test) == 1:
      return modules_to_test

    modules_to_test |= self.module_info.get_modules_by_path(
        path=module_path,
        testable_modules_only=True,
    )

    # Checking for additional possible module paths
    additional_paths = []
    tests_path = os.path.join(module_path, 'tests')
    if os.path.exists(os.path.join(self.root_dir, tests_path)):
      additional_paths.append(tests_path)
    test_path = os.path.join(module_path, 'test')
    if os.path.exists(os.path.join(self.root_dir, test_path)):
      additional_paths.append(test_path)
    if additional_paths:
      logging.debug(
          'Adding additional possible module location(s): %s', additional_paths
      )

    for new_path in additional_paths:
      modules_to_test |= self.module_info.get_modules_by_path(
          path=new_path,
          testable_modules_only=True,
      )

    return test_finder_utils.extract_selected_tests(modules_to_test)

  def _is_vts_module(self, module_name):
    """Returns True if the module is a vts10 module, else False."""
    mod_info = self.module_info.get_module_info(module_name)
    suites = []
    if mod_info:
      suites = mod_info.get(constants.MODULE_COMPATIBILITY_SUITES, [])
    # Pull out all *ts (cts, tvts, etc) suites.
    suites = [suite for suite in suites if suite not in _SUITES_TO_IGNORE]
    return len(suites) == 1 and 'vts10' in suites

  def _update_to_vts_test_info(self, test):
    """Fill in the fields with vts10 specific info.

    We need to update the runner to use the vts10 runner and also find the
    test specific dependencies.

    Args:
        test: TestInfo to update with vts10 specific details.

    Returns:
        TestInfo that is ready for the vts10 test runner.
    """
    test.test_runner = self._VTS_TEST_RUNNER
    config_file = os.path.join(
        self.root_dir, test.data[constants.TI_REL_CONFIG]
    )
    # Need to get out dir (special logic is to account for custom out dirs).
    # The out dir is used to construct the build targets for the test deps.
    out_dir = os.environ.get(constants.ANDROID_HOST_OUT)
    custom_out_dir = os.environ.get(constants.ANDROID_OUT_DIR)
    # If we're not an absolute custom out dir, get no-absolute out dir path.
    if custom_out_dir is None or not os.path.isabs(custom_out_dir):
      out_dir = os.path.relpath(out_dir, self.root_dir)
    vts_out_dir = os.path.join(out_dir, 'vts10', 'android-vts10', 'testcases')
    # Parse dependency of default staging plans.
    xml_paths = test_finder_utils.search_integration_dirs(
        constants.VTS_STAGING_PLAN,
        self.module_info.get_paths(constants.VTS_TF_MODULE),
    )
    vts_xmls = set()
    vts_xmls.add(config_file)
    for xml_path in xml_paths:
      vts_xmls |= test_finder_utils.get_plans_from_vts_xml(xml_path)
    for config_file in vts_xmls:
      # Add in vts10 test build targets.
      for target in test_finder_utils.get_targets_from_vts_xml(
          config_file, vts_out_dir, self.module_info
      ):
        test.add_build_target(target)
    test.add_build_target('vts-test-core')
    test.add_build_target(test.test_name)
    return test

  def _update_to_mobly_test_info(self, test):
    """Update the fields for a Mobly test.

    The runner will be updated to the Mobly runner.

    The module's build output paths will be stored in the test_info data.

    Args:
        test: TestInfo to be updated with Mobly fields.

    Returns:
        TestInfo with updated Mobly fields.
    """
    # Set test runner to MoblyTestRunner
    test.test_runner = self._MOBLY_RUNNER
    # Add test module as build target
    module_name = test.test_name
    test.add_build_target(module_name)
    # Add module's installed paths to data, so the runner may access the
    # module's build outputs.
    installed_paths = self.module_info.get_installed_paths(module_name)
    test.data[constants.MODULE_INSTALLED] = installed_paths
    return test

  def _update_legacy_robolectric_test_info(self, test):
    """Update the fields for a legacy robolectric test.

    This method is updating test_name when the given is a legacy robolectric
    test, and assigning Robolectric Runner for it.

    e.g. WallPaperPicker2RoboTests is a legacy robotest, and the test_name
    will become RunWallPaperPicker2RoboTests and run it with Robolectric
    Runner.

    Args:
        test: TestInfo to be updated with robolectric fields.

    Returns:
        TestInfo with updated robolectric fields.
    """
    test.test_runner = self._ROBOLECTRIC_RUNNER
    test.test_name = self.module_info.get_robolectric_test_name(
        self.module_info.get_module_info(test.test_name)
    )
    return test

  # pylint: disable=too-many-branches
  def _process_test_info(self, test):
    """Process the test info and return some fields updated/changed.

    We need to check if the test found is a special module (like vts10) and
    update the test_info fields (like test_runner) appropriately.

    Args:
        test: TestInfo that has been filled out by a find method.

    Returns:
        TestInfo that has been modified as needed and return None if
        this module can't be found in the module_info.
    """
    module_name = test.test_name
    mod_info = self.module_info.get_module_info(module_name)
    if not mod_info:
      return None
    test.module_class = mod_info['class']
    test.install_locations = test_finder_utils.get_install_locations(
        mod_info.get(constants.MODULE_INSTALLED, [])
    )
    # Check if this is only a vts10 module.
    if self._is_vts_module(test.test_name):
      return self._update_to_vts_test_info(test)
    # Check if this is a Mobly test module.
    if self.module_info.is_mobly_module(mod_info):
      return self._update_to_mobly_test_info(test)
    test.robo_type = self.module_info.get_robolectric_type(test.test_name)
    if test.robo_type:
      test.install_locations = {constants.DEVICELESS_TEST}
      if test.robo_type == constants.ROBOTYPE_MODERN:
        test.add_build_target(test.test_name)
        return test
      if test.robo_type == constants.ROBOTYPE_LEGACY:
        return self._update_legacy_robolectric_test_info(test)
    rel_config = test.data[constants.TI_REL_CONFIG]
    for target in self._get_build_targets(module_name, rel_config):
      test.add_build_target(target)
    # (b/177626045) Probe target APK for running instrumentation tests to
    # prevent RUNNER ERROR by adding target application(module) to the
    # build_targets, and install these target apks before testing.
    artifact_map = self.module_info.get_instrumentation_target_apps(module_name)
    if artifact_map:
      logging.debug('Found %s an instrumentation test.', module_name)
      for art in artifact_map.keys():
        test.add_build_target(art)
      logging.debug(
          'Add %s to build targets...', ', '.join(artifact_map.keys())
      )
      test.artifacts = []
      for p in artifact_map.values():
        test.artifacts += p
      logging.debug('Will install target APK: %s\n', test.artifacts)
      metrics.LocalDetectEvent(
          detect_type=DetectType.FOUND_TARGET_ARTIFACTS,
          result=len(test.artifacts),
      )
    # For device side java test, it will use
    # com.android.compatibility.testtype.DalvikTest as test runner in
    # cts-dalvik-device-test-runner.jar
    if self.module_info.is_auto_gen_test_config(module_name):
      if constants.MODULE_CLASS_JAVA_LIBRARIES in test.module_class:
        for dalvik_dep in test_finder_utils.DALVIK_TEST_DEPS:
          if self.module_info.is_module(dalvik_dep):
            test.add_build_target(dalvik_dep)
    # Update test name if the test belong to extra config which means it's
    # test config name is not the same as module name. For extra config, it
    # index will be greater or equal to 1.
    try:
      if mod_info.get(constants.MODULE_TEST_CONFIG, []).index(rel_config) > 0:
        config_test_name = os.path.splitext(os.path.basename(rel_config))[0]
        logging.debug(
            'Replace test_info.name(%s) to %s', test.test_name, config_test_name
        )
        test.test_name = config_test_name
    except ValueError:
      pass
    return test

  def _get_build_targets(self, module_name, rel_config):
    """Get the test deps.

    Args:
        module_name: name of the test.
        rel_config: XML for the given test.

    Returns:
        Set of build targets.
    """
    targets = set()
    if not self.module_info.is_auto_gen_test_config(module_name):
      config_file = os.path.join(self.root_dir, rel_config)
      targets = test_finder_utils.get_targets_from_xml(
          config_file, self.module_info
      )
    if constants.VTS_CORE_SUITE in self.module_info.get_module_info(
        module_name
    ).get(constants.MODULE_COMPATIBILITY_SUITES, []):
      targets.add(constants.VTS_CORE_TF_MODULE)
    for suite in self.module_info.get_module_info(module_name).get(
        constants.MODULE_COMPATIBILITY_SUITES, []
    ):
      targets.update(constants.SUITE_DEPS.get(suite, []))
    for module_path in self.module_info.get_paths(module_name):
      mod_dir = module_path.replace('/', '-')
      targets.add(constants.MODULES_IN + mod_dir)
    # (b/184567849) Force adding module_name as a build_target. This will
    # allow excluding MODULES-IN-* and prevent from missing build targets.
    if module_name and self.module_info.is_module(module_name):
      targets.add(module_name)
    # If it's a MTS test, add cts-tradefed as test dependency.
    if constants.MTS_SUITE in self.module_info.get_module_info(module_name).get(
        constants.MODULE_COMPATIBILITY_SUITES, []
    ):
      if self.module_info.is_module(constants.CTS_JAR):
        targets.add(constants.CTS_JAR)
    return targets

  def _get_module_test_config(self, module_name, rel_config=None) -> list[str]:
    """Get the value of test_config in module_info.

    Get the value of 'test_config' in module_info if its
    auto_test_config is not true.
    In this case, the test_config is specified by user.
    If not, return rel_config.

    Args:
        module_name: A string of the test's module name.
        rel_config: XML for the given test.

    Returns:
        A list of string of test_config path if found, else return rel_config.
    """
    default_all_config = not (
        atest_configs.GLOBAL_ARGS
        and atest_configs.GLOBAL_ARGS.test_config_select
    )
    mod_info = self.module_info.get_module_info(module_name)
    if mod_info:
      test_configs = []
      test_config_list = mod_info.get(constants.MODULE_TEST_CONFIG, [])
      if test_config_list:
        # multiple test configs
        if len(test_config_list) > 1:
          test_configs = test_finder_utils.extract_selected_tests(
              test_config_list, default_all=default_all_config
          )
        else:
          test_configs = test_config_list
      if test_configs:
        return test_configs
      # Double check if below section is needed.
      if (
          not self.module_info.is_auto_gen_test_config(module_name)
          and test_configs
      ):
        return test_configs
    return [rel_config] if rel_config else []

  # pylint: disable=too-many-branches
  # pylint: disable=too-many-locals
  def _get_test_info_filter(
      self,
      path,
      methods,
      rel_module_dir=None,
      class_name=None,
      is_native_test=False,
  ):
    """Get test info filter.

    Args:
        path: A string of the test's path.
        methods: A set of method name strings.
        rel_module_dir: Optional. A string of the module dir no-absolute to
          root.
        class_name: Optional. A string of the class name.
        is_native_test: Optional. A boolean variable of whether to search for a
          native test or not.

    Returns:
        A set of test info filter.
    """
    _, file_name = test_finder_utils.get_dir_path_and_filename(path)
    ti_filter = frozenset()
    if os.path.isfile(path) and is_native_test:
      class_info = test_finder_utils.get_cc_class_info(path)
      ti_filter = frozenset([
          test_info.TestFilter(
              test_filter_utils.get_cc_filter(
                  class_info,
                  class_name if class_name is not None else '*',
                  methods,
              ),
              frozenset(),
          )
      ])
    # Path to java file.
    elif file_name and constants.JAVA_EXT_RE.match(file_name):
      full_class_name = test_filter_utils.get_fully_qualified_class_name(path)
      methods = frozenset(
          test_filter_utils.get_java_method_filters(path, methods)
      )
      ti_filter = frozenset([test_info.TestFilter(full_class_name, methods)])
    # Path to cc file.
    elif file_name and constants.CC_EXT_RE.match(file_name):
      # TODO: b/173019813 - Should setup correct filter for an input file.
      if not test_finder_utils.has_cc_class(path):
        raise atest_error.MissingCCTestCaseError(
            "Can't find CC class in %s" % path
        )
      class_info = test_finder_utils.get_cc_class_info(path)
      cc_filters = []
      for classname, _ in class_info.items():
        cc_filters.append(
            test_info.TestFilter(
                test_filter_utils.get_cc_filter(class_info, classname, methods),
                frozenset(),
            )
        )
      ti_filter = frozenset(cc_filters)
    # If input path is a folder and have class_name information.
    elif not file_name and class_name:
      ti_filter = frozenset([test_info.TestFilter(class_name, methods)])
    # Path to non-module dir, treat as package.
    elif not file_name and rel_module_dir != os.path.relpath(
        path, self.root_dir
    ):
      dir_items = [os.path.join(path, f) for f in os.listdir(path)]
      for dir_item in dir_items:
        if constants.JAVA_EXT_RE.match(dir_item):
          package_name = test_filter_utils.get_package_name(dir_item)
          if package_name:
            # methods should be empty frozenset for package.
            if methods:
              raise atest_error.MethodWithoutClassError(
                  '%s: Method filtering requires class' % str(methods)
              )
            ti_filter = frozenset([test_info.TestFilter(package_name, methods)])
            break
    logging.debug('_get_test_info_filter() ti_filter: %s', ti_filter)
    return ti_filter

  def _get_rel_config(self, test_path):
    """Get config file's no-absolute path.

    Args:
        test_path: A string of the test absolute path.

    Returns:
        A string of config's no-absolute path, else None.
    """
    test_dir = os.path.dirname(test_path)
    rel_module_dir = test_finder_utils.find_parent_module_dir(
        self.root_dir, test_dir, self.module_info
    )
    if rel_module_dir:
      return os.path.join(rel_module_dir, constants.MODULE_CONFIG)
    return None

  def _get_test_infos(self, test_path, rel_config, module_name, test_filter):
    """Get test_info for test_path.

    Args:
        test_path: A string of the test path.
        rel_config: A string of rel path of config.
        module_name: A string of the module name to use.
        test_filter: A test info filter.

    Returns:
        A list of TestInfo namedtuple if found, else None.
    """
    if not rel_config:
      rel_config = self._get_rel_config(test_path)
      if not rel_config:
        return None
    if module_name:
      module_names = [module_name]
    else:
      module_names = self._determine_modules_to_test(
          os.path.dirname(rel_config),
          test_path if self._is_comparted_src(test_path) else None,
      )
    test_infos = []
    if module_names:
      for mname in module_names:
        # The real test config might be record in module-info.
        mod_info = self.module_info.get_module_info(mname)
        if not mod_info:
          continue
        rel_configs = self._get_module_test_config(mname, rel_config=rel_config)
        for rel_cfg in rel_configs:
          tinfo = self._process_test_info(
              test_info.TestInfo(
                  test_name=mname,
                  test_runner=self._TEST_RUNNER,
                  build_targets=set(),
                  data={
                      constants.TI_FILTER: test_filter,
                      constants.TI_REL_CONFIG: rel_cfg,
                  },
                  compatibility_suites=mod_info.get(
                      constants.MODULE_COMPATIBILITY_SUITES, []
                  ),
              )
          )
          if tinfo:
            test_infos.append(tinfo)
    return test_infos

  def find_test_by_module_name(self, module_name):
    """Find test for the given module name.

    Args:
        module_name: A string of the test's module name.

    Returns:
        A list that includes only 1 populated TestInfo namedtuple
        if found, otherwise None.
    """
    tinfos = []
    mod_info = self.module_info.get_module_info(module_name)
    if self.module_info.is_testable_module(mod_info):
      # path is a list with only 1 element.
      rel_config = os.path.join(
          mod_info[constants.MODULE_PATH][0], constants.MODULE_CONFIG
      )
      rel_configs = self._get_module_test_config(
          module_name, rel_config=rel_config
      )
      for rel_config in rel_configs:
        tinfo = self._process_test_info(
            test_info.TestInfo(
                test_name=module_name,
                test_runner=self._TEST_RUNNER,
                build_targets=set(),
                data={
                    constants.TI_REL_CONFIG: rel_config,
                    constants.TI_FILTER: frozenset(),
                },
                compatibility_suites=mod_info.get(
                    constants.MODULE_COMPATIBILITY_SUITES, []
                ),
            )
        )
        if tinfo:
          tinfos.append(tinfo)
      if tinfos:
        return tinfos
    return None

  def find_test_by_kernel_class_name(self, module_name, class_name):
    """Find kernel test for the given class name.

    Args:
        module_name: A string of the module name to use.
        class_name: A string of the test's class name.

    Returns:
        A list of populated TestInfo namedtuple if test found, else None.
    """

    class_name, methods = test_filter_utils.split_methods(class_name)
    test_configs = self._get_module_test_config(module_name)
    if not test_configs:
      return None
    tinfos = []
    for test_config in test_configs:
      test_config_path = os.path.join(self.root_dir, test_config)
      mod_info = self.module_info.get_module_info(module_name)
      ti_filter = frozenset([test_info.TestFilter(class_name, methods)])
      if test_finder_utils.is_test_from_kernel_xml(
          test_config_path, class_name
      ):
        tinfo = self._process_test_info(
            test_info.TestInfo(
                test_name=module_name,
                test_runner=self._TEST_RUNNER,
                build_targets=set(),
                data={
                    constants.TI_REL_CONFIG: test_config,
                    constants.TI_FILTER: ti_filter,
                },
                compatibility_suites=mod_info.get(
                    constants.MODULE_COMPATIBILITY_SUITES, []
                ),
            )
        )
        if tinfo:
          tinfos.append(tinfo)
    if tinfos:
      return tinfos
    return None

  def find_test_by_class_name(
      self,
      class_name: str,
      module_name: str = None,
      rel_config_path: str = None,
      is_native_test: bool = False,
  ) -> list[test_info.TestInfo] | None:
    """Find test files given a class name.

    If module_name and rel_config not given it will calculate it determine
    it by looking up the tree from the class file.

    Args:
        class_name: A string of the test's class name.
        module_name: Optional. A string of the module name to use.
        rel_config_path: Optional. A string of module dir relative to repo root.
        is_native_test: A boolean variable of whether to search for a native
          test or not.

    Returns:
        A list of populated TestInfo namedtuple if test found, else None.
    """
    class_name, methods = test_filter_utils.split_methods(class_name)
    search_class_name = class_name
    # For parameterized gtest, test class will be automerged to
    # $(class_prefix)/$(base_class) name. Using $(base_class) for searching
    # matched TEST_P to make sure test class is matched.
    if '/' in search_class_name:
      search_class_name = str(search_class_name).split('/')[-1]

    def remove_duplicated_test(
        test_paths: List[str] | None,
    ) -> List[str] | None:
      """Remove duplicated test paths that generate the same command.

      Check for each TF commands generated with test_path.
      Only keep the first test_path if the generated command is the same.

      Returns:
          A subset or the same list of the test paths from test_paths.
          or None if test_paths is None.
      """
      if test_paths is None:
        return None

      from atest import test_runner_handler

      is_sts_enabled = getattr(
          atest_configs.GLOBAL_ARGS, 'smart_test_selection', False
      )
      # Only do the filtering when sts enabled
      if is_sts_enabled and module_name and len(test_paths) > 1:
        # Remove duplicated test paths when they generates same commands:
        filtered_tests = []
        known_fingerprints_list = []
        for test_path in test_paths:
          test_filter = self._get_test_info_filter(
              test_path,
              methods,
              class_name=class_name,
              is_native_test=is_native_test,
          )
          test_infos = self._get_test_infos(
              test_path, rel_config_path, module_name, test_filter
          )

          # A random value for command generation.
          # GLOBAL_ARGS.device_count_config will be updated to proper value later.
          atest_configs.GLOBAL_ARGS.device_count_config = 1
          # try generate the command
          for (
              test_runner,
              tests,
          ) in test_runner_handler.group_tests_by_test_runners(test_infos):
            if test_runner.NAME == self._TEST_RUNNER:
              runner = test_runner(
                  '/tmp',
                  mod_info=self.module_info,
                  extra_args={},
              )
              run_cmds = runner.generate_run_commands(tests, {})
              for run_cmd in run_cmds:
                current_command_fingerprint = Counter(shlex.split(run_cmd))

                # check if generated command exists, it will be skipped from the result
                if current_command_fingerprint in known_fingerprints_list:
                  logging.debug(
                      'Test [%s] has been filtered out due to same generated'
                      ' command',
                      test_path,
                  )
                else:
                  known_fingerprints_list.append(current_command_fingerprint)
                  filtered_tests.append(test_path)
                  logging.debug(
                      'Added generated command [%s] from Test [%s]',
                      run_cmd,
                      test_path,
                  )
          return filtered_tests if filtered_tests else test_paths
      # No filtering needed
      return test_paths

    test_paths = []
    # Search using the path where the config file is located.
    if rel_config_path:
      test_paths = test_finder_utils.find_class_file(
          os.path.join(self.root_dir, os.path.dirname(rel_config_path)),
          search_class_name,
          is_native_test,
          methods,
      )
      if not test_paths:
        atest_utils.print_and_log_info(
            'Did not find class (%s) under module path (%s), '
            'researching from repo root.',
            class_name,
            rel_config_path,
        )
    # Search from the root dir.
    if not test_paths:
      test_paths = test_finder_utils.find_class_file(
          self.root_dir,
          search_class_name,
          is_native_test,
          module_name,
          methods,
          remove_duplicated_test,
      )
    # If we already have module name, use path in module-info as test_path.
    if not test_paths:
      if not module_name:
        return None
      # Use the module path as test_path.
      module_paths = self.module_info.get_paths(module_name)
      test_paths = []
      for rel_module_path in module_paths:
        test_paths.append(os.path.join(self.root_dir, rel_module_path))

    tinfos = []
    for test_path in test_paths:
      test_filter = self._get_test_info_filter(
          test_path,
          methods,
          class_name=class_name,
          is_native_test=is_native_test,
      )
      test_infos = self._get_test_infos(
          test_path, rel_config_path, module_name, test_filter
      )
      # If input include methods, check if tinfo match.
      if test_infos and len(test_infos) > 1 and methods:
        test_infos = self._get_matched_test_infos(test_infos, methods)
      if test_infos:
        tinfos.extend(test_infos)

    return tinfos if tinfos else None

  def _get_matched_test_infos(self, test_infos, methods):
    """Get the test_infos matched the given methods.

    Args:
        test_infos: A list of TestInfo obj.
        methods: A set of method name strings.

    Returns:
        A list of matched TestInfo namedtuple, else None.
    """
    matched_test_infos = set()
    for tinfo in test_infos:
      test_config, test_srcs = test_finder_utils.get_test_config_and_srcs(
          tinfo, self.module_info
      )
      if test_config:
        filter_dict = atest_utils.get_android_junit_config_filters(test_config)
        # Always treat the test_info is matched if no filters found.
        if not filter_dict.keys():
          matched_test_infos.add(tinfo)
          continue
        for method in methods:
          if self._is_srcs_match_method_annotation(
              method, test_srcs, filter_dict
          ):
            logging.debug(
                'For method:%s Test:%s matched filter_dict: %s',
                method,
                tinfo.test_name,
                filter_dict,
            )
            matched_test_infos.add(tinfo)
    return list(matched_test_infos)

  def _is_srcs_match_method_annotation(self, method, srcs, annotation_dict):
    """Check if input srcs matched annotation.

    Args:
        method: A string of test method name.
        srcs: A list of source file of test.
        annotation_dict: A dictionary record the include and exclude
          annotations.

    Returns:
        True if input method matched the annotation of input srcs, else
        None.
    """
    include_annotations = annotation_dict.get(constants.INCLUDE_ANNOTATION, [])
    exclude_annotations = annotation_dict.get(constants.EXCLUDE_ANNOTATION, [])
    for src in srcs:
      include_methods = set()
      src_path = os.path.join(self.root_dir, src)
      # Add methods matched include_annotations.
      for annotation in include_annotations:
        include_methods.update(
            test_finder_utils.get_annotated_methods(annotation, src_path)
        )
      if exclude_annotations:
        # For exclude annotation, get all the method in the input srcs,
        # and filter out the matched annotation.
        exclude_methods = set()
        all_methods = test_finder_utils.get_java_methods(src_path)
        for annotation in exclude_annotations:
          exclude_methods.update(
              test_finder_utils.get_annotated_methods(annotation, src_path)
          )
        include_methods = all_methods - exclude_methods
      if method in include_methods:
        return True
    return False

  def find_test_by_module_and_class(
      self, module_class: str
  ) -> list[test_info.TestInfo]:
    """Find the test info given a MODULE:CLASS string.

    Args:
        module_class: A string of form MODULE:CLASS or MODULE:CLASS#METHOD.

    Returns:
        A list of populated TestInfo if found, else None.
    """
    parse_result = test_finder_utils.parse_test_reference(module_class)
    if not parse_result:
      return None
    module_name = parse_result['module_name']
    class_name = parse_result['pkg_class_name']
    method_name = parse_result.get('method_name', '')
    if method_name:
      class_name = class_name + '#' + method_name

    # module_infos is a list of TestInfo with at most 1 element.
    module_infos = self.find_test_by_module_name(module_name)
    module_info = module_infos[0] if module_infos else None
    if not module_info:
      return None
    find_result = None
    # If the target module is JAVA or Python test, search class name.
    find_result = self.find_test_by_class_name(
        class_name,
        module_name,
        module_info.data.get(constants.TI_REL_CONFIG),
        self.module_info.is_native_test(module_name),
    )
    # kernel target test is also define as NATIVE_TEST in build system.
    # TODO: b/157210083 - Update find_test_by_kernel_class_name method to
    # support gen_rule use case.
    if not find_result:
      find_result = self.find_test_by_kernel_class_name(module_name, class_name)
    # Find by cc class.
    if not find_result:
      find_result = self.find_test_by_cc_class_name(
          class_name,
          module_info.test_name,
          module_info.data.get(constants.TI_REL_CONFIG),
      )
    return find_result

  def find_test_by_package_name(
      self, package, module_name=None, rel_config=None
  ):
    """Find the test info given a PACKAGE string.

    Args:
        package: A string of the package name.
        module_name: Optional. A string of the module name.
        rel_config: Optional. A string of rel path of config.

    Returns:
        A list of populated TestInfo namedtuple if found, else None.
    """
    _, methods = test_filter_utils.split_methods(package)
    if methods:
      raise atest_error.MethodWithoutClassError(
          '%s: Method filtering requires class' % (methods)
      )
    # Confirm that packages exists and get user input for multiples.
    if rel_config:
      search_dir = os.path.join(self.root_dir, os.path.dirname(rel_config))
    else:
      search_dir = self.root_dir
    package_paths = test_finder_utils.run_find_cmd(
        test_finder_utils.TestReferenceType.PACKAGE, search_dir, package
    )
    package_paths = package_paths if package_paths is not None else []
    # Package path will be the full path to the dir represented by package.
    if not package_paths:
      if not module_name:
        return None
      module_paths = self.module_info.get_paths(module_name)
      for rel_module_path in module_paths:
        package_paths.append(os.path.join(self.root_dir, rel_module_path))
    test_filter = frozenset([test_info.TestFilter(package, frozenset())])
    test_infos = []
    for package_path in package_paths:
      tinfo = self._get_test_infos(
          package_path, rel_config, module_name, test_filter
      )
      if tinfo:
        test_infos.extend(tinfo)
    return test_infos if test_infos else None

  def find_test_by_module_and_package(self, module_package):
    """Find the test info given a MODULE:PACKAGE string.

    Args:
        module_package: A string of form MODULE:PACKAGE

    Returns:
        A list of populated TestInfo namedtuple if found, else None.
    """
    parse_result = test_finder_utils.parse_test_reference(module_package)
    if not parse_result:
      return None
    module_name = parse_result['module_name']
    package = parse_result['pkg_class_name']
    method = parse_result.get('method_name', '')
    if method:
      package = package + '#' + method

    # module_infos is a list with at most 1 element.
    module_infos = self.find_test_by_module_name(module_name)
    module_info = module_infos[0] if module_infos else None
    if not module_info:
      return None
    return self.find_test_by_package_name(
        package,
        module_info.test_name,
        module_info.data.get(constants.TI_REL_CONFIG),
    )

  def find_test_by_path(self, rel_path: str) -> List[test_info.TestInfo]:
    """Find the first test info matching the given path.

    Strategy:
        path_to_java_file --> Resolve to CLASS
        path_to_cc_file --> Resolve to CC CLASS
        path_to_module_file -> Resolve to MODULE
        path_to_module_dir -> Resolve to MODULE
        path_to_dir_with_class_files--> Resolve to PACKAGE
        path_to_any_other_dir --> Resolve as MODULE

    Args:
        rel_path: A string of the relative path to $BUILD_TOP.

    Returns:
        A list of populated TestInfo namedtuple if test found, else None
    """
    logging.debug('Finding test by path: %s', rel_path)
    path, methods = test_filter_utils.split_methods(rel_path)
    # create absolute path from cwd and remove symbolic links
    path = os.path.realpath(path)
    if not os.path.exists(path):
      return None
    if methods and not test_finder_utils.has_method_in_file(path, methods):
      return None
    dir_path, _ = test_finder_utils.get_dir_path_and_filename(path)
    # Module/Class
    rel_module_dir = test_finder_utils.find_parent_module_dir(
        self.root_dir, dir_path, self.module_info
    )

    # If the input file path does not belong to a module(by searching
    # upwards to the build_top), check whether it belongs to the dependency
    # of modules.
    if not rel_module_dir:
      testable_modules = self.module_info.get_modules_by_include_deps(
          self.module_info.get_modules_by_path_in_srcs(rel_path),
          testable_module_only=True,
      )
      if testable_modules:
        test_filter = self._get_test_info_filter(
            path, methods, rel_module_dir=rel_module_dir
        )
        tinfos = []
        for testable_module in testable_modules:
          rel_config = os.path.join(
              self.module_info.get_paths(testable_module)[0],
              constants.MODULE_CONFIG,
          )
          tinfos.extend(
              self._get_test_infos(
                  path, rel_config, testable_module, test_filter
              )
          )
        metrics.LocalDetectEvent(
            detect_type=DetectType.FIND_TEST_IN_DEPS, result=1
        )
        return tinfos

    if not rel_module_dir:
      # Try to find unit-test for input path.
      path = os.path.relpath(
          os.path.realpath(rel_path),
          os.environ.get(constants.ANDROID_BUILD_TOP, ''),
      )
      unit_tests = test_finder_utils.find_host_unit_tests(
          self.module_info, path
      )
      if unit_tests:
        tinfos = []
        for unit_test in unit_tests:
          tinfo = self._get_test_infos(
              path, constants.MODULE_CONFIG, unit_test, frozenset()
          )
          if tinfo:
            tinfos.extend(tinfo)
        return tinfos
      return None
    rel_config = os.path.join(rel_module_dir, constants.MODULE_CONFIG)
    test_filter = self._get_test_info_filter(
        path, methods, rel_module_dir=rel_module_dir
    )
    return self._get_test_infos(path, rel_config, None, test_filter)

  def find_test_by_cc_class_name(
      self, class_name, module_name=None, rel_config=None
  ):
    """Find test files given a cc class name.

    If module_name and rel_config not given, test will be determined
    by looking up the tree for files which has input class.

    Args:
        class_name: A string of the test's class name.
        module_name: Optional. A string of the module name to use.
        rel_config: Optional. A string of module dir no-absolute to repo root.

    Returns:
        A list of populated TestInfo namedtuple if test found, else None.
    """
    # Check if class_name is prepended with file name. If so, trim the
    # prefix and keep only the class_name.
    if '.' in class_name:
      # (b/202764540) Strip prefixes of a cc class.
      # Assume the class name has a format of file_name.class_name
      class_name = class_name[class_name.rindex('.') + 1 :]
      atest_utils.print_and_log_info(
          'Search with updated class name: %s', class_name
      )
    return self.find_test_by_class_name(
        class_name, module_name, rel_config, is_native_test=True
    )

  def get_testable_modules_with_ld(self, user_input, ld_range=0):
    """Calculate the edit distances of the input and testable modules.

    The user input will be calculated across all testable modules and
    results in integers generated by Levenshtein Distance algorithm.
    To increase the speed of the calculation, a bound can be applied to
    this method to prevent from calculating every testable modules.

    Guessing from typos, e.g. atest atest_unitests, implies a tangible range
    of length that Atest only needs to search within it, and the default of
    the bound is 2.

    Guessing from keywords however, e.g. atest --search Camera, means that
    the uncertainty of the module name is way higher, and Atest should walk
    through all testable modules and return the highest possibilities.

    Args:
        user_input: A string of the user input.
        ld_range: An integer that range the searching scope. If the length of
          user_input is 10, then Atest will calculate modules of which length is
          between 8 and 12. 0 is equivalent to unlimited.

    Returns:
        A List of LDs and possible module names. If the user_input is "fax",
        the output will be like:
        [[2, "fog"], [2, "Fix"], [4, "duck"], [7, "Duckies"]]

        Which means the most lilely names of "fax" are fog and Fix(LD=2),
        while Dickies is the most unlikely one(LD=7).
    """
    atest_utils.colorful_print(
        '\nSearching for similar module names using fuzzy search...',
        constants.CYAN,
    )
    search_start = time.time()
    testable_modules = sorted(self.module_info.get_testable_modules(), key=len)
    lower_bound = len(user_input) - ld_range
    upper_bound = len(user_input) + ld_range
    testable_modules_with_ld = []
    for module_name in testable_modules:
      # Dispose those too short or too lengthy.
      if ld_range != 0:
        if len(module_name) < lower_bound:
          continue
        if len(module_name) > upper_bound:
          break
      testable_modules_with_ld.append([
          test_finder_utils.get_levenshtein_distance(user_input, module_name),
          module_name,
      ])
    search_duration = time.time() - search_start
    logging.debug('Fuzzy search took %ss', search_duration)
    metrics.LocalDetectEvent(
        detect_type=DetectType.FUZZY_SEARCH_TIME, result=round(search_duration)
    )
    return testable_modules_with_ld

  def get_fuzzy_searching_results(self, user_input):
    """Give results which have no more than allowance of edit distances.

    Args:
        user_input: the target module name for fuzzy searching.

    Returns:
        A list of guessed modules.
    """
    modules_with_ld = self.get_testable_modules_with_ld(
        user_input, ld_range=constants.LD_RANGE
    )
    guessed_modules = []
    for distance_, module_ in modules_with_ld:
      if distance_ <= abs(constants.LD_RANGE):
        guessed_modules.append(module_)
    return guessed_modules

  def find_test_by_config_name(self, config_name):
    """Find test for the given config name.

    Args:
        config_name: A string of the test's config name.

    Returns:
        A list that includes only 1 populated TestInfo namedtuple
        if found, otherwise None.
    """
    for module_name, mod_info in self.module_info.name_to_module_info.items():
      test_configs = mod_info.get(constants.MODULE_TEST_CONFIG, [])
      for test_config in test_configs:
        test_config_name = os.path.splitext(os.path.basename(test_config))[0]
        if test_config_name == config_name:
          tinfo = test_info.TestInfo(
              test_name=test_config_name,
              test_runner=self._TEST_RUNNER,
              build_targets=self._get_build_targets(module_name, test_config),
              data={
                  constants.TI_REL_CONFIG: test_config,
                  constants.TI_FILTER: frozenset(),
              },
              compatibility_suites=mod_info.get(
                  constants.MODULE_COMPATIBILITY_SUITES, []
              ),
              module_name=module_name,
          )
          if tinfo:
            # There should have only one test_config with the same
            # name in source tree.
            return [tinfo]
    return None

  def find_test_by_perf_junit_classes(
      self, junit_class_name: str
  ) -> list[test_info.TestInfo]:
    """Find test for the given junit class name.

    Args:
        junit_class_name: A string of the junit class name.

    Returns:
        A list of populated TestInfo namedtuple if test found, else empty list.
    """
    test_infos = []
    for module_name, mod_info in self.module_info.name_to_module_info.items():
      test_configs = mod_info.get(constants.MODULE_TEST_CONFIG, [])
      for test_config in test_configs:
        test_config_name = os.path.splitext(os.path.basename(test_config))[0]
        if test_config_name.endswith(self._PERF_PROFILE_SUFFIX):
          continue
        if '/.intermediates/' in test_config:
          continue
        test_xml = os.path.join(self.root_dir, test_config)
        if (
            not pathlib.Path(test_xml).is_file()
            and pathlib.Path(test_xml).suffix == '.config'
        ):
          test_xml = test_xml.rsplit('.', 1)[0] + '.xml'

        found_class_name = self._get_junit_classes_from_test_xml(
            test_xml, junit_class_name
        )
        if found_class_name:
          tinfo = test_info.TestInfo(
              test_name=test_config_name,
              test_runner=self._TEST_RUNNER,
              build_targets=self._get_build_targets(module_name, test_config),
              data={
                  constants.TI_REL_CONFIG: test_config,
                  constants.TI_FILTER: frozenset(),
                  constants.TI_MODULE_ARG: [(
                      f'{{com.android.tradefed.testtype.AndroidJUnitTest}}class',
                      f'{found_class_name}',
                  )],
              },
              compatibility_suites=mod_info.get(
                  constants.MODULE_COMPATIBILITY_SUITES, []
              ),
              module_name=module_name,
          )

          test_infos.append(tinfo)

    return test_finder_utils.extract_selected_tests(
        test_infos,
        name_func=lambda t: t.test_name,
        target_test_identifier=junit_class_name,
    )

  @functools.lru_cache(maxsize=102400)
  def _get_junit_classes_from_test_xml(
      self, test_xml: str, junit_class_name: str
  ) -> str:
    """Get the junit classes from the test xml file."""

    if not pathlib.Path(test_xml).is_file():
      return None

    xml_root = ET.parse(test_xml).getroot()
    for i in xml_root:
      if (
          'name' not in i.attrib
          or 'value' not in i.attrib
          or i.attrib['name']
          not in ('android-junit:class', 'android-junit:include-filter')
      ):
        continue
      class_name_value = i.attrib['value']
      for full_class_name in class_name_value.split(','):
        if (
            junit_class_name == full_class_name
            or junit_class_name == full_class_name.split('.')[-1]
        ):
          return full_class_name

    include_configs = xml_root.findall('.//include')

    git_dir = self._get_git_path(test_xml)
    for include_config in include_configs:
      name = include_config.attrib['name'].strip()
      if not os.path.splitext(os.path.basename(name))[0].endswith(
          self._PERF_PROFILE_SUFFIX
      ):
        continue

      include_paths = test_finder_utils.search_integration_dirs(
          os.path.splitext(name)[0], [git_dir]
      )
      for include_path in include_paths:
        found_class_name = self._get_junit_classes_from_test_xml(
            include_path, junit_class_name
        )
        if found_class_name:
          return found_class_name
    # print('test_xml done ')
    return None

  @staticmethod
  @functools.lru_cache(maxsize=102400)
  def _get_git_path(file_path: str) -> str:
    """Get the path of the git repository for the input file.

    Args:
        file_path: A string of the path to find the git path it belongs.

    Returns:
        The path of the git repository for the input file, return the path of
        $ANDROID_BUILD_TOP if nothing find.
    """
    build_top = os.environ.get(constants.ANDROID_BUILD_TOP)
    parent = pathlib.Path(file_path).absolute().parent
    while not parent.samefile('/') and not parent.samefile(build_top):
      if parent.joinpath('.git').is_dir():
        return parent.absolute()
      parent = parent.parent
    return build_top

  @staticmethod
  def _is_comparted_src(path):
    """Check if the input path need to match srcs information in module.

    If path is a folder or android build file, we don't need to compart
    with module's srcs.

    Args:
        path: A string of the test's path.

    Returns:
        True if input path need to match with module's src info, else False.
    """
    if os.path.isdir(path):
      return False
    if atest_utils.is_build_file(path):
      return False
    return True


class MainlineModuleFinder(ModuleFinder):
  """Mainline Module finder class."""

  NAME = 'MAINLINE_MODULE'

  def __init__(self, module_info=None):
    super().__init__()
