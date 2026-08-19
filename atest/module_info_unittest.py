#!/usr/bin/env python3
#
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

"""Unittests for module_info."""

# pylint: disable=invalid-name
# pylint: disable=missing-function-docstring
# pylint: disable=too-many-lines

import collections
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock
import uuid
from atest import constants
from atest import module_info
from atest import unittest_constants as uc
from atest import unittest_utils
from pyfakefs import fake_filesystem_unittest

JSON_FILE_PATH = os.path.join(uc.TEST_DATA_DIR, uc.JSON_FILE)
CC_DEP_PATH = os.path.join(uc.TEST_DATA_DIR, uc.CC_DEP_FILE)
JAVA_DEP_PATH = os.path.join(uc.TEST_DATA_DIR, uc.JAVA_DEP_FILE)
EXPECTED_MOD_TARGET = 'tradefed'
EXPECTED_MOD_TARGET_PATH = ['tf/core']
UNEXPECTED_MOD_TARGET = 'this_should_not_be_in_module-info.json'
MOD_NO_PATH = 'module-no-path'
PATH_TO_MULT_MODULES = 'shared/path/to/be/used'
MULT_MODULES_WITH_SHARED_PATH = ['module2', 'module1']
PATH_TO_MULT_MODULES_WITH_MULTI_ARCH = 'shared/path/to/be/used2'
TESTABLE_MODULES_WITH_SHARED_PATH = [
    'multiarch1',
    'multiarch2',
    'multiarch3',
    'multiarch3_32',
]

ROBO_MODULE = 'FooTests'

MOBLY_MODULE = 'mobly-test'
MOBLY_MODULE_NO_TAG = 'mobly-test-no-tag'

# Mocking path allows str only, use os.path instead of Path.
with tempfile.TemporaryDirectory() as temp_dir:
  BUILD_TOP_DIR = temp_dir
SOONG_OUT_DIR = os.path.join(BUILD_TOP_DIR, 'out/soong')
PRODUCT_OUT_DIR = os.path.join(BUILD_TOP_DIR, 'out/target/product/vsoc_x86_64')
HOST_OUT_DIR = os.path.join(BUILD_TOP_DIR, 'out/host/linux-x86')

ENV_MOCK_TOP_IS_TEST_DATA = {
    constants.ANDROID_BUILD_TOP: uc.TEST_DATA_DIR,
    constants.ANDROID_PRODUCT_OUT: PRODUCT_OUT_DIR,
}


