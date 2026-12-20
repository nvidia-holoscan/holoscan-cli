# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Focused coverage for standalone Module creation."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from holoscan_cli.commands import create


def _args(**overrides) -> argparse.Namespace:
    values = {
        "project": "My Mod",
        "template": None,
        "language": "cpp",
        "dryrun": True,
        "directory": None,
        "context": None,
        "interactive": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _validate_generated_metadata(project: Path) -> None:
    script = project / ".github/workflows/scripts/validate_metadata.py"
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture()
def cli(tmp_path):
    return SimpleNamespace(HOLOHUB_ROOT=tmp_path, script_name="holoscan")


@pytest.fixture(autouse=True)
def installed_version(monkeypatch):
    if create.__version__ == create.LOCAL_SOURCE_VERSION:
        monkeypatch.setattr(create, "__version__", "5.0.0a9")


def _write_template(root: Path, relative: str, *, module: bool) -> Path:
    template = root / relative
    template.mkdir(parents=True)
    context = {"project_name": "Example", "project_slug": "example"}
    if module:
        context.update(
            module_slug="{{ cookiecutter.project_slug }}",
            module_repo_name="holoscan-{{ cookiecutter.module_slug }}",
        )
    (template / "cookiecutter.json").write_text(json.dumps(context), encoding="utf-8")
    return template


def test_direct_create_uses_packaged_template_inside_a_source_project(
    cli, tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)

    create.handle_create(cli, _args())
    output = capsys.readouterr().out
    assert "Template: packaged Module template" in output
    assert f"Directory: {tmp_path / 'holoscan-my-mod'}" in output

    _write_template(tmp_path, "applications/template", module=False)
    create.handle_create(cli, _args())
    output = capsys.readouterr().out
    assert "Template: packaged Module template" in output
    assert f"Directory: {tmp_path / 'holoscan-my-mod'}" in output
    assert "applications/CMakeLists.txt" not in output


def test_wrapper_default_selects_application_template(cli, tmp_path, monkeypatch, capsys):
    application_template = _write_template(tmp_path, "applications/template", module=False)
    (tmp_path / "applications/CMakeLists.txt").write_text(
        "add_holohub_application(other)\n", encoding="utf-8"
    )
    monkeypatch.setenv(create.CREATE_TEMPLATE_ENV, "applications/template")

    create.handle_create(cli, _args())

    output = capsys.readouterr().out
    assert f"Template: {application_template}" in output
    assert f"Directory: {tmp_path / 'applications/my_mod'}" in output
    assert "    add_holohub_application(my_mod)\n" in output


def test_explicit_template_beats_the_wrapper_default(cli, tmp_path, monkeypatch, capsys):
    _write_template(tmp_path, "applications/template", module=False)
    selected = _write_template(tmp_path, "custom/module", module=True)
    monkeypatch.setenv(create.CREATE_TEMPLATE_ENV, "applications/template")

    create.handle_create(
        cli,
        _args(template="custom/module", directory=tmp_path / "output"),
    )

    output = capsys.readouterr().out
    assert f"Template: {selected}" in output
    assert f"Directory: {tmp_path / 'output/holoscan-my-mod'}" in output


def test_create_rejects_an_unsafe_destination_name(cli, tmp_path, capsys):
    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(directory=tmp_path / "output", context=["module_repo_name=../escaped"]),
        )

    assert "one directory name" in capsys.readouterr().err
    assert not (tmp_path / "escaped").exists()


def test_custom_module_template_gets_packaged_cmake(cli, tmp_path, monkeypatch):
    template = _write_template(tmp_path, "custom/module", module=True)
    output = tmp_path / "output"
    destination = output / "holoscan-my-mod"
    git_config = destination / ".git/config"
    git_config.parent.mkdir(parents=True)
    git_config.write_text("keep\n", encoding="utf-8")

    def generate(_cli, _template, **kwargs):
        project = kwargs["output_dir"] / destination.name
        (project / "cmake").mkdir(parents=True)
        (project / "cmake/custom.cmake").write_text("# custom\n", encoding="utf-8")
        return str(project)

    monkeypatch.setattr(create, "_run_cookiecutter", generate)
    monkeypatch.setattr(create, "validate_generated_metadata", lambda *_args: None)

    create.handle_create(
        cli,
        _args(template=str(template), dryrun=False, directory=output),
    )

    assert git_config.read_text(encoding="utf-8") == "keep\n"
    assert (destination / "cmake/custom.cmake").is_file()
    assert (destination / "cmake/HoloHubConfigHelpers.cmake").is_file()


def test_create_never_overwrites_an_existing_project(cli, tmp_path, monkeypatch):
    destination = tmp_path / "output/holoscan-my-mod"
    destination.mkdir(parents=True)
    marker = destination / "keep.txt"
    marker.write_text("keep\n", encoding="utf-8")
    monkeypatch.setattr(
        create,
        "_run_cookiecutter",
        lambda *_args, **_kwargs: pytest.fail("generation must not start"),
    )

    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(dryrun=False, directory=destination.parent))

    assert marker.read_text(encoding="utf-8") == "keep\n"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is required")
def test_initialize_module_git_only_initializes_standalone_directory(tmp_path):
    standalone = tmp_path / "standalone"
    standalone.mkdir()
    assert create._initialize_module_git(standalone)
    assert (standalone / ".git").is_dir()

    repository = tmp_path / "repository"
    repository.mkdir()
    subprocess.run(
        ["git", "init", "."],
        cwd=repository,
        check=True,
        capture_output=True,
    )
    nested = repository / "packages/module"
    nested.mkdir(parents=True)

    assert not create._initialize_module_git(nested)
    assert not (nested / ".git").exists()


def test_missing_cookiecutter_points_to_the_create_extra(cli, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        create.importlib,
        "import_module",
        lambda _name: (_ for _ in ()).throw(ImportError),
    )

    with pytest.raises(SystemExit):
        create._run_cookiecutter(
            cli,
            tmp_path,
            interactive=False,
            context={},
            output_dir=tmp_path,
        )

    assert "pip install 'holoscan-cli[create]'" in capsys.readouterr().err


