# SPDX-FileCopyrightText: Copyright (c) {% now 'utc', '%Y' %} {{ cookiecutter.full_name }}{% if cookiecutter.affiliation %} / {{ cookiecutter.affiliation }}{% endif %}. All rights reserved.
# SPDX-License-Identifier: {{ cookiecutter._license }}

# This file is entered via add_holohub_package({{ cookiecutter.module_repo_name }} ...) in
# pkg/CMakeLists.txt, which only fires when PKG_{{ cookiecutter.module_repo_name.replace('-', '_') }} is ON.
include(holohub_configure_deb)

holohub_configure_deb(
    NAME        "{{ cookiecutter.module_repo_name }}"
    DESCRIPTION "${PROJECT_DESCRIPTION}"
    VERSION     "${PROJECT_VERSION}"
    VENDOR      "{% if cookiecutter.affiliation %}{{ cookiecutter.affiliation | replace('\\', '\\\\') | replace('"', '\\"') | replace('$', '\\$') }}{% else %}NVIDIA{% endif %}"
    CONTACT     "{{ cookiecutter.contact_email | replace('\\', '\\\\') | replace('"', '\\"') | replace('$', '\\$') }}"
    # "holoscan" is the Debian alias of holoscan-cuda-13 on SDK 5.0 platforms.
    DEPENDS     "holoscan (>= {{ cookiecutter.holoscan_version }})"
    EXPORT_NAME "holoscan_{{ cookiecutter.module_slug }}_targets"
    LICENSE     "{{ cookiecutter._license }}"
    COPYRIGHT   "{% now 'utc', '%Y' %} {{ cookiecutter.full_name | replace('\\', '\\\\') | replace('"', '\\"') | replace('$', '\\$') }}{% if cookiecutter.affiliation %} / {{ cookiecutter.affiliation | replace('\\', '\\\\') | replace('"', '\\"') | replace('$', '\\$') }}{% endif %}")