# TODO: (b/263199608) Suppress too-many-public-methods after refactoring.
# pylint: disable=protected-access, too-many-public-methods
class ModuleInfoUnittests(unittest.TestCase):
  """Unit tests for module_info.py"""

  def setUp(self) -> None:
    for path in [BUILD_TOP_DIR, PRODUCT_OUT_DIR, SOONG_OUT_DIR, HOST_OUT_DIR]:
      Path(path).mkdir(parents=True, exist_ok=True)
    shutil.copy2(JSON_FILE_PATH, PRODUCT_OUT_DIR)
    self.json_file_path = Path(PRODUCT_OUT_DIR) / uc.JSON_FILE
    shutil.copy2(CC_DEP_PATH, SOONG_OUT_DIR)
    self.cc_dep_path = Path(SOONG_OUT_DIR) / uc.CC_DEP_FILE
    shutil.copy2(JAVA_DEP_PATH, SOONG_OUT_DIR)
    self.java_dep_path = Path(SOONG_OUT_DIR) / uc.JAVA_DEP_FILE
    self.merged_dep_path = Path(PRODUCT_OUT_DIR) / uc.MERGED_DEP_FILE

  def tearDown(self) -> None:
    self.merged_dep_path.unlink(missing_ok=True)

  def test_target_name_is_relative_to_build_top(self):
    build_top = '/src/build_top'
    product_out = '/src/build_top/pout'
    env_mock = {
        constants.ANDROID_BUILD_TOP: build_top,
        constants.ANDROID_PRODUCT_OUT: product_out,
    }
    expected_target = os.path.relpath(
        os.path.join(product_out, uc.JSON_FILE), build_top
    )

    with mock.patch.dict('os.environ', env_mock, clear=True):
      actual_target = module_info.get_module_info_target()

      self.assertEqual(actual_target, expected_target)

  def test_target_name_is_in_absolute_path(self):
    build_top = '/src/build_top'
    product_out = '/somewhere/pout'
    env_mock = {
        constants.ANDROID_BUILD_TOP: build_top,
        constants.ANDROID_PRODUCT_OUT: product_out,
    }
    expected_target = os.path.join(product_out, uc.JSON_FILE)

    with mock.patch.dict('os.environ', env_mock, clear=True):
      actual_target = module_info.get_module_info_target()

      self.assertEqual(actual_target, expected_target)

  @mock.patch.object(module_info.Loader, 'load')
  def test_get_path_to_module_info(self, mock_load_module):
    """Test that we correctly create the path to module info dict."""
    mod_one = 'mod1'
    mod_two = 'mod2'
    mod_path_one = '/path/to/mod1'
    mod_path_two = '/path/to/mod2'
    mod_info_dict = {
        mod_one: {
            constants.MODULE_PATH: [mod_path_one],
            constants.MODULE_NAME: mod_one,
        },
        mod_two: {
            constants.MODULE_PATH: [mod_path_two],
            constants.MODULE_NAME: mod_two,
        },
    }
    mock_load_module.return_value = mod_info_dict
    path_to_mod_info = {
        mod_path_one: [{
            constants.MODULE_NAME: mod_one,
            constants.MODULE_PATH: [mod_path_one],
        }],
        mod_path_two: [{
            constants.MODULE_NAME: mod_two,
            constants.MODULE_PATH: [mod_path_two],
        }],
    }
    self.assertDictEqual(
        path_to_mod_info, module_info.get_path_to_module_info(mod_info_dict)
    )

  def test_is_module(self):
    """Test that we get the module when it's properly loaded."""
    # Load up the test json file and check that module is in it
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertTrue(mod_info.is_module(EXPECTED_MOD_TARGET))
    self.assertFalse(mod_info.is_module(UNEXPECTED_MOD_TARGET))

  def test_get_path(self):
    """Test that we get the module path when it's properly loaded."""
    # Load up the test json file and check that module is in it
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertEqual(
        mod_info.get_paths(EXPECTED_MOD_TARGET), EXPECTED_MOD_TARGET_PATH
    )
    self.assertEqual(mod_info.get_paths(MOD_NO_PATH), [])

  def test_get_module_names(self):
    """test that we get the module name properly."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertEqual(
        mod_info.get_module_names(EXPECTED_MOD_TARGET_PATH[0]),
        [EXPECTED_MOD_TARGET],
    )
    unittest_utils.assert_strict_equal(
        self,
        mod_info.get_module_names(PATH_TO_MULT_MODULES),
        MULT_MODULES_WITH_SHARED_PATH,
    )

  def test_path_to_mod_info(self):
    """test that we get the module name properly."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    module_list = [
        path_to_mod_info.get(constants.MODULE_NAME)
        for path_to_mod_info in mod_info.path_to_module_info[
            PATH_TO_MULT_MODULES_WITH_MULTI_ARCH
        ]
    ]
    self.assertCountEqual(module_list, TESTABLE_MODULES_WITH_SHARED_PATH)

  def test_is_suite_in_compatibility_suites(self):
    """Test is_suite_in_compatibility_suites."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    info = {constants.MODULE_COMPATIBILITY_SUITES: []}
    self.assertFalse(mod_info.is_suite_in_compatibility_suites('cts', info))
    info2 = {constants.MODULE_COMPATIBILITY_SUITES: ['cts']}
    self.assertTrue(mod_info.is_suite_in_compatibility_suites('cts', info2))
    self.assertFalse(mod_info.is_suite_in_compatibility_suites('vts10', info2))
    info3 = {constants.MODULE_COMPATIBILITY_SUITES: ['cts', 'vts10']}
    self.assertTrue(mod_info.is_suite_in_compatibility_suites('cts', info3))
    self.assertTrue(mod_info.is_suite_in_compatibility_suites('vts10', info3))
    self.assertFalse(mod_info.is_suite_in_compatibility_suites('ats', info3))

  def test_get_testable_modules(self):
    """Test get_testable_modules."""
    expected_testable_modules = {'Module1', 'Module2', 'Module3'}
    expected_test_suite_modules = {'Module1', 'Module2'}
    expected_null_suite_modules = {'Module3'}
    mod_info = create_module_info(
        modules=[
            test_module(name='Module1', compatibility_suites=['test-suite']),
            test_module(name='Module2', compatibility_suites=['test-suite']),
            test_module(name='Module3'),
            non_test_module(name='Dep1'),
        ]
    )

    actual_all_testable_modules = mod_info.get_testable_modules()
    actual_test_suite_modules = mod_info.get_testable_modules('test-suite')
    actual_null_suite_modules = mod_info.get_testable_modules('null-suite')

    self.assertSetEqual(actual_all_testable_modules, expected_testable_modules)
    self.assertSetEqual(actual_test_suite_modules, expected_test_suite_modules)
    self.assertSetEqual(actual_null_suite_modules, expected_null_suite_modules)

  def test_get_testable_modules_failed_to_find_suite(self):
    """Test get_testable_modules."""
    mod_info = create_module_info(
        modules=[
            test_module(name='Module1', compatibility_suites=['test-suite']),
            test_module(name='Module2', compatibility_suites=['test-suite']),
            test_module(name='Module3'),
            non_test_module(name='Dep1'),
        ]
    )

    actual_all_testable_modules = mod_info.get_testable_modules(
        'suite-not-exist'
    )

    self.assertSetEqual(actual_all_testable_modules, set())

  @mock.patch.dict(
      'os.environ',
      {
          constants.ANDROID_BUILD_TOP: '/',
          constants.ANDROID_PRODUCT_OUT: PRODUCT_OUT_DIR,
      },
  )
  def test_is_mobly_test(self):
    """Test is_mobly_test."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertTrue(
        mod_info.is_mobly_module(mod_info.get_module_info(MOBLY_MODULE))
    )
    self.assertFalse(
        mod_info.is_mobly_module(mod_info.get_module_info(MOBLY_MODULE_NO_TAG))
    )

  @mock.patch.dict(
      'os.environ',
      {
          constants.ANDROID_BUILD_TOP: '/',
          constants.ANDROID_PRODUCT_OUT: PRODUCT_OUT_DIR,
      },
  )
  @mock.patch.object(module_info.ModuleInfo, 'get_robolectric_type')
  def test_is_robolectric_test(self, mock_type):
    """Test is_robolectric_test."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    mock_type.return_value = constants.ROBOTYPE_MODERN
    self.assertTrue(mod_info.is_robolectric_test(ROBO_MODULE))
    mock_type.return_value = constants.ROBOTYPE_LEGACY
    self.assertTrue(mod_info.is_robolectric_test(ROBO_MODULE))
    mock_type.return_value = 0
    self.assertFalse(mod_info.is_robolectric_test(ROBO_MODULE))

  @mock.patch.object(module_info.ModuleInfo, 'is_module')
  def test_is_auto_gen_test_config(self, mock_is_module):
    """Test is_auto_gen_test_config correctly detects the module."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    mock_is_module.return_value = True

    mod_info.name_to_module_info = {
        'mod1': {constants.MODULE_AUTO_TEST_CONFIG: [True]},
        'mod2': {constants.MODULE_AUTO_TEST_CONFIG: [False]},
        'mod3': {constants.MODULE_AUTO_TEST_CONFIG: []},
        'mod4': {},
    }

    self.assertTrue(mod_info.is_auto_gen_test_config('mod1'))
    self.assertFalse(mod_info.is_auto_gen_test_config('mod2'))
    self.assertFalse(mod_info.is_auto_gen_test_config('mod3'))
    self.assertFalse(mod_info.is_auto_gen_test_config('mod4'))

  def test_merge_build_system_infos(self):
    """Test _merge_build_system_infos."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info_1 = {
        constants.MODULE_NAME: 'module_1',
        constants.MODULE_DEPENDENCIES: [],
    }
    name_to_mod_info = {'module_1': mod_info_1}
    expect_deps = ['test_dep_level_1_1', 'test_dep_level_1_2']
    name_to_mod_info = loader._merge_build_system_infos(
        name_to_mod_info, java_bp_info_path=self.java_dep_path
    )
    self.assertEqual(
        name_to_mod_info['module_1'].get(constants.MODULE_DEPENDENCIES),
        expect_deps,
    )

  def test_merge_build_system_infos_missing_keys(self):
    """Test _merge_build_system_infos for keys missing from module-info.json."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    name_to_mod_info = loader._merge_build_system_infos(
        {}, java_bp_info_path=self.java_dep_path
    )

    expect_deps = ['test_dep_level_1_1']
    self.assertEqual(
        name_to_mod_info['not_in_module_info'].get(
            constants.MODULE_DEPENDENCIES
        ),
        expect_deps,
    )

  def test_merge_dependency_with_ori_dependency(self):
    """Test _merge_dependency."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info_1 = {
        constants.MODULE_NAME: 'module_1',
        constants.MODULE_DEPENDENCIES: ['ori_dep_1'],
    }
    name_to_mod_info = {'module_1': mod_info_1}
    expect_deps = ['ori_dep_1', 'test_dep_level_1_1', 'test_dep_level_1_2']
    name_to_mod_info = loader._merge_build_system_infos(
        name_to_mod_info, java_bp_info_path=self.java_dep_path
    )
    self.assertEqual(
        name_to_mod_info['module_1'].get(constants.MODULE_DEPENDENCIES),
        expect_deps,
    )

  @mock.patch.dict('os.environ', ENV_MOCK_TOP_IS_TEST_DATA)
  def test_get_instrumentation_target_apps(self):
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    artifacts = {
        'AmSlam': {
            os.path.join(
                uc.TEST_DATA_DIR,
                'out/target/product/generic/data/app/AmSlam/AmSlam.apk',
            )
        }
    }
    # 1. If Android.bp is available, use `manifest` to determine the actual
    # manifest.
    bp_context = """android_test    {
            name: "AmSlamTests",
            manifest: 'AndroidManifest.xml',
            instrumentation_for: "AmSlam"
        }"""
    bp_file = Path(uc.TEST_DATA_DIR, 'foo/bar/AmSlam/test/Android.bp')
    bp_file.write_text(bp_context, encoding='utf-8')
    self.assertEqual(
        mod_info.get_instrumentation_target_apps('AmSlamTests'), artifacts
    )
    bp_file.unlink(missing_ok=True)
    # 2. If Android.bp is unavailable, search `AndroidManifest.xml`
    # arbitrarily.
    self.assertEqual(
        mod_info.get_instrumentation_target_apps('AmSlamTests'), artifacts
    )

  @mock.patch.dict('os.environ', ENV_MOCK_TOP_IS_TEST_DATA)
  def test_get_target_module_by_pkg(self):
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertEqual(
        'AmSlam',
        mod_info.get_target_module_by_pkg(
            package='c0m.andr0id.settingS',
            search_from=Path(uc.TEST_DATA_DIR) / 'foo/bar/AmSlam/test',
        ),
    )

  @mock.patch.dict('os.environ', ENV_MOCK_TOP_IS_TEST_DATA)
  def test_get_target_module_by_pkg_module_not_found(self):
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    self.assertEqual(
        '',
        mod_info.get_target_module_by_pkg(
            package='module_1',
            search_from=Path(uc.TEST_DATA_DIR) / 'foo/bar/module_1/test',
        ),
    )

  @mock.patch.dict('os.environ', ENV_MOCK_TOP_IS_TEST_DATA)
  def test_get_artifact_map(self):
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    artifacts = {
        'AmSlam': {
            os.path.join(
                uc.TEST_DATA_DIR,
                'out/target/product/generic/data/app/AmSlam/AmSlam.apk',
            )
        }
    }
    self.assertEqual(mod_info.get_artifact_map('AmSlam'), artifacts)

  @mock.patch.dict('os.environ', ENV_MOCK_TOP_IS_TEST_DATA)
  def test_get_filepath_from_module(self):
    """Test for get_filepath_from_module."""
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)

    expected_filepath = (
        Path(uc.TEST_DATA_DIR) / 'foo/bar/AmSlam' / 'AndroidManifest.xml'
    )
    self.assertEqual(
        mod_info.get_filepath_from_module('AmSlam', 'AndroidManifest.xml'),
        expected_filepath,
    )

    expected_filepath = (
        Path(uc.TEST_DATA_DIR) / 'foo/bar/AmSlam/test' / 'AndroidManifest.xml'
    )
    self.assertEqual(
        mod_info.get_filepath_from_module('AmSlamTests', 'AndroidManifest.xml'),
        expected_filepath,
    )

  def test_get_module_dependency(self):
    """Test get_module_dependency."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info = loader.load()
    expect_deps = {
        'test_dep_level_1_1',
        'module_1',
        'test_dep_level_1_2',
        'test_dep_level_2_2',
        'test_dep_level_2_1',
        'module_2',
    }
    loader._merge_build_system_infos(
        loader.name_to_module_info, java_bp_info_path=self.java_dep_path
    )
    self.assertSetEqual(
        mod_info.get_module_dependency('dep_test_module'), expect_deps
    )

  def test_get_module_dependency_w_loop(self):
    """Test get_module_dependency with problem dep file."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info = loader.load()
    # Java dependency file with a endless loop define.
    java_dep_file = os.path.join(
        uc.TEST_DATA_DIR, 'module_bp_java_loop_deps.json'
    )
    expect_deps = {
        'test_dep_level_1_1',
        'module_1',
        'test_dep_level_1_2',
        'test_dep_level_2_2',
        'test_dep_level_2_1',
        'module_2',
    }
    loader._merge_build_system_infos(
        loader.name_to_module_info, java_bp_info_path=java_dep_file
    )
    self.assertSetEqual(
        mod_info.get_module_dependency('dep_test_module'), expect_deps
    )

  def test_get_module_dependency_specialized_suites(self):
    """Test memoized BFS dependency resolution on specialized test suites."""
    mod_info = module_info.ModuleInfo()
    mod_info.name_to_module_info = {
        'RavenwoodUiTest_exp': {
            'dependencies': ['ravenwood-runtime', 'tradefed'],
            'compatibility_suites': ['ravenwood-tests'],
        },
        'ravenwood-runtime': {
            'dependencies': ['openjdk-host'],
        },
        'tradefed': {
            'dependencies': ['guava'],
        },
        'openjdk-host': {'dependencies': []},
        'guava': {'dependencies': []},
        'RobolectricTest': {
            'dependencies': ['robolectric-host-android_all', 'tradefed'],
            'compatibility_suites': ['robolectric-tests'],
        },
        'robolectric-host-android_all': {'dependencies': []},
    }
    ravenwood_deps = mod_info.get_module_dependency('RavenwoodUiTest_exp')
    self.assertIn('ravenwood-runtime', ravenwood_deps)
    self.assertIn('openjdk-host', ravenwood_deps)
    self.assertIn('tradefed', ravenwood_deps)
    self.assertIn('RavenwoodUiTest_exp', mod_info._module_deps_cache)

    robo_deps = mod_info.get_module_dependency('RobolectricTest')
    self.assertIn('robolectric-host-android_all', robo_deps)
    self.assertIn('tradefed', robo_deps)
    self.assertIn('RobolectricTest', mod_info._module_deps_cache)

  def test_get_install_module_dependency(self):
    """Test get_install_module_dependency."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info = loader.load()
    expect_deps = {'module_1', 'test_dep_level_2_1'}
    loader._merge_build_system_infos(
        loader.name_to_module_info, java_bp_info_path=self.java_dep_path
    )
    self.assertSetEqual(
        mod_info.get_install_module_dependency('dep_test_module'), expect_deps
    )

  def test_cc_merge_build_system_infos(self):
    """Test _merge_build_system_infos for cc."""
    loader = module_info.Loader(
        module_file=JSON_FILE_PATH, need_merge_fn=lambda: True
    )
    mod_info_1 = {
        constants.MODULE_NAME: 'module_cc_1',
        constants.MODULE_DEPENDENCIES: [],
    }
    name_to_mod_info = {'module_cc_1': mod_info_1}
    expect_deps = ['test_cc_dep_level_1_1', 'test_cc_dep_level_1_2']
    name_to_mod_info = loader._merge_build_system_infos(
        name_to_mod_info, cc_bp_info_path=self.cc_dep_path
    )
    self.assertEqual(
        name_to_mod_info['module_cc_1'].get(constants.MODULE_DEPENDENCIES),
        expect_deps,
    )

  def test_is_unit_test(self):
    """Test is_unit_test."""
    module_name = 'myModule'
    maininfo_with_unittest = {
        constants.MODULE_NAME: module_name,
        constants.MODULE_IS_UNIT_TEST: 'true',
    }

    self.assertTrue(module_info.ModuleInfo.is_unit_test(maininfo_with_unittest))

  def test_is_host_unit_test(self):
    """Test is_host_unit_test."""
    module_name = 'myModule'
    maininfo_with_host_unittest = {
        constants.MODULE_NAME: module_name,
        constants.MODULE_IS_UNIT_TEST: 'true',
        constants.MODULE_COMPATIBILITY_SUITES: ['host-unit-tests'],
        constants.MODULE_INSTALLED: uc.DEFAULT_INSTALL_PATH,
        constants.MODULE_AUTO_TEST_CONFIG: ['true'],
    }

    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)

    self.assertTrue(mod_info.is_host_unit_test(maininfo_with_host_unittest))

  def test_is_device_driven_test(self):
    module_name = 'myModule'
    maininfo_with_device_driven_test = {
        constants.MODULE_NAME: module_name,
        constants.MODULE_TEST_CONFIG: [
            os.path.join(uc.TEST_CONFIG_DATA_DIR, 'a.xml.data')
        ],
        constants.MODULE_INSTALLED: uc.DEFAULT_INSTALL_PATH,
        constants.MODULE_SUPPORTED_VARIANTS: ['DEVICE'],
    }
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)

    self.assertTrue(
        mod_info.is_device_driven_test(maininfo_with_device_driven_test)
    )

  def test_not_device_driven_test_when_suite_is_robolectric_test(self):
    module_name = 'myModule'
    maininfo_with_device_driven_test = {
        constants.MODULE_NAME: module_name,
        constants.MODULE_TEST_CONFIG: [
            os.path.join(uc.TEST_CONFIG_DATA_DIR, 'a.xml.data')
        ],
        constants.MODULE_INSTALLED: uc.DEFAULT_INSTALL_PATH,
        constants.MODULE_SUPPORTED_VARIANTS: ['DEVICE'],
        constants.MODULE_COMPATIBILITY_SUITES: ['robolectric-tests'],
    }
    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)

    self.assertFalse(
        mod_info.is_device_driven_test(maininfo_with_device_driven_test)
    )

  def test_is_host_driven_test(self):
    """Test is_host_driven_test."""
    test_name = 'myModule'
    expected_host_driven_info = {
        constants.MODULE_NAME: test_name,
        constants.MODULE_TEST_CONFIG: [
            os.path.join(uc.TEST_CONFIG_DATA_DIR, 'a.xml.data')
        ],
        constants.MODULE_INSTALLED: uc.DEFAULT_INSTALL_PATH,
        constants.MODULE_SUPPORTED_VARIANTS: ['HOST'],
    }
    mod_info = create_module_info([
        module(
            name=test_name,
            test_config=[os.path.join(uc.TEST_CONFIG_DATA_DIR, 'a.xml.data')],
            installed=uc.DEFAULT_INSTALL_PATH,
            supported_variants=['HOST'],
        )
    ])

    return_value = mod_info.is_host_driven_test(expected_host_driven_info)

    self.assertTrue(return_value)

  # TODO: (b/264015241) Stop mocking build variables.
  # TODO: (b/263199608) Re-write the test after refactoring module-info.py
  @mock.patch.dict(
      'os.environ',
      {
          constants.ANDROID_BUILD_TOP: uc.ATEST_PKG_DIR,
          constants.ANDROID_PRODUCT_OUT: PRODUCT_OUT_DIR,
      },
  )
  def test_has_mainline_modules(self):
    """Test has_mainline_modules."""
    name1 = 'MainModule1'
    mainline_module1 = ['foo2.apk', 'foo3.apk']
    name2 = 'MainModule2'
    mainline_module2 = ['foo1.apex']
    name3 = 'MainModule3'

    mod_info = module_info.load_from_file(module_file=JSON_FILE_PATH)
    # found in 'test_mainlne_modules' attribute.
    self.assertTrue(mod_info.has_mainline_modules(name1, mainline_module1))
    # found in the value of 'mainline-param' in test_config.
    self.assertTrue(mod_info.has_mainline_modules(name2, mainline_module2))
    # cannot be found in both 'test_mainline_modules' and 'test_config'.
    self.assertFalse(mod_info.has_mainline_modules(name3, mainline_module2))

  # TODO: (b/264015241) Stop mocking build variables.
  # TODO: (b/263199608) Re-write the test after refactoring module-info.py
  @mock.patch.dict(
      'os.environ',
      {
          constants.ANDROID_BUILD_TOP: os.path.dirname(__file__),
          constants.ANDROID_PRODUCT_OUT: PRODUCT_OUT_DIR,
      },
  )
  def test_get_module_info_for_multi_lib_module(self):
    my_module_name = 'MyMultiArchTestModule'
    multi_arch_json = Path(uc.TEST_DATA_DIR, 'multi_arch_module-info.json')
    mod_info = module_info.load_from_file(module_file=multi_arch_json)

    self.assertIsNotNone(mod_info.get_module_info(my_module_name))

  def test_get_modules_by_include_deps_w_testable_module_only_false(self):
    module_1 = module(
        name='module_1',
        dependencies=['dep1', 'dep2'],
    )
    module_2 = module(name='module_2', dependencies=['dep1', 'dep3'])
    mod_info = create_module_info([module_1, module_2])

    self.assertSetEqual(
        {'module_1', 'module_2'},
        mod_info.get_modules_by_include_deps(
            {'dep1'}, testable_module_only=False
        ),
    )
    self.assertSetEqual(
        {'module_1'},
        mod_info.get_modules_by_include_deps(
            {'dep2'}, testable_module_only=False
        ),
    )
    self.assertSetEqual(
        {'module_2'},
        mod_info.get_modules_by_include_deps(
            {'dep3'}, testable_module_only=False
        ),
    )

  @mock.patch.object(module_info.ModuleInfo, 'get_testable_modules')
  def test_get_modules_by_include_deps_w_testable_module_only_true(
      self, _testable_modules
  ):
    module_1 = module(
        name='module_1',
        dependencies=['dep1', 'dep2'],
    )
    module_2 = module(name='module_2', dependencies=['dep1', 'dep3'])
    mod_info = create_module_info([module_1, module_2])
    _testable_modules.return_value = []

    self.assertSetEqual(
        set(),
        mod_info.get_modules_by_include_deps(
            {'dep1'}, testable_module_only=True
        ),
    )

  def test_get_modules_by_path_in_srcs_no_module_found(self):
    module_1 = module(
        name='module_1',
        srcs=['path/src1', 'path/src2'],
    )
    module_2 = module(name='module_2', srcs=['path/src2', 'path/src3'])
    mod_info = create_module_info([module_1, module_2])

    self.assertSetEqual(
        set(), mod_info.get_modules_by_path_in_srcs('path/src4')
    )

  def test_get_modules_by_path_in_srcs_one_module_found(self):
    module_1 = module(
        name='module_1',
        srcs=['path/src1', 'path/src2'],
    )
    module_2 = module(name='module_2', srcs=['path/src2', 'path/src3'])
    mod_info = create_module_info([module_1, module_2])

    self.assertSetEqual(
        {'module_1'}, mod_info.get_modules_by_path_in_srcs('path/src1')
    )

  def test_get_modules_by_path_in_srcs_multiple_module_found(self):
    module_1 = module(
        name='module_1',
        srcs=['path/src1', 'path/src2'],
    )
    module_2 = module(name='module_2', srcs=['path/src2', 'path/src3'])
    mod_info = create_module_info([module_1, module_2])

    self.assertSetEqual(
        {'module_1', 'module_2'},
        mod_info.get_modules_by_path_in_srcs('path/src2'),
    )

  def test_contains_same_mainline_modules(self):
    mainline_modules = {'A.apex', 'B.apk'}
    self.assertTrue(
        module_info.contains_same_mainline_modules(
            mainline_modules, {'B.apk+A.apex'}
        )
    )
    self.assertFalse(
        module_info.contains_same_mainline_modules(
            mainline_modules, {'B.apk+C.apex'}
        )
    )

  def test_get_installed_paths_have_abs_path(self):
    mod_info = create_module_info(
        [module(name='my_module', installed=[Path('/a/b/c/d')])]
    )

    self.assertEqual(
        mod_info.get_installed_paths('my_module'), [Path('/a/b/c/d')]
    )

  @mock.patch.dict(
      'os.environ', {constants.ANDROID_BUILD_TOP: '/mocked/build_top'}
  )
  def test_get_installed_paths_have_relative_path(self):
    mod_info = create_module_info(
        [module(name='my_module', installed=['a/b/c/d'])]
    )

    self.assertEqual(
        mod_info.get_installed_paths('my_module'),
        [Path('/mocked/build_top/a/b/c/d')],
    )

  def test_get_code_under_test_module_name_is_not_found_in_module_info(self):
    mod_info = create_module_info(
        [
            module(
                name='my_module',
                code_under_test='code_under_test_module',
            )
        ]
    )

    # module_that_is_not_in_module_info is not found in mod_info.
    self.assertEqual(
        mod_info.get_code_under_test('module_that_is_not_in_module_info'),
        [],
    )

  def test_get_code_under_test_code_under_test_is_not_defined_in_module_info(
      self,
  ):
    mod_info = create_module_info([module(name='my_module')])

    # my_module is found in mod_info but code_under_test is not defined.
    self.assertEqual(
        mod_info.get_code_under_test('my_module'),
        [],
    )

  def test_get_code_under_test_code_under_test_is_defined_in_module_info(self):
    mod_info = create_module_info(
        [
            module(
                name='my_module',
                code_under_test='code_under_test_module',
            )
        ]
    )

    self.assertEqual(
        mod_info.get_code_under_test('my_module'),
        'code_under_test_module',
    )


