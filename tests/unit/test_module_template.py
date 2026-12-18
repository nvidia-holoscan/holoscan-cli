# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Small contract checks for static files copied into generated Modules."""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "src/holoscan_cli"
TEMPLATE = ROOT / "templates/module"
CMAKE = ROOT / "cmake"


def _load_script(name):
    path = TEMPLATE / f"{{{{cookiecutter.module_repo_name}}}}/.github/workflows/scripts/{name}.py"
    spec = importlib.util.spec_from_file_location(f"generated_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cmake_support_keeps_export_contracts():
    operator = (
        TEMPLATE
        / "{{cookiecutter.module_repo_name}}/operators"
        / "{{cookiecutter.operator_slug}}/CMakeLists.txt"
    ).read_text(encoding="utf-8")
    config = (CMAKE / "Config.cmake.in").read_text(encoding="utf-8")
    deb = (CMAKE / "holohub_configure_deb.cmake").read_text(encoding="utf-8")

    assert "PUBLIC holoscan::core" in operator
    assert "target_link_libraries(holoscan_{{ cookiecutter.module_slug }} INTERFACE" in operator
    assert "find_dependency(holoscan REQUIRED)" in config
    assert 'set(missingArgs "")' in deb


def test_generated_gitutils_handles_untracked_files_and_safe_revisions(monkeypatch):
    gitutils = _load_script("gitutils")
    calls = []

    def git(*args):
        calls.append(args)
        if args[0] == "status":
            return " M tracked.py\0?? new file.py\0R  renamed.py\0old.py\0"
        if args[0] == "rev-parse":
            return f"{args[-1]}-sha"
        return "first.py\nsecond.py"

    monkeypatch.setattr(gitutils, "__git", git)

    assert gitutils.uncommitted_files() == ["tracked.py", "new file.py", "renamed.py"]
    assert gitutils.changed_files_between("base", "head") == ["first.py", "second.py"]
    assert any("--end-of-options" in call for call in calls)
    with pytest.raises(ValueError, match="Invalid Git revision"):
        gitutils.changed_files_between("--unsafe", "head")


def _write_language(path: Path, kind: str, language):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({kind: {"language": language}}), encoding="utf-8")


def test_generated_metadata_check_reports_operator_languages_missing_from_module(tmp_path):
    validator = _load_script("validate_metadata")
    _write_language(tmp_path / "metadata.json", "module", ["C++"])
    _write_language(tmp_path / "operators/a_op/metadata.json", "operator", ["C++", "Python"])
    _write_language(tmp_path / "operators/b_op/metadata.json", "operator", "C++")

    assert validator.find_undeclared_languages(tmp_path) == [
        (Path("operators/a_op/metadata.json"), "Python")
    ]

    _write_language(tmp_path / "metadata.json", "module", ["C++", "Python"])
    assert validator.find_undeclared_languages(tmp_path) == []


def test_generated_metadata_check_reports_module_version_drift(tmp_path):
    validator = _load_script("validate_metadata")
    (tmp_path / "metadata.json").write_text(
        json.dumps({"module": {"version": "1.2.0"}}), encoding="utf-8"
    )
    (tmp_path / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 4.0)\n"
        "project(holoscan_example\n    VERSION 1.2.0\n    LANGUAGES CXX\n)\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "holoscan-example"\nversion = "1.2.0"\n', encoding="utf-8"
    )
    assert validator.find_version_mismatches(tmp_path) == []

    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "holoscan-example"\nversion = "1.1.0"\n', encoding="utf-8"
    )
    assert validator.find_version_mismatches(tmp_path) == [
        ("pyproject.toml [project].version", "1.1.0", "1.2.0")
    ]

    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "holoscan-example"\nversion = "1.2.0"\n', encoding="utf-8"
    )
    (tmp_path / "CMakeLists.txt").write_text(
        'project(holoscan_example VERSION "1.2.0" LANGUAGES CXX)\n', encoding="utf-8"
    )
    assert validator.find_version_mismatches(tmp_path) == []


def test_direct_cookiecutter_use_cannot_pin_an_arbitrary_cli_release():
    defaults = json.loads((TEMPLATE / "cookiecutter.json").read_text(encoding="utf-8"))
    assert defaults["_holoscan_cli_version"] == "0"