def test_custom_module_template_rejects_multiple_languages(cli, tmp_path, capsys):
    _write_template(tmp_path, "modules/template", module=True)

    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(
                template="modules/template",
                language=["cpp", "python"],
                directory=tmp_path / "output",
            ),
        )

    assert "custom templates take one language" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (["cpp"], "cpp"),
        (["cpp", "python"], "cpp,python"),
        (["python,cpp", "cpp"], "cpp,python"),
        (["python"], "python"),
        ("python", "python"),
    ],
)
def test_packaged_template_receives_normalized_languages(cli, tmp_path, capsys, language, expected):
    create.handle_create(cli, _args(language=language, directory=tmp_path / "output"))

    assert f"  language: {expected}\n" in capsys.readouterr().out


@pytest.mark.parametrize("language", [["rust"], [","]])
def test_create_rejects_unknown_languages(cli, tmp_path, capsys, language):
    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(language=language, directory=tmp_path / "output"))

    assert "--language" in capsys.readouterr().err


@pytest.mark.parametrize("key", ["__python_bindings", "__pure_python"])
def test_create_manages_the_language_context(cli, tmp_path, capsys, key):
    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(context=[f"{key}=yes"], directory=tmp_path / "output"),
        )

    assert f"'{key}' is managed by holoscan create" in capsys.readouterr().err


def test_custom_module_template_allows_python_language(cli, tmp_path, capsys):
    selected = _write_template(tmp_path, "modules/template", module=True)

    create.handle_create(
        cli,
        _args(template="modules/template", language="python", directory=tmp_path / "output"),
    )

    assert f"Template: {selected}" in capsys.readouterr().out


def test_packaged_template_generates_python_bindings_for_cpp_python(cli, tmp_path, monkeypatch):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    create.handle_create(
        cli,
        _args(dryrun=False, language=["cpp", "python"], directory=tmp_path / "output"),
    )

    project = tmp_path / "output/holoscan-my-mod"
    extension = (project / "python/_my_mod.cpp").read_text(encoding="utf-8")
    python_cmake = (project / "python/CMakeLists.txt").read_text(encoding="utf-8")
    root_cmake = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    tests_cmake = (project / "tests/CMakeLists.txt").read_text(encoding="utf-8")
    pyproject = (project / "pyproject.toml").read_text(encoding="utf-8")
    proxies = (project / "python/holoscan_my_mod/operators/__init__.py").read_text(encoding="utf-8")

    for generated in (
        "python/holoscan_my_mod/__init__.py",
        "python/holoscan_my_mod/py.typed",
        "tests/python/CMakeLists.txt",
        "tests/python/test_my_mod.py",
        "applications/my_mod_pipeline/python/my_mod_pipeline.py",
    ):
        assert (project / generated).is_file(), generated
    assert (
        "HOLOSCAN_REGISTER_OPERATOR(holoscan::my_mod::MyModOp,\n"
        '                           "holoscan.my_mod.MyModOp");'
    ) in extension
    assert "NB_MODULE(_my_mod, module)" in extension
    assert "nanobind (https://github.com/wjakob/nanobind)" in (project / "NOTICE").read_text(
        encoding="utf-8"
    )
    assert "nanobind_add_module(my_mod_python NB_STATIC STABLE_ABI" in python_cmake
    assert "set(_component holoscan-my_mod-python_libs)" in python_cmake
    assert (
        "if(BUILD_SHARED_LIBS AND NOT SKBUILD)\n"
        "    # The extension loads the shared operator library from the install libdir.\n"
        "    install(TARGETS my_mod_op\n"
        '        LIBRARY DESTINATION "${CMAKE_INSTALL_LIBDIR}" NAMELINK_SKIP COMPONENT ${_component})\n'
    ) in python_cmake
    assert "EXCLUDE_FROM_ALL" not in python_cmake
    assert (
        "if(NOT SKBUILD)\n"
        '    set(HOLOSCAN_PYTHON_MODULE_ROOT "${_python_root}")\n'
        '    set(HOLOSCAN_PYTHON_INSTALL_DIR "${${_python_install_var}}")\n'
        "    holoscan_install_python_module_metadata(\n"
        "        MODULE my_mod\n"
        '        REQUIRES "holoscan-core-cu13>=5.0.0")\n'
        "endif()"
    ) in python_cmake
    assert 'set(MY_MOD_PYTHON_INSTALL_DIR "." CACHE PATH "" FORCE)' in python_cmake
    assert "set(HOLOSCAN_MY_MOD_BUILD_PYTHON ON\n" in root_cmake
    assert "option(HOLOSCAN_MY_MOD_BUILD_PYTHON" not in root_cmake
    assert 'option(HOLOSCAN_MY_MOD_BUILD_CPP "Build C++ applications" ON)' in root_cmake
    assert "if(HOLOSCAN_MY_MOD_BUILD_CPP)\n    add_subdirectory(cpp)\nendif()" in (
        project / "applications/my_mod_pipeline/CMakeLists.txt"
    ).read_text(encoding="utf-8")
    assert "if(PROJECT_IS_TOP_LEVEL AND NOT PKG_holoscan_my_mod)" in root_cmake
    assert root_cmake.index("find_package(Python 3.12") < root_cmake.index(
        "add_subdirectory(tests)"
    )
    assert "find_package(Python" not in python_cmake
    assert "GIT_TAG db4827f06f6f1680e5d4004c95fc8d69299dba8b" in python_cmake
    assert "if(HOLOSCAN_MY_MOD_BUILD_PYTHON)\n    add_subdirectory(python)" in tests_cmake
    assert '_registry_prefix = "holoscan.my_mod."' in proxies
    assert 'requires-python = ">=3.12"' in pyproject
    assert '"pytest",' in pyproject
    assert 'target-version = "py312"' in pyproject
    pyproject_data = tomllib.loads(pyproject)
    assert pyproject_data["build-system"] == {
        "requires": ["scikit-build-core~=1.0.3"],
        "build-backend": "scikit_build_core.build",
    }
    assert pyproject_data["project"]["name"] == "holoscan-my-mod"
    assert pyproject_data["project"]["dependencies"] == ["holoscan-core-cu13>=5.0.0"]
    assert pyproject_data["project"]["entry-points"] == {
        "holoscan.modules": {"my_mod": "holoscan_my_mod"}
    }
    skbuild = pyproject_data["tool"]["scikit-build"]
    assert skbuild["install"]["components"] == ["holoscan-my_mod-python_libs"]
    assert skbuild["cmake"]["define"] == {
        "BUILD_ALL": "OFF",
        "OP_my_mod_op": "ON",
        "MY_MOD_BUILD_TESTING": "OFF",
        "HOLOSCAN_MY_MOD_BUILD_PYTHON": "ON",
        "BUILD_SHARED_LIBS": "OFF",
    }
    agents_py = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "holoscan package holoscan-my-mod --pkg-generator WHEEL" in agents_py
    assert "wheel packaging" not in agents_py
    assert "uv run --only-group dev" in agents_py
    readme_py = (project / "README.md").read_text(encoding="utf-8")
    developer_py = (project / "DEVELOPER.md").read_text(encoding="utf-8")
    assert "uv run --only-group dev holoscan run my_mod_pipeline --language cpp" in readme_py
    assert "uv run --only-group dev holoscan test" in developer_py
    assert "uv sync --only-group dev" in developer_py
    module = json.loads((project / "metadata.json").read_text(encoding="utf-8"))["module"]
    assert module["language"] == ["C++", "Python"]
    operator = json.loads(
        (project / "operators/my_mod_op/metadata.json").read_text(encoding="utf-8")
    )["operator"]
    assert operator["language"] == ["C++", "Python"]
    assert module["namespace"] == {"cpp": "holoscan::my_mod", "python": "holoscan.my_mod"}
    _validate_generated_metadata(project)
    apps = {
        lang: json.loads(
            (project / f"applications/my_mod_pipeline/{lang}/metadata.json").read_text(
                encoding="utf-8"
            )
        )["application"]
        for lang in ("cpp", "python")
    }
    assert apps["cpp"]["language"] == ["C++"]
    assert list(apps["cpp"]["modes"]) == ["default"]
    assert apps["python"]["name"] == apps["cpp"]["name"] == "my_mod_pipeline"
    assert apps["python"]["language"] == ["Python"]
    assert apps["python"]["modes"]["default"]["run"]["command"] == (
        "python3 <holohub_app_source>/my_mod_pipeline.py"
    )
    developer = (project / "DEVELOPER.md").read_text(encoding="utf-8")
    assert "├── python/" in developer
    assert "│       └── python/" in developer
    assert "    └── python/" in developer
    assert "PYTHONPATH=build/python/lib:$PYTHONPATH python3" in developer
    assert "C++ unit tests and the `tests/python` pytest suite" in developer