class ModuleInfoTestFixture(fake_filesystem_unittest.TestCase):
  """Fixture for ModuleInfo tests."""

  def setUp(self):
    self.setUpPyfakefs()

  def create_empty_module_info(self):
    fake_temp_file_name = str(uuid.uuid4())
    self.fs.create_file(fake_temp_file_name, contents='{}')
    return module_info.load_from_file(module_file=fake_temp_file_name)

  def create_module_info(self, modules=None):
    mod_info = self.create_empty_module_info()
    modules = modules or []

    for m in modules:
      mod_info.name_to_module_info[m['module_name']] = m
      for path in m['path']:
        mod_info.path_to_module_info.setdefault(path, []).append(m)

    return mod_info


class HasTestConfigTest(ModuleInfoTestFixture):
  """Tests has_test_config in various conditions."""

  def test_return_true_if_test_config_is_not_empty(self):
    test_module_info = module(test_config=['config_file'])
    mod_info = self.create_module_info()

    return_value = mod_info.has_test_config(test_module_info)

    self.assertTrue(return_value)

  def test_return_true_if_auto_test_config_is_not_empty(self):
    test_module_info = module(auto_test_config=['no_empty'])
    mod_info = self.create_module_info()

    return_value = mod_info.has_test_config(test_module_info)

    self.assertTrue(return_value)

  def test_return_false_if_auto_test_config_and_test_config_empty(self):
    test_module_info = module(test_config=[], auto_test_config=[])
    mod_info = self.create_module_info()

    return_value = mod_info.has_test_config(test_module_info)

    self.assertFalse(return_value)


