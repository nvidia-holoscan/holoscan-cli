# SPDX-FileCopyrightText: Copyright (c) {% now 'utc', '%Y' %} {{ cookiecutter.full_name }}{% if cookiecutter.affiliation %} / {{ cookiecutter.affiliation }}{% endif %}. All rights reserved.
# SPDX-License-Identifier: {{ cookiecutter._license }}
{%- if cookiecutter.__pure_python == 'yes' %}

# Stage this operator's Python sources as holoscan_{{ cookiecutter.module_slug }}.operators.{{ cookiecutter.operator_slug }}.
holoscan_{{ cookiecutter.module_slug }}_add_python_operator()
{%- else %}

# The library type follows BUILD_SHARED_LIBS (shared by default). The file name
# carries the Module name so it does not collide with other packages in a shared
# libdir, and the SOVERSION follows the Module's major version.
add_library({{ cookiecutter.operator_slug }} {{ cookiecutter.operator_slug }}.cpp)
add_library(holoscan::{{ cookiecutter.operator_slug }} ALIAS {{ cookiecutter.operator_slug }})
set_target_properties({{ cookiecutter.operator_slug }} PROPERTIES
    OUTPUT_NAME holoscan_{{ cookiecutter.module_slug }}_{{ cookiecutter.operator_slug }}
    VERSION ${PROJECT_VERSION}
    SOVERSION ${PROJECT_VERSION_MAJOR}
    INSTALL_RPATH "\$ORIGIN")

target_include_directories({{ cookiecutter.operator_slug }} PUBLIC
    $<BUILD_INTERFACE:${PROJECT_SOURCE_DIR}/operators>
    $<INSTALL_INTERFACE:include>)

target_link_libraries({{ cookiecutter.operator_slug }} PUBLIC holoscan::core)
target_link_libraries(holoscan_{{ cookiecutter.module_slug }} INTERFACE
    holoscan::{{ cookiecutter.operator_slug }})

install(FILES {{ cookiecutter.operator_slug }}.hpp DESTINATION include/{{ cookiecutter.operator_slug }})

# Add the operator to an export set. The package layer installs the set and
# generates the CMake config — see holohub_configure_deb(... EXPORT_NAME ...) in
# pkg/{{ cookiecutter.module_repo_name }}/CMakeLists.txt — so downstream projects
# can find_package({{ cookiecutter.module_repo_name }}) and link
# holoscan::{{ cookiecutter.operator_slug }}.
install(TARGETS {{ cookiecutter.operator_slug }}
    EXPORT holoscan_{{ cookiecutter.module_slug }}_targets)
{%- endif %}