def test_packaged_template_generates_a_pure_python_module(cli, tmp_path, monkeypatch, capsys):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    create.handle_create(cli, _args(dryrun=False, language="python", directory=tmp_path / "output"))

    project = tmp_path / "output/holoscan-my-mod"
    out = capsys.readouterr().out
    assert f"Implement your operator in {project}/operators/" in out
    for removed in (
        ".clang-format",
        "pkg",
        "operators/my_mod_op/my_mod_op.cpp",
        "operators/my_mod_op/my_mod_op.hpp",
        "applications/my_mod_pipeline/cpp",
        "python/_my_mod.cpp",
        "python/holoscan_my_mod/operators",
        "tests/cpp",
    ):
        assert not (project / removed).exists(), removed
    assert not list(project.rglob("*.[ch]pp"))

    operator = (project / "operators/my_mod_op/my_mod_op.py").read_text(encoding="utf-8")
    assert "class MyModOp(hs.Operator):" in operator
    assert 'inp = hs.Input("in", hs.payload.uint32)' in operator
    assert "def compute(self, context: hs.ExecutionContext) -> None:" in operator
    operators = (project / "operators/__init__.py").read_text(encoding="utf-8")
    assert "pkgutil.iter_modules(__path__)" in operators
    assert "if TYPE_CHECKING:" in operators
    assert "from .my_mod_op import MyModOp as MyModOp" in operators
    assert "registry" not in operators
    operators_cmake = (project / "operators/CMakeLists.txt").read_text(encoding="utf-8")
    assert "add_holohub_operator(my_mod_op)" in operators_cmake
    operator_cmake = (project / "operators/my_mod_op/CMakeLists.txt").read_text(encoding="utf-8")
    assert "holoscan_my_mod_add_python_operator()" in operator_cmake
    assert "add_library" not in operator_cmake
    operator_package = (project / "operators/my_mod_op/__init__.py").read_text(encoding="utf-8")
    assert "from .my_mod_op import MyModOp" in operator_package
    application = (project / "applications/my_mod_pipeline/python/my_mod_pipeline.py").read_text(
        encoding="utf-8"
    )
    assert 'graph.op(MyModOp, "my_mod_op")' in application
    assert "from holoscan.my_mod.operators import MyModOp" in application
    tests = (project / "tests/python/test_my_mod.py").read_text(encoding="utf-8")
    assert "OperatorTestHarness(MyModOp)" in tests

    root_cmake = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    assert "LANGUAGES NONE" in root_cmake
    assert "return()" not in root_cmake
    assert "add_subdirectory(operators)" in root_cmake
    assert "find_package(holoscan" not in root_cmake
    assert "CMAKE_CXX_STANDARD" not in root_cmake
    assert "find_package(Python 3.12 REQUIRED COMPONENTS Interpreter)" in root_cmake
    python_cmake = (project / "python/CMakeLists.txt").read_text(encoding="utf-8")
    assert "nanobind" not in python_cmake
    assert "holoscan_install_python_module_metadata" not in python_cmake
    assert "[holoscan.modules]\\nmy_mod = holoscan_my_mod\\n" in python_cmake

    pyproject = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["build-system"] == {
        "requires": ["scikit-build-core~=1.0.3"],
        "build-backend": "scikit_build_core.build",
    }
    assert pyproject["project"]["requires-python"] == ">=3.12"
    assert pyproject["project"]["dependencies"] == ["holoscan-core-cu13>=5.0.0"]
    assert pyproject["project"]["entry-points"]["holoscan.modules"] == {"my_mod": "holoscan_my_mod"}
    skbuild = pyproject["tool"]["scikit-build"]
    assert skbuild["wheel"] == {"packages": [], "platlib": False}
    assert skbuild["overrides"] == [{"if": {"state": "editable"}, "build-dir": "build/editable"}]
    assert skbuild["install"] == {"components": ["holoscan-my_mod-python_libs"]}
    assert skbuild["cmake"]["define"] == {
        "BUILD_ALL": "OFF",
        "OP_my_mod_op": "ON",
        "MY_MOD_BUILD_TESTING": "OFF",
    }
    assert "pytest" in pyproject["dependency-groups"]["dev"]
    assert pyproject["tool"]["ruff"]["target-version"] == "py312"

    metadata = json.loads((project / "metadata.json").read_text(encoding="utf-8"))["module"]
    assert metadata["language"] == ["Python"]
    assert metadata["namespace"] == {"python": "holoscan.my_mod"}
    assert metadata["binary_packages"]["wheel"] == "holoscan-my-mod"
    assert "debian" not in metadata["binary_packages"]
    assert metadata["testing"] == {"python": "pytest"}
    operator_metadata = json.loads(
        (project / "operators/my_mod_op/metadata.json").read_text(encoding="utf-8")
    )["operator"]
    assert operator_metadata["language"] == ["Python"]
    app_metadata = json.loads(
        (project / "applications/my_mod_pipeline/python/metadata.json").read_text(encoding="utf-8")
    )["application"]
    assert app_metadata["modes"]["default"]["description"] == "Run the Python my_mod pipeline"
    _validate_generated_metadata(project)

    dockerfile = (project / "Dockerfile").read_text(encoding="utf-8")
    assert "libgtest-dev" not in dockerfile
    assert "clang-format" not in dockerfile
    pre_commit = (project / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert "cpplint" not in pre_commit
    ci = (project / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "clang-format" not in ci
    assert "python -m build --wheel" in ci
    notice = (project / "NOTICE").read_text(encoding="utf-8")
    assert "GoogleTest" not in notice
    assert "nanobind" not in notice
    readme = (project / "README.md").read_text(encoding="utf-8")
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    developer = (project / "DEVELOPER.md").read_text(encoding="utf-8")
    assert "holoscan package holoscan-my-mod --pkg-generator WHEEL" in readme
    assert "holoscan package holoscan-my-mod --pkg-generator WHEEL" in agents
    assert "--pkg-generator DEB" not in readme + agents + developer
    assert "uv run --only-group dev holoscan run my_mod_pipeline" in readme
    assert "--no-build-isolation -Ceditable.rebuild=true -e ." in readme
    assert "my_mod_op.py      # Operator implementation" in developer
    for path in project.rglob("*"):
        if path.is_file() and not {"cmake", "__pycache__"} & set(path.parts):
            text = path.read_text(encoding="utf-8")
            assert "{{" not in text and "{%" not in text, path


@pytest.mark.parametrize("language", ["cpp", "python"])
def test_module_enables_testing_before_adding_applications(cli, tmp_path, monkeypatch, language):
    """CTest finds tests only in directories added after testing is enabled."""
    pytest.importorskip("cookiecutter")
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    create.handle_create(cli, _args(dryrun=False, language=language, directory=tmp_path / "out"))

    root = (tmp_path / "out/holoscan-my-mod/CMakeLists.txt").read_text(encoding="utf-8")

    assert root.index("enable_testing()") < root.index("add_subdirectory(applications)")


@pytest.mark.parametrize(
    ("language", "cpp", "python"),
    [("cpp", True, False), (["cpp", "python"], True, True), ("python", False, True)],
)
def test_module_documents_contribution_and_compatibility_policy(
    cli, tmp_path, monkeypatch, language, cpp, python
):
    pytest.importorskip("cookiecutter")
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    create.handle_create(cli, _args(dryrun=False, language=language, directory=tmp_path / "out"))

    project = tmp_path / "out/holoscan-my-mod"
    contributing = (project / "CONTRIBUTING.md").read_text(encoding="utf-8")
    readme = (project / "README.md").read_text(encoding="utf-8")

    assert contributing.startswith("# Contributing to My Mod\n")
    assert "Apache-2.0 license" in contributing
    assert "[Developer Certificate of Origin](https://developercertificate.org/)" in contributing
    assert "`BREAKING CHANGE:` footer" in contributing
    assert ("#warning" in contributing) is cpp
    assert ("[[deprecated(" in contributing) is cpp
    assert ("DeprecationWarning" in contributing) is python
    assert "{{" not in contributing and "{%" not in contributing
    assert ("## API and ABI compatibility" in readme) is cpp
    assert ("ABI compatibility is not guaranteed" in readme) is cpp
    assert "sdk-user-guide/introduction/api-stability" in readme
    assert "[CONTRIBUTING.md](CONTRIBUTING.md)" in readme
    assert "[CONTRIBUTING.md](CONTRIBUTING.md)" in (project / "AGENTS.md").read_text(
        encoding="utf-8"
    )
    assert "├── CONTRIBUTING.md" in (project / "DEVELOPER.md").read_text(encoding="utf-8")


def test_pure_python_module_stages_its_package_without_an_sdk(cli, tmp_path, monkeypatch):
    """Configure the generated CMake project with only CMake and Python 3.12."""
    pytest.importorskip("cookiecutter")
    cmake = shutil.which("cmake")
    python = sys.executable if sys.version_info >= (3, 12) else shutil.which("python3.12")
    if cmake is None or python is None:
        pytest.skip("CMake and Python 3.12 are required to configure the generated project")
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    create.handle_create(cli, _args(dryrun=False, language="python", directory=tmp_path / "output"))
    project = tmp_path / "output/holoscan-my-mod"
    build = tmp_path / "build"
    prefix = tmp_path / "install"

    def run(*args):
        result = subprocess.run(args, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run(cmake, "-S", str(project), "-B", str(build), f"-DPython_EXECUTABLE={python}")
    run(cmake, "--build", str(build))
    python_lib = build / "python/lib"
    for name in (
        "__init__.py",
        "py.typed",
        "operators/__init__.py",
        "operators/my_mod_op/__init__.py",
        "operators/my_mod_op/my_mod_op.py",
    ):
        assert (python_lib / "holoscan_my_mod" / name).is_file(), name
    assert not (python_lib / "holoscan_my_mod/operators/my_mod_op/metadata.json").exists()
    disabled = tmp_path / "build-disabled"
    run(
        cmake,
        "-S",
        str(project),
        "-B",
        str(disabled),
        f"-DPython_EXECUTABLE={python}",
        "-DOP_my_mod_op=OFF",
    )
    disabled_operators = disabled / "python/lib/holoscan_my_mod/operators"
    assert (disabled_operators / "__init__.py").is_file()
    assert not (disabled_operators / "my_mod_op").exists()
    entry_points = python_lib / "holoscan_my_mod-0.1.0.dist-info/entry_points.txt"
    assert entry_points.read_text(encoding="utf-8") == (
        "[holoscan.modules]\nmy_mod = holoscan_my_mod\n"
    )
    wheel = python_lib / "holoscan_my_mod-0.1.0.dist-info/WHEEL"
    assert "Root-Is-Purelib: true\n" in wheel.read_text(encoding="utf-8")
    tests = run("ctest", "--test-dir", str(build), "-N", "-L", "unit")
    assert "python.my_mod" in tests
    run(cmake, "--install", str(build), "--prefix", str(prefix))
    version = subprocess.check_output(
        [python, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}')"],
        text=True,
    ).strip()
    site = prefix / f"lib/python{version}/site-packages"
    assert (site / "holoscan_my_mod/operators/my_mod_op/my_mod_op.py").is_file()
    assert (site / "holoscan_my_mod-0.1.0.dist-info/entry_points.txt").is_file()
    for name in ("LICENSE", "NOTICE"):
        assert (prefix / "share/doc/holoscan-my-mod" / name).is_file(), name


@pytest.mark.parametrize("holoscan_version", ["4.1.0", "5.0", "latest"])
def test_module_template_rejects_pre_5_0_or_malformed_sdk_versions(
    cli, tmp_path, monkeypatch, capsys, holoscan_version
):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(
                dryrun=False,
                directory=tmp_path / "output",
                context=[f"holoscan_version={holoscan_version}"],
            ),
        )

    assert "Hook script failed" in capsys.readouterr().err
    assert not (tmp_path / "output/holoscan-my-mod").exists()


@pytest.mark.parametrize("project", ["Core", "vision", "Visualization", "inference"])
def test_module_template_rejects_sdk_module_names(cli, tmp_path, monkeypatch, capsys, project):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    with pytest.raises(SystemExit):
        create.handle_create(
            cli, _args(project=project, dryrun=False, directory=tmp_path / "output")
        )

    assert "Hook script failed" in capsys.readouterr().err
    assert not (tmp_path / "output" / f"holoscan-{project.lower()}").exists()


# Characters that need escaping in JSON, TOML, or CMake strings, plus non-ASCII text.
FREE_TEXT = {
    "description": 'Reads "in-body" frames from C:\\data with ${HOME} 🚀',
    "full_name": 'Zoë "Q" O\'Brien',
    "affiliation": 'R&D "Lab" \\ Ca$h',
    "contact_email": '"Doe, Jane" <jane@example.com>',
}


def _create_with_free_text(cli, tmp_path, monkeypatch, **overrides):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    context = [f"{key}={value}" for key, value in FREE_TEXT.items()]
    create.handle_create(
        cli, _args(dryrun=False, directory=tmp_path / "output", context=context, **overrides)
    )
    return tmp_path / "output/holoscan-my-mod"


def test_packaged_template_keeps_free_text_in_metadata_and_pyproject(cli, tmp_path, monkeypatch):
    project = _create_with_free_text(cli, tmp_path, monkeypatch, language=["cpp", "python"])

    authors = [{"name": FREE_TEXT["full_name"], "affiliation": FREE_TEXT["affiliation"]}]
    module = json.loads((project / "metadata.json").read_text(encoding="utf-8"))["module"]
    assert module["description"] == FREE_TEXT["description"]
    assert module["authors"] == authors
    for path, kind in (
        ("operators/my_mod_op/metadata.json", "operator"),
        ("applications/my_mod_pipeline/cpp/metadata.json", "application"),
        ("applications/my_mod_pipeline/python/metadata.json", "application"),
    ):
        metadata = json.loads((project / path).read_text(encoding="utf-8"))[kind]
        assert metadata["authors"] == authors, path
    _validate_generated_metadata(project)

    pyproject = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["description"] == FREE_TEXT["description"]
    assert pyproject["project"]["authors"] == [{"name": FREE_TEXT["full_name"]}]


@pytest.mark.skipif(shutil.which("cmake") is None, reason="cmake is required")
def test_packaged_template_keeps_free_text_in_cmake_strings(cli, tmp_path, monkeypatch):
    project = _create_with_free_text(cli, tmp_path, monkeypatch)

    root = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    deb = (project / "pkg/holoscan-my-mod/CMakeLists.txt").read_text(encoding="utf-8")
    quoted = r'\s+"((?:[^"\\]|\\.)*)"$'
    arguments = {
        "description": re.search(rf"^\s*DESCRIPTION{quoted}", root, re.MULTILINE).group(1),
        "affiliation": re.search(rf"^\s*VENDOR{quoted}", deb, re.MULTILINE).group(1),
        "contact_email": re.search(rf"^\s*CONTACT{quoted}", deb, re.MULTILINE).group(1),
    }
    # Let CMake evaluate each generated quoted argument and write back its value.
    script = tmp_path / "strings.cmake"
    script.write_text(
        "".join(f'file(WRITE "${{OUT}}/{key}" "{value}")\n' for key, value in arguments.items()),
        encoding="utf-8",
    )
    subprocess.run(
        ["cmake", f"-DOUT={tmp_path}", "-P", str(script)], check=True, capture_output=True
    )
    for key in arguments:
        assert (tmp_path / key).read_text(encoding="utf-8") == FREE_TEXT[key], key


@pytest.mark.parametrize("key", list(FREE_TEXT))
def test_module_template_rejects_multiline_free_text(cli, tmp_path, monkeypatch, capfd, key):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(dryrun=False, directory=tmp_path / "output", context=[f"{key}=first\nsecond"]),
        )

    assert f"{key} must be a single line" in capfd.readouterr().err
    assert not (tmp_path / "output/holoscan-my-mod").exists()


def test_packaged_template_creates_a_standalone_module(cli, tmp_path, monkeypatch):
    pytest.importorskip("cookiecutter")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)

    create.handle_create(
        cli,
        _args(language="cpp", dryrun=False, directory=tmp_path / "output"),
    )

    project = tmp_path / "output/holoscan-my-mod"
    requirement = (project / "requirements-cli.txt").read_text(encoding="utf-8")
    pyproject = (project / "pyproject.toml").read_text(encoding="utf-8")
    dockerfile = (project / "Dockerfile").read_text(encoding="utf-8")
    readme = (project / "README.md").read_text(encoding="utf-8")
    app_cmake = (project / "applications/my_mod_pipeline/CMakeLists.txt").read_text(
        encoding="utf-8"
    )
    active_requirements = [
        line for line in requirement.splitlines() if line and not line.startswith("#")
    ]

    operator_source = (project / "operators/my_mod_op/my_mod_op.cpp").read_text(encoding="utf-8")
    operator_header = (project / "operators/my_mod_op/my_mod_op.hpp").read_text(encoding="utf-8")
    application = (project / "applications/my_mod_pipeline/cpp/my_mod_pipeline.cpp").read_text(
        encoding="utf-8"
    )
    root_cmake = (project / "CMakeLists.txt").read_text(encoding="utf-8")
    metadata = json.loads((project / "metadata.json").read_text(encoding="utf-8"))
    deb = (project / "pkg/holoscan-my-mod/CMakeLists.txt").read_text(encoding="utf-8")
    developer = (project / "DEVELOPER.md").read_text(encoding="utf-8")
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    notice = (project / "NOTICE").read_text(encoding="utf-8")

    assert (project / "cmake/HoloHubConfigHelpers.cmake").is_file()
    assert notice.startswith("My Mod\nCopyright (c) ")
    assert "GoogleTest (https://github.com/google/googletest)" in notice
    assert "nanobind" not in notice
    assert "[NOTICE](NOTICE)" in readme
    assert (project / "tests/cpp/test_operators.cpp").is_file()
    for removed in (
        "operators/__init__.py",
        "operators/my_mod_op/__init__.py",
        "operators/my_mod_op/my_mod_op.py",
        "operators/my_mod_op/python",
        "applications/my_mod_pipeline/python",
        "python",
        "tests/python",
        "pytest.ini",
    ):
        assert not (project / removed).exists(), removed
    assert "holoscan::Operator<>" in operator_header
    assert "holoscan::Input<std::uint32_t> in;" in operator_header
    assert "HOLOSCAN_TRY(auto value, in.receive_data());" in operator_source
    assert "holoscan::compile(graph)" in application
    assert "holoscan::run_async(plan)" in application
    assert "cmake_minimum_required(VERSION 4.0)" in root_cmake
    assert "CMAKE_CXX_STANDARD 20" in root_cmake
    assert "find_package(holoscan 5.0.0 REQUIRED CONFIG COMPONENTS core)" in root_cmake
    assert "add_library(holoscan::my_mod ALIAS holoscan_my_mod)" in root_cmake
    assert "EXPORT_NAME my_mod" in root_cmake
    assert "install(TARGETS holoscan_my_mod" in root_cmake
    assert (
        "if(PROJECT_IS_TOP_LEVEL)\n"
        '    option(BUILD_SHARED_LIBS "Build the my_mod operators as shared libraries" ON)\n'
        "elseif(NOT DEFINED BUILD_SHARED_LIBS)\n"
        "    set(BUILD_SHARED_LIBS ON)\n"
    ) in root_cmake
    operator_cmake = (project / "operators/my_mod_op/CMakeLists.txt").read_text(encoding="utf-8")
    assert "add_library(my_mod_op my_mod_op.cpp)" in operator_cmake
    assert "add_library(holoscan::my_mod_op ALIAS my_mod_op)" in operator_cmake
    assert "OUTPUT_NAME holoscan_my_mod_my_mod_op" in operator_cmake
    assert "VERSION ${PROJECT_VERSION}" in operator_cmake
    assert "SOVERSION ${PROJECT_VERSION_MAJOR}" in operator_cmake
    assert "EXPORT holoscan_my_mod_targets" in operator_cmake
    assert "-DBUILD_SHARED_LIBS=OFF" in developer
    assert "libholoscan_my_mod_my_mod_op.so" in developer
    assert metadata["module"]["language"] == ["C++"]
    operator = json.loads(
        (project / "operators/my_mod_op/metadata.json").read_text(encoding="utf-8")
    )["operator"]
    assert operator["language"] == ["C++"]
    assert metadata["module"]["namespace"] == {"cpp": "holoscan::my_mod"}
    assert metadata["module"]["holoscan_sdk"]["minimum_required_version"] == "5.0.0"
    assert metadata["module"]["support_level"] == "community"
    assert "pypi" not in metadata["module"]["binary_packages"]
    assert metadata["module"]["dependencies"] == []
    _validate_generated_metadata(project)
    assert '"provides_operators": ["FrameCounterOp"]' in developer
    assert "HOLOSCAN_CLI_LOCAL_HOLOSCAN_EXAMPLE_UTILS" in developer
    assert "target_link_libraries(my_mod_op PUBLIC holoscan::frame_counter)" in developer
    assert 'DEPENDS     "holoscan (>= 5.0.0)"' in deb
    assert "scikit-build" not in pyproject
    assert "pybind11" not in dockerfile
    assert "holoscan:v5.0.0-cuda13" in dockerfile
    assert "return in a later release" in readme
    assert "holoscan build my_mod_pipeline" in agents
    assert "holoscan package holoscan-my-mod --pkg-generator DEB" in agents
    assert "[Bumping versions](DEVELOPER.md#bumping-versions)" in agents
    assert "`DEPENDS` in `pkg/holoscan-my-mod/CMakeLists.txt`" in developer
    assert '--docker-opts="--runtime=runc"' in agents
    for text in (
        operator_source,
        operator_header,
        application,
        readme,
        pyproject,
        dockerfile,
        agents,
        notice,
    ):
        assert "{{" not in text and "{%" not in text
    assert active_requirements == [f"holoscan-cli=={create.__version__}"]
    assert "--extra-index-url https://pypi.nvidia.com" in requirement
    assert 'requires-python = ">=3.11"' in pyproject
    assert 'holoscan-cli = { index = "nvidia" }' in pyproject
    assert f"holoscan-cli=={create.__version__}" in pyproject
    assert 'url = "https://pypi.nvidia.com"' in pyproject
    assert "explicit = true" in pyproject
    assert "package = false" in pyproject
    holoscan_config = tomllib.loads(pyproject)["tool"]["holoscan"]
    assert holoscan_config["cuda"] == 13
    assert holoscan_config["base-images"] == {
        "x86_64": "nvcr.io/nvidia/clara-holoscan/holoscan:v5.0.0-cuda13",
        "aarch64": "nvcr.io/nvidia/clara-holoscan/holoscan:v5.0.0-cuda13",
    }
    assert set(holoscan_config) == {"cuda", "base-images"}
    assert "--extra-index-url https://pypi.nvidia.com" in dockerfile
    assert "python3 -m venv .venv" in readme
    assert "uv run holoscan" in readme
    assert "--only-group" not in readme
    assert 'option(HOLOSCAN_MY_MOD_BUILD_CPP "Build C++ applications" ON)' in root_cmake
    assert "HOLOSCAN_MY_MOD_BUILD_PYTHON" not in root_cmake
    assert "if(HOLOSCAN_MY_MOD_BUILD_CPP)\n    add_subdirectory(cpp)\nendif()" in app_cmake
    assert not (project / "holohub").exists()
    assert not (project / "holoscan").exists()

    pre_commit = (project / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert f'additional_dependencies: ["holoscan-cli[create]=={create.__version__}"]' in pre_commit

    # A new scaffold must accept the development-install command before a build exists.
    env = dict(
        os.environ,
        HOLOSCAN_CLI_ROOT=str(project),
        PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"),
    )
    for name in ("HOLOSCAN_CLI_BUILD_LOCAL", "HOLOSCAN_CLI_IN_CONTAINER_CMD"):
        env.pop(name, None)
    preview = subprocess.run(
        [sys.executable, "-m", "holoscan_cli", "install", "--dev", "--dryrun"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "build 'holoscan-my-mod' if its Python build is not ready" in preview.stdout
    assert "holoscan install --dev --local --dryrun" in preview.stdout
    assert not (project / "build").exists()


def test_generated_metadata_check_rejects_an_undeclared_operator_language(
    cli, tmp_path, monkeypatch
):
    pytest.importorskip("cookiecutter")
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    create.handle_create(cli, _args(dryrun=False, directory=tmp_path / "output"))
    project = tmp_path / "output/holoscan-my-mod"
    operator_path = project / "operators/my_mod_op/metadata.json"
    metadata = json.loads(operator_path.read_text(encoding="utf-8"))
    metadata["operator"]["language"] = ["C++", "Python"]
    operator_path.write_text(json.dumps(metadata), encoding="utf-8")

    script = project / ".github/workflows/scripts/validate_metadata.py"
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, check=False
    )

    assert result.returncode == 1
    assert (
        "metadata.json: module.language lacks 'Python', "
        "declared by operators/my_mod_op/metadata.json"
    ) in result.stderr


def test_generated_module_exports_a_linkable_aggregate(cli, tmp_path, monkeypatch):
    """Exercise the generated packaging with a small SDK and operator fixture."""
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake 4 is required for the installed-package smoke test")
    version = subprocess.check_output([cmake, "--version"], text=True).split()[2]
    if int(version.split(".")[0]) < 4:
        pytest.skip("CMake 4 is required for the installed-package smoke test")
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    create.handle_create(cli, _args(dryrun=False, directory=tmp_path / "output"))
    project = tmp_path / "output/holoscan-my-mod"
    operator = project / "operators/my_mod_op"
    (operator / "my_mod_op.hpp").write_text("int module_value();\n", encoding="utf-8")
    (operator / "my_mod_op.cpp").write_text(
        '#include "my_mod_op.hpp"\nint module_value() { return 42; }\n', encoding="utf-8"
    )
    (project / "applications/my_mod_pipeline/cpp/my_mod_pipeline.cpp").write_text(
        "int main() { return 0; }\n", encoding="utf-8"
    )
    with (project / "CMakeLists.txt").open("a", encoding="utf-8") as root:
        root.write(
            '\nif(NOT TARGET holoscan::my_mod)\nmessage(FATAL_ERROR "Missing alias")\nendif()\n'
            "get_target_property(links holoscan_my_mod INTERFACE_LINK_LIBRARIES)\n"
            "if(TARGET holoscan::my_mod_op)\n"
            'if(NOT "holoscan::my_mod_op" IN_LIST links)\n'
            'message(FATAL_ERROR "Enabled operator missing from aggregate")\nendif()\n'
            'elseif(links)\nmessage(FATAL_ERROR "Disabled operator linked")\nendif()\n'
        )
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    (sdk / "holoscanConfig.cmake").write_text(
        "if(NOT TARGET holoscan::core)\n"
        "add_library(holoscan::core INTERFACE IMPORTED)\nendif()\n",
        encoding="utf-8",
    )
    (sdk / "holoscanConfigVersion.cmake").write_text(
        'set(PACKAGE_VERSION "5.0.0")\nset(PACKAGE_VERSION_COMPATIBLE TRUE)\n',
        encoding="utf-8",
    )

    def run(*args):
        result = subprocess.run(args, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr

    run(
        cmake,
        "-S",
        str(project),
        "-B",
        str(tmp_path / "disabled"),
        f"-Dholoscan_DIR={sdk}",
        "-DBUILD_ALL=OFF",
        "-DMY_MOD_BUILD_TESTING=OFF",
    )
    build = tmp_path / "build"
    prefix = tmp_path / "install"
    run(
        cmake,
        "-S",
        str(project),
        "-B",
        str(build),
        f"-Dholoscan_DIR={sdk}",
        "-DBUILD_ALL=OFF",
        "-DPKG_holoscan_my_mod=ON",
        "-DMY_MOD_BUILD_TESTING=OFF",
    )
    # SDK 5 installs under /usr, so the Module's DEB must not use /opt/nvidia/holoscan.
    cpack = (build / "pkg/CPackConfig-holoscan-my-mod.cmake").read_text(encoding="utf-8")
    assert 'set(CPACK_PACKAGING_INSTALL_PREFIX "/usr")' in cpack
    run(cmake, "--build", str(build))
    run(cmake, "--install", str(build), "--prefix", str(prefix))
    for name in ("LICENSE", "NOTICE"):
        assert (prefix / "share/doc/holoscan-my-mod" / name).is_file(), name
    cpack = shutil.which("cpack")
    if cpack and shutil.which("dpkg-deb"):
        run(
            cpack,
            "--config",
            str(build / "pkg/CPackConfig-holoscan-my-mod.cmake"),
            "-B",
            str(build),
        )
        (deb,) = build.glob("holoscan-my-mod_*.deb")
        contents = subprocess.check_output(["dpkg-deb", "-c", str(deb)], text=True)
        for name in ("LICENSE", "NOTICE", "copyright"):
            assert f"./usr/share/doc/holoscan-my-mod/{name}\n" in contents, name
        subprocess.run(["dpkg-deb", "-x", str(deb), str(tmp_path / "deb")], check=True)
        doc = tmp_path / "deb/usr/share/doc/holoscan-my-mod"
        copyright_text = (doc / "copyright").read_text(encoding="utf-8")
        assert copyright_text.startswith(
            "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
        )
        assert "\nFiles: *\n" in copyright_text
        assert copyright_text.endswith(
            "\nLicense: Apache-2.0\n"
            ' Licensed under the Apache License, Version 2.0 (the "License");\n'
            " you may not use this file except in compliance with the License.\n"
            " You may obtain a copy of the License at\n"
            " .\n"
            "     http://www.apache.org/licenses/LICENSE-2.0\n"
            " .\n"
            " Unless required by applicable law or agreed to in writing, software\n"
            ' distributed under the License is distributed on an "AS IS" BASIS,\n'
            " WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.\n"
            " See the License for the specific language governing permissions and\n"
            " limitations under the License.\n"
            " .\n"
            " On Debian systems, the full text of the Apache License, Version 2.0\n"
            " can be found in /usr/share/common-licenses/Apache-2.0.\n"
        )
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    (consumer / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 4.0)\nproject(consumer LANGUAGES CXX)\n"
        "find_package(holoscan-my-mod CONFIG REQUIRED)\n"
        "if(NOT TARGET holoscan::my_mod_op)\n"
        'message(FATAL_ERROR "Missing individual operator target")\nendif()\n'
        "add_executable(consumer main.cpp)\n"
        "target_link_libraries(consumer PRIVATE holoscan::my_mod)\n",
        encoding="utf-8",
    )
    (consumer / "main.cpp").write_text(
        "#include <my_mod_op/my_mod_op.hpp>\nint main() { return module_value() != 42; }\n",
        encoding="utf-8",
    )
    consumer_build = tmp_path / "consumer-build"
    run(
        cmake,
        "-S",
        str(consumer),
        "-B",
        str(consumer_build),
        f"-DCMAKE_PREFIX_PATH={prefix}",
        f"-Dholoscan_DIR={sdk}",
    )
    run(cmake, "--build", str(consumer_build))
    run(str(consumer_build / "consumer"))


def test_parser_leaves_template_and_directory_contextual():
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers()
    create.register_create_parser(
        SimpleNamespace(HOLOHUB_ROOT=Path("/unused"), script_name="holoscan"),
        subparsers,
    )

    args = parser.parse_args(["create", "My Project"])

    assert args.template is None
    assert args.directory is None
    assert args.language is None
    assert parser.parse_args(["create", "My Project", "--language", "cpp", "python"]).language == [
        "cpp",
        "python",
    ]
    with pytest.raises(SystemExit):
        parser.parse_args(["create", "My Project", "--python-bindings"])


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["--language", "cpp", "my-sensor"], ["cpp"]),
        (["my-sensor", "--language", "cpp", "python"], ["cpp", "python"]),
        (["--language", "cpp", "python", "my-sensor"], ["cpp", "python"]),
        (["-i", "False", "--language", "cpp,python", "my-sensor"], ["cpp,python"]),
        (["my-sensor"], None),
    ],
)
def test_create_accepts_project_before_or_after_languages(cli, argv, expected):
    parser = argparse.ArgumentParser()
    create.register_create_parser(cli, parser.add_subparsers())
    args = parser.parse_args(["create", *argv])

    create._take_project_from_languages(args)

    assert args.project == "my-sensor"
    assert args.language == expected


@pytest.mark.parametrize("argv", [["--language", "cpp"], ["--language", "cpp,python"], []])
def test_create_requires_a_project_name(cli, capsys, argv):
    parser = argparse.ArgumentParser()
    create.register_create_parser(cli, parser.add_subparsers())
    args = parser.parse_args(["create", *argv])

    with pytest.raises(SystemExit):
        create.handle_create(cli, args)

    assert "holoscan create needs a project name" in capsys.readouterr().err


def test_create_still_rejects_unknown_language_before_project(cli, tmp_path, capsys):
    with pytest.raises(SystemExit):
        create.handle_create(
            cli,
            _args(project=None, language=["cpp", "rust", "my-sensor"], directory=tmp_path / "o"),
        )

    assert "Unsupported --language 'rust'" in capsys.readouterr().err