class ModuleInfoCompatibilitySuiteTest(ModuleInfoTestFixture):
  """Tests the compatibility suite in the module info."""

  def test_return_true_if_suite_in_test(self):
    test_module_info = module(compatibility_suites=['test_suite'])
    mod_info = self.create_module_info()

    return_value = mod_info.is_suite_in_compatibility_suites(
        'test_suite', test_module_info
    )

    self.assertTrue(return_value)

  def test_return_false_if_suite_not_in_test(self):
    test_module_info = module(compatibility_suites=['no_suite'])
    mod_info = self.create_module_info()

    return_value = mod_info.is_suite_in_compatibility_suites(
        'test_suite', test_module_info
    )

    self.assertFalse(return_value)

  def test_return_false_when_mod_info_is_empty(self):
    test_module_info = None
    mod_info = self.create_module_info()

    return_value = mod_info.is_suite_in_compatibility_suites(
        'test_suite', test_module_info
    )

    self.assertFalse(return_value)

  def test_return_false_when_mod_info_is_not_a_dict(self):
    test_module_info = ['no_a_dict']
    mod_info = self.create_module_info()

    return_value = mod_info.is_suite_in_compatibility_suites(
        'test_suite', test_module_info
    )

    self.assertFalse(return_value)


class RobolectricTestNameTest(ModuleInfoTestFixture):
  """Tests the Robolectric test name in the module info."""

  def test_return_empty_for_a_modern_robolectric_test(self):
    module_name = 'hello_world_test'
    info = modern_robolectric_test_module(name=module_name)
    mod_info = self.create_module_info(modules=[info])

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual('', return_module)

  def test_return_related_robolectric_run_module_name(self):
    module_name = 'hello_world_test'
    run_module_name = f'Run{module_name}'
    module_path = 'robolectric_path'
    info = non_test_module(name=module_name, path=module_path)
    mod_info = self.create_module_info(
        modules=[
            info,
            robolectric_class_non_test_module(
                name=run_module_name, path=module_path
            ),
        ]
    )

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual(run_module_name, return_module)

  def test_return_empty_when_no_related_robolectic_class_module(self):
    module_name = 'hello_world_test'
    run_module_name = f'Run{module_name}'
    module_path = 'robolectric_path'
    info = non_test_module(name=module_name, path=module_path)
    mod_info = self.create_module_info(
        modules=[
            info,
            non_test_module(name=run_module_name, path=module_path),
        ]
    )

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual('', return_module)

  def test_return_empty_if_related_module_name_not_start_with_Run(self):
    module_name = 'hello_world_test'
    run_module_name = f'Not_Run{module_name}'
    module_path = 'robolectric_path'
    info = robolectric_class_non_test_module(
        name=run_module_name, path=module_path
    )
    mod_info = self.create_module_info(
        modules=[
            non_test_module(name=module_name, path=module_path),
            info,
        ]
    )

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual('', return_module)

  def test_return_itself_for_a_robolectric_class_test_module(self):
    module_name = 'Run_hello_world_test'
    info = robolectric_class_non_test_module(name=module_name)
    mod_info = self.create_module_info(modules=[info])

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual(module_name, return_module)

  def test_return_empty_if_robolectric_class_module_not_start_with_Run(self):
    module_name = 'hello_world_test'
    info = robolectric_class_non_test_module(name=module_name)
    mod_info = self.create_module_info(modules=[info])

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual('', return_module)

  def test_return_0_when_no_mod_info(self):
    module_name = 'hello_world_test'
    info = non_test_module(name=module_name)
    mod_info = self.create_module_info(modules=[info])

    return_module = mod_info.get_robolectric_test_name(info)

    self.assertEqual('', return_module)


