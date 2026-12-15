# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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

# CPack pre-build script registered by holohub_configure_deb(): adds the Debian
# copyright file to the DEB staging tree only.
if(CPACK_GENERATOR STREQUAL "DEB")
  set(staging "${CPACK_TEMPORARY_INSTALL_DIRECTORY}")
  # Component installs grouped into one package stage under this subdirectory.
  if(IS_DIRECTORY "${staging}/ALL_COMPONENTS_IN_ONE")
    string(APPEND staging "/ALL_COMPONENTS_IN_ONE")
  endif()
  # Match the name CPack DEB gives the package.
  if(CPACK_DEBIAN_PACKAGE_NAME)
    set(package "${CPACK_DEBIAN_PACKAGE_NAME}")
  else()
    string(TOLOWER "${CPACK_PACKAGE_NAME}" package)
  endif()
  set(doc "${staging}/usr/share/doc/${package}")
  file(MAKE_DIRECTORY "${doc}")
  file(COPY_FILE "${CPACK_HOLOHUB_COPYRIGHT_FILE}" "${doc}/copyright")
  file(CHMOD "${doc}/copyright" PERMISSIONS OWNER_READ OWNER_WRITE GROUP_READ WORLD_READ)
endif()
