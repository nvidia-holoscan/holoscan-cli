# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# holohub_configure_deb(NAME <name> DESCRIPTION <summary> VERSION <version>
#                       VENDOR <vendor> CONTACT <contact> DEPENDS <depends>
#                       [LICENSE_ID <spdx-id>] [SECTION <section>] [PRIORITY <priority>]
#                       [RECOMMENDS <depends>] [SUGGESTS <depends>]
#                       [EXPORT_NAME <export>] [COMPONENTS <component>...])
#
# Configures CPack to build one package for a project, as a DEB by default or a TGZ
# with `cpack -G TGZ`. It sets the package metadata and Debian control fields, installs
# the CMake package config for EXPORT_NAME, packages only COMPONENTS when given, adds
# preinst/postinst scripts found next to the calling CMakeLists.txt, and installs a
# machine-readable (DEP-5) copyright file to share/doc/<package>/copyright.
#
# The copyright file holds the text of LICENSE, LICENSE.txt, or LICENSE.md at
# PROJECT_SOURCE_DIR, with VENDOR as the copyright holder. Its License short name is
# LICENSE_ID when given; otherwise Apache-2.0 when the text is the Apache License 2.0,
# and <NAME>-license for any other text. A project under another license replaces its
# root LICENSE and passes the SPDX identifier, for example `LICENSE_ID MIT`. For
# Apache-2.0, the file quotes the short Apache notice and refers to
# /usr/share/common-licenses/Apache-2.0 instead of copying the text, as Debian policy
# 12.5 asks.
function(holohub_configure_deb)
  # parse args
  set(options)
  set(requiredArgs NAME DESCRIPTION VERSION VENDOR CONTACT DEPENDS)
  list(APPEND oneValueArgs ${requiredArgs} LICENSE_ID SECTION PRIORITY RECOMMENDS SUGGESTS
    EXPORT_NAME)
  set(multiValueArgs COMPONENTS)
  # PARSE_ARGV keeps a value that contains a semicolon, such as a vendor name, whole.
  cmake_parse_arguments(PARSE_ARGV 0 ARG "${options}" "${oneValueArgs}" "${multiValueArgs}")

  # validate required args
  set(missingArgs "")
  foreach(arg ${requiredArgs})
    if(NOT ARG_${arg})
      list(APPEND missingArgs ${arg})
    endif()
  endforeach()
  if(missingArgs)
    message(FATAL_ERROR "Missing required arguments: ${missingArgs}")
  endif()

  if(NOT ARG_SECTION)
   set(ARG_SECTION "devel")
  endif()
  if(NOT ARG_PRIORITY)
    set(ARG_PRIORITY "optional")
  endif()

  # set configurable properties
  set(CPACK_PACKAGE_NAME "${ARG_NAME}")
  set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "${ARG_DESCRIPTION}")
  set(CPACK_PACKAGE_VERSION "${ARG_VERSION}")
  set(CPACK_PACKAGE_VENDOR "${ARG_VENDOR}")
  set(CPACK_PACKAGE_CONTACT "${ARG_CONTACT}")
  set(CPACK_DEBIAN_PACKAGE_DEPENDS "${ARG_DEPENDS}")
  set(CPACK_DEBIAN_PACKAGE_RECOMMENDS "${ARG_RECOMMENDS}")
  set(CPACK_DEBIAN_PACKAGE_SUGGESTS "${ARG_SUGGESTS}")
  set(CPACK_DEBIAN_PACKAGE_SECTION "${ARG_SECTION}")
  set(CPACK_DEBIAN_PACKAGE_PRIORITY "${ARG_PRIORITY}")

  if(ARG_EXPORT_NAME)
    set(config_install_dir "lib/cmake/${ARG_NAME}")
    set(export_component ${ARG_NAME}-cmake)
    # Install export files
    install(
      EXPORT ${ARG_EXPORT_NAME}
      DESTINATION ${config_install_dir}
      NAMESPACE holoscan::
      COMPONENT ${export_component}
    )
    # Generate the config files that include the exports
    include(CMakePackageConfigHelpers)
    configure_package_config_file("${CMAKE_CURRENT_FUNCTION_LIST_DIR}/Config.cmake.in"
      "${CMAKE_CURRENT_BINARY_DIR}/${ARG_NAME}Config.cmake"
      INSTALL_DESTINATION ${config_install_dir}
      NO_SET_AND_CHECK_MACRO
    )
    write_basic_package_version_file(
      "${CMAKE_CURRENT_BINARY_DIR}/${ARG_NAME}ConfigVersion.cmake"
      VERSION "${ARG_VERSION}"
      COMPATIBILITY AnyNewerVersion
    )
    # Install the config files
    install(FILES
      ${CMAKE_CURRENT_BINARY_DIR}/${ARG_NAME}Config.cmake
      ${CMAKE_CURRENT_BINARY_DIR}/${ARG_NAME}ConfigVersion.cmake
      DESTINATION ${config_install_dir}
      COMPONENT ${export_component}
    )
  endif()

  # Debian policy 12.5 requires /usr/share/doc/<package>/copyright. Generate a
  # machine-readable (DEP-5) one from the project's LICENSE.
  foreach(name IN ITEMS LICENSE LICENSE.txt LICENSE.md)
    if(EXISTS "${PROJECT_SOURCE_DIR}/${name}")
      set(license_file "${PROJECT_SOURCE_DIR}/${name}")
      break()
    endif()
  endforeach()
  if(NOT license_file)
    message(FATAL_ERROR "Expected LICENSE, LICENSE.txt, or LICENSE.md in ${PROJECT_SOURCE_DIR}")
  endif()
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${license_file}")

  # License text as a DEP-5 continuation: each line indented, blank lines as " .".
  file(READ "${license_file}" license_text)
  string(REGEX REPLACE "[ \t\r]+\n" "\n" license_text "${license_text}")
  string(REGEX REPLACE "^\n+" "" license_text "${license_text}")
  string(REGEX REPLACE "[ \t\r\n]+$" "" license_text "${license_text}")
  # DEP-5 accepts a non-SPDX short name because the full text follows.
  if(ARG_LICENSE_ID)
    set(license_id "${ARG_LICENSE_ID}")
  elseif(license_text MATCHES "^[ \t]*Apache License\n[ \t]*Version 2\\.0[,\n]")
    set(license_id Apache-2.0)
  else()
    set(license_id ${ARG_NAME}-license)
  endif()
  if(license_id STREQUAL "Apache-2.0")
    set(license_text [=[
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.

On Debian systems, the full text of the Apache License, Version 2.0
can be found in /usr/share/common-licenses/Apache-2.0.]=])
  endif()
  string(REPLACE "\n\n" "\n.\n" license_text "${license_text}")
  string(REPLACE "\n\n" "\n.\n" license_text "${license_text}")
  string(REPLACE "\n" "\n " license_text "${license_text}")
  set(source_field "")
  if(PROJECT_HOMEPAGE_URL)
    set(source_field "\nSource: ${PROJECT_HOMEPAGE_URL}")
  endif()
  set(copyright_file "${CMAKE_BINARY_DIR}/pkg/${ARG_NAME}/copyright")
  configure_file("${CMAKE_CURRENT_FUNCTION_LIST_DIR}/copyright.in" "${copyright_file}" @ONLY)
  # The doc directory is named after the Debian package.
  if(CPACK_DEBIAN_PACKAGE_NAME)
    set(doc_name "${CPACK_DEBIAN_PACKAGE_NAME}")
  else()
    string(TOLOWER "${ARG_NAME}" doc_name)
  endif()
  set(copyright_component ${ARG_NAME}-copyright)
  install(FILES "${copyright_file}" DESTINATION "share/doc/${doc_name}"
    COMPONENT ${copyright_component})

  if(ARG_COMPONENTS)
    # only packages installed components, in a single package
    set(CPACK_DEB_COMPONENT_INSTALL 1)
    set(CPACK_ARCHIVE_COMPONENT_INSTALL 1)
    set(CPACK_COMPONENTS_ALL "${ARG_COMPONENTS}")
    if(export_component)
      list(APPEND CPACK_COMPONENTS_ALL "${export_component}")
    endif()
    list(APPEND CPACK_COMPONENTS_ALL "${copyright_component}")
    set(CPACK_COMPONENTS_GROUPING ALL_COMPONENTS_IN_ONE)
  else()
    # package all installed targets
    set(CPACK_DEB_COMPONENT_INSTALL 0)
    set(CPACK_ARCHIVE_COMPONENT_INSTALL 0)
  endif()

  # standard configurations
  # Holoscan SDK 5 installs under /usr and no longer provides /opt/nvidia/holoscan.
  if(DEFINED holoscan_VERSION AND holoscan_VERSION VERSION_GREATER_EQUAL 5.0)
    set(CPACK_PACKAGING_INSTALL_PREFIX "/usr")
  else()
    set(CPACK_PACKAGING_INSTALL_PREFIX "/opt/nvidia/holoscan")
  endif()
  set(CPACK_STRIP_FILES TRUE)
  set(CPACK_GENERATOR DEB) # default, can be overridden with cpack -G <generator>
  set(CPACK_DEBIAN_FILE_NAME DEB-DEFAULT)
  set(CPACK_ARCHIVE_FILE_NAME "${CPACK_PACKAGE_NAME}_${CPACK_PACKAGE_VERSION}_${CMAKE_SYSTEM_PROCESSOR}")
  # Note: CPACK_ARCHIVE_FILE_NAME above does not work if there is no components:
  # https://gitlab.kitware.com/cmake/cmake/-/issues/20419
  # Fixed in CMake 4.0: https://gitlab.kitware.com/cmake/cmake/-/blob/master/Help/release/4.0.rst

  # generate package specific CPack configs to allow for multi packages
  set(CPACK_OUTPUT_CONFIG_FILE "${CMAKE_BINARY_DIR}/pkg/CPackConfig-${ARG_NAME}.cmake")
  set(CPACK_SOURCE_OUTPUT_CONFIG_FILE "${CMAKE_BINARY_DIR}/pkg/CPackSourceConfig-${ARG_NAME}.cmake")

  # control scripts
  set(control_scripts "")
  foreach(script IN ITEMS preinst postinst)
    set(script_path "${CMAKE_CURRENT_SOURCE_DIR}/${script}")
    if(EXISTS "${script_path}")
      list(APPEND control_scripts "${script_path}")
    endif()
  endforeach()
  set(CPACK_DEBIAN_PACKAGE_CONTROL_EXTRA ${control_scripts})

  # Escape CPACK_* values in the generated CPack config so cpack receives them
  # exactly, including quotes, backslashes, and ${...} in free text.
  set(CPACK_VERBATIM_VARIABLES TRUE)
  include(CPack)
endfunction()