class RobolectricTestTypeTest(ModuleInfoTestFixture):
  """Tests the Robolectric test type in the module info."""

  def test_modern_robolectric_test_type(self):
    module_name = 'hello_world_test'
    mod_info = self.create_module_info(
        modules=[
            modern_robolectric_test_module(name=module_name),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, constants.ROBOTYPE_MODERN)

  def test_return_modern_if_compliant_with_modern_and_legacy(self):
    module_name = 'hello_world_test'
    module_path = 'robolectric_path'
    run_module_name = f'Run{module_name}'
    mod_info = self.create_module_info(
        modules=[
            modern_robolectric_test_module(name=module_name, path=module_path),
            robolectric_class_non_test_module(
                name=run_module_name, path=module_path
            ),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, constants.ROBOTYPE_MODERN)

  def test_not_modern_robolectric_test_if_suite_is_not_robolectric(self):
    module_name = 'hello_world_test'
    mod_info = self.create_module_info(
        modules=[
            non_test_module(
                name=module_name,
                compatibility_suites='not_robolectric_tests',
            ),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)

  def test_legacy_robolectric_test_type_if_has_related_run_robolectric_class_module(
      self,
  ):
    module_name = 'hello_world_test'
    run_module_name = f'Run{module_name}'
    module_path = 'robolectric_path'
    mod_info = self.create_module_info(
        modules=[
            non_test_module(name=module_name, path=module_path),
            robolectric_class_non_test_module(
                name=run_module_name, path=module_path
            ),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, constants.ROBOTYPE_LEGACY)

  def test_not_legacy_robolectric_test_type_if_module_is_tradefed_testable(
      self,
  ):
    module_name = 'hello_world_test'
    run_module_name = f'Run{module_name}'
    module_path = 'robolectric_path'
    mod_info = self.create_module_info(
        modules=[
            test_module(name=module_name, path=module_path),
            robolectric_class_test_module(
                name=run_module_name, path=module_path
            ),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)

  def test_robolectric_class_test_module(self):
    module_name = 'Run_hello_world_test'
    mod_info = self.create_module_info(
        modules=[
            robolectric_class_non_test_module(name=module_name),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, constants.ROBOTYPE_LEGACY)

  def test_not_robolectric_test_if_module_name_not_start_with_Run(self):
    module_name = 'hello_world_test'
    mod_info = self.create_module_info(
        modules=[
            robolectric_class_non_test_module(name=module_name),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)

  def test_return_0_when_no_related_robolectic_class_module(self):
    module_name = 'hello_world_test'
    run_module_name = f'Run{module_name}'
    module_path = 'robolectric_path'
    mod_info = self.create_module_info(
        modules=[
            non_test_module(name=module_name, path=module_path),
            non_test_module(name=run_module_name, path=module_path),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)

  def test_return_0_when_no_related_module_name_start_with_Run(self):
    module_name = 'hello_world_test'
    run_module_name = f'Not_Run{module_name}'
    module_path = 'robolectric_path'
    mod_info = self.create_module_info(
        modules=[
            non_test_module(name=module_name, path=module_path),
            robolectric_class_non_test_module(
                name=run_module_name, path=module_path
            ),
        ]
    )

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)

  def test_return_0_when_no_mod_info(self):
    module_name = 'hello_world_test'
    mod_info = self.create_module_info()

    return_value = mod_info.get_robolectric_type(module_name)

    self.assertEqual(return_value, 0)


class IsLegacyRobolectricClassTest(ModuleInfoTestFixture):
  """Tests is_legacy_robolectric_class in various conditions."""

  def test_return_true_if_module_class_is_robolectric(self):
    test_module_info = module(classes=[constants.MODULE_CLASS_ROBOLECTRIC])
    mod_info = self.create_module_info()

    return_value = mod_info.is_legacy_robolectric_class(test_module_info)

    self.assertTrue(return_value)

  def test_return_false_if_module_class_is_not_robolectric(self):
    test_module_info = module(classes=['not_robolectric'])
    mod_info = self.create_module_info()

    return_value = mod_info.is_legacy_robolectric_class(test_module_info)

    self.assertFalse(return_value)

  def test_return_false_if_module_class_is_empty(self):
    test_module_info = module(classes=[])
    mod_info = self.create_module_info()

    return_value = mod_info.is_legacy_robolectric_class(test_module_info)

    self.assertFalse(return_value)


class IsTestableModuleTest(ModuleInfoTestFixture):
  """Tests is_testable_module in various conditions."""

  def test_return_true_for_tradefed_testable_module(self):
    info = test_module()
    mod_info = self.create_module_info()

    return_value = mod_info.is_testable_module(info)

    self.assertTrue(return_value)

  def test_return_true_for_modern_robolectric_test_module(self):
    info = modern_robolectric_test_module()
    mod_info = self.create_module_info()

    return_value = mod_info.is_testable_module(info)

    self.assertTrue(return_value)

  def test_return_true_for_legacy_robolectric_test_module(self):
    info = legacy_robolectric_test_module()
    mod_info = self.create_module_info(modules=[info])

    return_value = mod_info.is_testable_module(info)

    self.assertTrue(return_value)

  def test_return_false_for_non_tradefed_testable_module(self):
    info = module(
        auto_test_config=[], test_config=[], installed=['installed_path']
    )
    mod_info = self.create_module_info()

    return_value = mod_info.is_testable_module(info)

    self.assertFalse(return_value)

  def test_return_false_for_no_installed_path_module(self):
    info = module(auto_test_config=['true'], installed=[])
    mod_info = self.create_module_info()

    return_value = mod_info.is_testable_module(info)

    self.assertFalse(return_value)

  def test_return_false_if_module_info_is_empty(self):
    info = {}
    mod_info = self.create_module_info()

    return_value = mod_info.is_testable_module(info)

    self.assertFalse(return_value)

  def test_return_false_for_phony_duplicate_module(self):
    """Test is_testable_module returns False for phony duplicate modules."""
    base_info = modern_robolectric_test_module(name='SettingsRoboTests')
    target_info = modern_robolectric_test_module(
        name='SettingsRoboTests-target'
    )
    host_info = modern_robolectric_test_module(
        name='SettingsRoboTests-host'
    )
    host_cross_info = modern_robolectric_test_module(
        name='SettingsRoboTests-host-cross'
    )
    mod_info = self.create_module_info(
        modules=[base_info, target_info, host_info, host_cross_info]
    )

    self.assertFalse(mod_info.is_testable_module(target_info))
    self.assertFalse(mod_info.is_testable_module(host_info))
    self.assertFalse(mod_info.is_testable_module(host_cross_info))


def create_module_info(modules=None):
  modules = modules or []
  name_to_module_info = {m['module_name']: m for m in modules}

  return module_info.load_from_dict(name_to_module_info)


def test_module(**kwargs):
  kwargs.setdefault('name', 'hello_world_test')
  return test(module(**kwargs))


def non_test_module(**kwargs):
  kwargs.setdefault('name', 'not_a_test')
  return non_test(module(**kwargs))


def modern_robolectric_test_module(**kwargs):
  kwargs.setdefault('name', 'hello_world_test')
  return test(robolectric_tests_suite(module(**kwargs)))


def legacy_robolectric_test_module(**kwargs):
  kwargs.setdefault('name', 'Run_hello_world_test')
  return robolectric_class_non_test_module(**kwargs)


def robolectric_class_test_module(**kwargs):
  kwargs.setdefault('name', 'hello_world_test')
  return test(robolectric_class(module(**kwargs)))


def robolectric_class_non_test_module(**kwargs):
  kwargs.setdefault('name', 'hello_world_test')
  return non_test(robolectric_class(module(**kwargs)))


# pylint: disable=too-many-arguments
def module(
    name=None,
    path=None,
    installed=None,
    classes=None,
    auto_test_config=None,
    test_config=None,
    shared_libs=None,
    dependencies=None,
    runtime_dependencies=None,
    data=None,
    data_dependencies=None,
    compatibility_suites=None,
    host_dependencies=None,
    srcs=None,
    supported_variants=None,
    code_under_test=None,
):
  return {
      constants.MODULE_NAME: name or 'libhello',
      constants.MODULE_CLASS: classes or ['ETC'],
      constants.MODULE_PATH: [path or ''],
      constants.MODULE_INSTALLED: installed or [],
      constants.MODULE_IS_UNIT_TEST: 'false',
      constants.MODULE_AUTO_TEST_CONFIG: auto_test_config or [],
      constants.MODULE_TEST_CONFIG: test_config or [],
      constants.MODULE_SHARED_LIBS: shared_libs or [],
      constants.MODULE_RUNTIME_DEPS: runtime_dependencies or [],
      constants.MODULE_DEPENDENCIES: dependencies or [],
      'data': data or [],
      constants.MODULE_DATA_DEPS: data_dependencies or [],
      constants.MODULE_COMPATIBILITY_SUITES: compatibility_suites or [],
      constants.MODULE_HOST_DEPS: host_dependencies or [],
      constants.MODULE_SRCS: srcs or [],
      constants.MODULE_SUPPORTED_VARIANTS: supported_variants or [],
      'code_under_test': code_under_test or [],
  }


def test(info):
  info[constants.MODULE_AUTO_TEST_CONFIG] = ['true']
  info[constants.MODULE_INSTALLED] = ['installed_path']
  return info


def non_test(info):
  info[constants.MODULE_AUTO_TEST_CONFIG] = []
  info[constants.MODULE_INSTALLED] = []
  return info


def robolectric_class(info):
  info[constants.MODULE_CLASS] = ['ROBOLECTRIC']
  return info


def robolectric_tests_suite(info):
  info = test(info)
  info.setdefault(constants.MODULE_COMPATIBILITY_SUITES, []).append(
      'robolectric-tests'
  )
  return info


class LazyJsonDictAndSqliteDictTest(unittest.TestCase):
  """Tests for LazyJsonDict and SqliteDict."""

  def test_lazy_json_dict_basic_operations(self):
    json_data = {
        'module_name': 'MyTestModule',
        'compatibility_suites': ['ravenwood-tests', 'cts'],
        'installed': ['/path/to/test'],
        'class': ['JAVA_LIBRARIES'],
    }
    lazy_dict = module_info.LazyJsonDict(json.dumps(json_data))

    self.assertIsInstance(lazy_dict, collections.abc.Mapping)
    self.assertIsInstance(lazy_dict, (dict, collections.abc.Mapping))
    self.assertEqual(lazy_dict['module_name'], 'MyTestModule')
    self.assertEqual(lazy_dict.get('module_name'), 'MyTestModule')
    self.assertEqual(lazy_dict.get('non_existent', 'default'), 'default')
    self.assertIn('compatibility_suites', lazy_dict)
    self.assertNotIn('non_existent', lazy_dict)
    self.assertEqual(len(lazy_dict), 4)
    self.assertEqual(set(lazy_dict.keys()), set(json_data.keys()))
    self.assertEqual(lazy_dict.copy(), json_data)
    self.assertEqual(lazy_dict, json_data)
    self.assertIn('LazyJsonDict', repr(lazy_dict))

  def test_is_suite_in_compatibility_suites_with_lazy_json_dict(self):
    mod_info = module_info.ModuleInfo()
    ravenwood_json = json.dumps({
        constants.MODULE_COMPATIBILITY_SUITES: ['ravenwood-tests'],
    })
    robo_json = json.dumps({
        constants.MODULE_COMPATIBILITY_SUITES: ['robolectric-tests'],
    })
    multi_json = json.dumps({
        constants.MODULE_COMPATIBILITY_SUITES: ['cts', 'host-unit-tests'],
    })

    lazy_ravenwood = module_info.LazyJsonDict(ravenwood_json)
    lazy_robo = module_info.LazyJsonDict(robo_json)
    lazy_multi = module_info.LazyJsonDict(multi_json)

    self.assertTrue(
        mod_info.is_suite_in_compatibility_suites(
            'ravenwood-tests', lazy_ravenwood
        )
    )
    self.assertFalse(
        mod_info.is_suite_in_compatibility_suites(
            'robolectric-tests', lazy_ravenwood
        )
    )
    self.assertTrue(
        mod_info.is_suite_in_compatibility_suites(
            'robolectric-tests', lazy_robo
        )
    )
    self.assertTrue(
        mod_info.is_suite_in_compatibility_suites('cts', lazy_multi)
    )
    self.assertTrue(
        mod_info.is_suite_in_compatibility_suites(
            'host-unit-tests', lazy_multi
        )
    )
    self.assertFalse(
        mod_info.is_suite_in_compatibility_suites('vts', lazy_multi)
    )
    self.assertFalse(
        mod_info.is_suite_in_compatibility_suites('cts', 'invalid_string')
    )
    self.assertFalse(
        mod_info.is_suite_in_compatibility_suites('cts', None)
    )

  def test_sqlite_dict_with_lazy_json_dict(self):
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE modules (key TEXT PRIMARY KEY, value TEXT)')
    conn.execute('CREATE TABLE path_modules (key TEXT PRIMARY KEY, value TEXT)')

    mod1_data = {
        constants.MODULE_NAME: 'TestModule1',
        constants.MODULE_COMPATIBILITY_SUITES: ['ravenwood-tests'],
        constants.MODULE_PATH: ['path/to/mod1'],
    }
    mod2_data = {
        constants.MODULE_NAME: 'TestModule2',
        constants.MODULE_COMPATIBILITY_SUITES: ['robolectric-tests'],
        constants.MODULE_PATH: ['path/to/mod2'],
    }
    conn.execute(
        'INSERT INTO modules VALUES (?, ?)',
        ('TestModule1', json.dumps(mod1_data)),
    )
    conn.execute(
        'INSERT INTO modules VALUES (?, ?)',
        ('TestModule2', json.dumps(mod2_data)),
    )
    conn.execute(
        'INSERT INTO path_modules VALUES (?, ?)',
        ('path/to/mod1', json.dumps([mod1_data])),
    )

    modules_sqlite = module_info.SqliteDict(conn, 'modules')
    path_modules_sqlite = module_info.SqliteDict(conn, 'path_modules')

    self.assertEqual(len(modules_sqlite), 2)
    self.assertIn('TestModule1', modules_sqlite)
    self.assertIn('TestModule2', modules_sqlite)

    val1 = modules_sqlite['TestModule1']
    self.assertIsInstance(val1, module_info.LazyJsonDict)
    self.assertEqual(val1[constants.MODULE_NAME], 'TestModule1')

    items = dict(modules_sqlite.items())
    self.assertIn('TestModule1', items)
    self.assertIn('TestModule2', items)
    self.assertIsInstance(items['TestModule1'], module_info.LazyJsonDict)

    values = list(modules_sqlite.values())
    self.assertEqual(len(values), 2)
    self.assertTrue(all(isinstance(v, module_info.LazyJsonDict) for v in values))

    path_val = path_modules_sqlite['path/to/mod1']
    self.assertIsInstance(path_val, module_info.LazyJsonDict)
    self.assertEqual(len(path_val), 1)
    self.assertEqual(list(path_val)[0][constants.MODULE_NAME], 'TestModule1')


if __name__ == '__main__':
  unittest.main()