@pytest.mark.parametrize(
    "sdk_version,prefix", [("4.6.0", "/opt/nvidia/holoscan"), ("5.0.0", "/usr")]
)
def test_deb_install_prefix_follows_sdk_layout(tmp_path, sdk_version, prefix):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake is required to configure the packaging helper")
    project = tmp_path / "project"
    project.mkdir()
    (project / "LICENSE").write_text("Example license\n", encoding="utf-8")
    (project / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.24)\n"
        "project(example VERSION 1.0.0 LANGUAGES NONE)\n"
        f'set(holoscan_VERSION "{sdk_version}")\n'
        f'list(APPEND CMAKE_MODULE_PATH "{CMAKE.as_posix()}")\n'
        "include(holohub_configure_deb)\n"
        "holohub_configure_deb(NAME example DESCRIPTION Example VERSION 1.0.0 VENDOR NVIDIA\n"
        '  CONTACT "dev@example.com" DEPENDS "holoscan")\n',
        encoding="utf-8",
    )
    build = tmp_path / "build"
    result = subprocess.run(
        [cmake, "-S", str(project), "-B", str(build)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    config = (build / "pkg/CPackConfig-example.cmake").read_text(encoding="utf-8")
    assert f'set(CPACK_PACKAGING_INSTALL_PREFIX "{prefix}")' in config


def test_deb_package_config_keeps_free_text_exact(tmp_path):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake is required to configure the packaging helper")
    # Package text from the Module template, keyed by the CPack variable it sets.
    values = {
        "CPACK_PACKAGE_DESCRIPTION_SUMMARY": 'Reads "in-body" frames from C:\\data with ${HOME}',
        "CPACK_PACKAGE_VENDOR": 'R&D "Lab"; Research',
        "CPACK_PACKAGE_CONTACT": '"Doe, Jane" <jane@example.com>',
    }
    # Quote each value the way the Module template renders it.
    description, vendor, contact = (
        '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'
        for value in values.values()
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "LICENSE").write_text("Example license\n", encoding="utf-8")
    (project / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.24)\n"
        "project(example VERSION 1.0.0 LANGUAGES NONE)\n"
        f'list(APPEND CMAKE_MODULE_PATH "{CMAKE.as_posix()}")\n'
        "include(holohub_configure_deb)\n"
        f"holohub_configure_deb(NAME example DESCRIPTION {description} VERSION 1.0.0\n"
        f'  VENDOR {vendor} CONTACT {contact} DEPENDS "holoscan")\n',
        encoding="utf-8",
    )
    build = tmp_path / "build"
    result = subprocess.run(
        [cmake, "-S", str(project), "-B", str(build)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr

    # cpack reads the generated config; read it the same way and write each value back.
    script = tmp_path / "read_config.cmake"
    script.write_text(
        f'include("{(build / "pkg/CPackConfig-example.cmake").as_posix()}")\n'
        + "".join(f'file(WRITE "${{OUT}}/{name}" "${{{name}}}")\n' for name in values),
        encoding="utf-8",
    )
    result = subprocess.run(
        [cmake, f"-DOUT={tmp_path}", "-P", str(script)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for name, value in values.items():
        assert (tmp_path / name).read_text(encoding="utf-8") == value, name


@pytest.mark.parametrize(
    ("components", "license_arg", "license_id"),
    [(False, "", "Example-license"), (True, " LICENSE_ID MIT", "MIT")],
)
def test_deb_and_tgz_install_dep5_copyright(tmp_path, components, license_arg, license_id):
    cmake, cpack = shutil.which("cmake"), shutil.which("cpack")
    if not (cmake and cpack and shutil.which("dpkg-deb")):
        pytest.skip("CMake, CPack, and dpkg-deb are required to build the package")
    project = tmp_path / "project"
    project.mkdir()
    (project / "LICENSE").write_text(
        "\n   Example License  \r\n\r\nFirst; term\n\n\n  Indented @VAR@ ${HOME}\n\n",
        encoding="utf-8",
    )
    (project / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.24)\n"
        "project(example VERSION 1.0.0 LANGUAGES NONE HOMEPAGE_URL https://example.com/src)\n"
        'set(holoscan_VERSION "5.0.0")\n'
        f'list(APPEND CMAKE_MODULE_PATH "{CMAKE.as_posix()}")\n'
        "install(FILES LICENSE DESTINATION share/example COMPONENT example)\n"
        "include(holohub_configure_deb)\n"
        'holohub_configure_deb(NAME Example DESCRIPTION Example VERSION 1.0.0 VENDOR "Jane Doe"\n'
        f'  CONTACT "dev@example.com" DEPENDS "holoscan"{license_arg}'
        f'{" COMPONENTS example" if components else ""})\n',
        encoding="utf-8",
    )
    build = tmp_path / "build"
    config = build / "pkg/CPackConfig-Example.cmake"
    for args in (
        [cmake, "-S", str(project), "-B", str(build)],
        [cpack, "--config", str(config), "-B", str(build), "-G", "DEB;TGZ"],
    ):
        result = subprocess.run(args, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr

    expected = (
        "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
        "Upstream-Name: Example\n"
        "Upstream-Contact: dev@example.com\n"
        "Source: https://example.com/src\n"
        "\n"
        "Files: *\n"
        "Copyright: Jane Doe\n"
        f"License: {license_id}\n"
        "    Example License\n"
        " .\n"
        " First; term\n"
        " .\n"
        " .\n"
        "   Indented @VAR@ ${HOME}\n"
    )
    (deb,) = build.glob("example_*.deb")
    subprocess.run(["dpkg-deb", "-x", str(deb), str(tmp_path / "deb")], check=True)
    assert (tmp_path / "deb/usr/share/example/LICENSE").is_file()
    copyright_file = tmp_path / "deb/usr/share/doc/example/copyright"
    assert copyright_file.read_text(encoding="utf-8") == expected
    (archive,) = build.glob("Example_*.tar.gz")
    shutil.unpack_archive(archive, tmp_path / "tgz", filter="data")
    (copyright_file,) = (tmp_path / "tgz").glob("**/usr/share/doc/example/copyright")
    assert copyright_file.read_text(encoding="utf-8") == expected


def test_deb_copyright_requires_a_license(tmp_path):
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake is required to configure the packaging helper")
    project = tmp_path / "project"
    project.mkdir()
    (project / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.24)\n"
        "project(example VERSION 1.0.0 LANGUAGES NONE)\n"
        f'list(APPEND CMAKE_MODULE_PATH "{CMAKE.as_posix()}")\n'
        "include(holohub_configure_deb)\n"
        "holohub_configure_deb(NAME example DESCRIPTION Example VERSION 1.0.0 VENDOR NVIDIA\n"
        '  CONTACT "dev@example.com" DEPENDS "holoscan")\n',
        encoding="utf-8",
    )
    result = subprocess.run(
        [cmake, "-S", str(project), "-B", str(tmp_path / "build")], capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "Expected LICENSE" in result.stderr
