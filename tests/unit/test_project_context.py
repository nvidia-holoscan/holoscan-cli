# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from holoscan_cli.project_context import (
    ProjectContextError,
    activate_project_context,
    discover_project_context,
)


def _module(root: Path, *, full_layout: bool = True, pyproject: str | None = None) -> Path:
    root.mkdir(parents=True)
    metadata = {
        "module": {
            "name": "holoscan-my-sensor",
            "namespace": {"python": "holoscan.my_sensor"},
            "holoscan_sdk": {"minimum_required_version": "4.6.0"},
        }
    }
    (root / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    if full_layout:
        (root / "applications").mkdir()
    return root


def _subprocess_env() -> dict[str, str]:
    source = Path(__file__).resolve().parents[2] / "src"
    environment = {
        name: value for name, value in os.environ.items() if not name.startswith("HOLOSCAN_CLI_")
    }
    environment["PYTHONPATH"] = str(source)
    return environment


def test_module_discovery_and_activation(tmp_path, monkeypatch):
    root = _module(tmp_path / "module")
    (root / "holohub").write_text("#!/bin/sh\n", encoding="utf-8")
    descendant = root / "applications/pipeline/python"
    descendant.mkdir(parents=True)

    context = discover_project_context(cwd=descendant, environ={})

    assert context.root == root
    assert context.module_name == "holoscan-my-sensor"
    assert context.repo_prefix == "holoscan_my_sensor"
    assert context.base_sdk_version == "4.6.0"
    assert context.forward_env == ()

    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.setenv("HOLOSCAN_CLI_DATA_DIR", "/custom/data")
    monkeypatch.delenv("HOLOSCAN_CLI_ROOT", raising=False)
    activate_project_context(context)

    assert os.environ["HOLOSCAN_CLI_ROOT"] == str(root)
    assert os.environ["HOLOSCAN_CLI_BUILD_PARENT_DIR"] == str(root / "build")
    assert os.environ["HOLOSCAN_CLI_DATA_DIR"] == "/custom/data"
    assert os.environ["HOLOSCAN_CLI_REPO_PREFIX"] == "holoscan_my_sensor"
    assert os.environ["HOLOSCAN_CLI_CONTAINER_PREFIX"] == "holoscan-my-sensor"


@pytest.mark.parametrize(
    ("namespace", "expected"),
    [
        ({"python": "holoscan.my_sensor"}, "holoscan_my_sensor"),
        ({"python": "holoscan_my_sensor"}, "holoscan_my_sensor"),
        ({"cpp": "holoscan::my_sensor"}, "my_sensor"),
    ],
)
def test_module_repo_prefix_follows_the_python_namespace(tmp_path, namespace, expected):
    root = _module(tmp_path / "module")
    metadata = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
    metadata["module"]["namespace"] = namespace
    (root / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")

    assert discover_project_context(cwd=root, environ={}).repo_prefix == expected


def test_implicit_discovery_tolerates_malformed_module_metadata(tmp_path):
    root = tmp_path / "module"
    descendant = root / "nested/deep"
    descendant.mkdir(parents=True)
    (root / "metadata.json").write_text("{not json", encoding="utf-8")

    context = discover_project_context(cwd=descendant, environ={})

    assert context.root == root
    assert context.repo_prefix is None
    assert context.base_sdk_version is None
    assert len(context.warnings) == 1
    assert "Invalid project metadata" in context.warnings[0]


def test_source_project_precedes_nested_module(tmp_path):
    source_root = tmp_path / "holohub"
    app = source_root / "applications/example"
    app.mkdir(parents=True)
    (app / "metadata.json").write_text("{}\n", encoding="utf-8")
    module = _module(source_root / "modules/holoscan-my-sensor", full_layout=False)

    assert discover_project_context(cwd=module, environ={}).root == source_root
    assert discover_project_context(explicit_root=module, environ={}).root == module
    nested_app = module / "applications/pipeline/python"
    nested_app.mkdir(parents=True)
    (nested_app / "metadata.json").write_text('{"application": {}}', encoding="utf-8")
    assert discover_project_context(cwd=nested_app, environ={}).root == source_root


def test_root_precedence_and_invalid_environment_fallback(tmp_path):
    module = _module(tmp_path / "module")
    selected = tmp_path / "selected"
    selected.mkdir()

    explicit = discover_project_context(
        cwd=module,
        explicit_root=selected,
        environ={"HOLOSCAN_CLI_ROOT": str(module)},
    )
    environment = discover_project_context(
        cwd=module,
        environ={"HOLOSCAN_CLI_ROOT": str(selected)},
    )
    fallback = discover_project_context(
        cwd=module,
        environ={"HOLOSCAN_CLI_ROOT": str(tmp_path / "missing")},
    )

    assert explicit.root == selected
    assert environment.root == selected
    assert fallback.root == module
    assert fallback.warnings


def test_module_pyproject_resolves_project_contract(tmp_path, monkeypatch, make_sdk_directory):
    root = _module(
        tmp_path / "module",
        pyproject="""
[tool.holoscan]
cuda = 13
ctest-script = "ci/container.ctest"
repo-prefix = "sensor_repo"
container-prefix = "sensor-image"
workspace-name = "sensor_workspace"
forward-env = ["CI"]
docker-build-args = ["--build-arg", "PROJECT_FEATURE=ON"]
docker-run-args = ["--network=host"]
search-paths = ["examples", "./tools/"]

[tool.holoscan.base-images]
x86_64 = "example.test/holoscan:fixed"
""",
    )
    sdk = make_sdk_directory(tmp_path / "sdk/install-x86_64")
    monkeypatch.setattr("holoscan_cli.project_context.platform.machine", lambda: "x86_64")

    context = discover_project_context(cwd=root, environ={"HOLOSCAN_SDK_ROOT": str(sdk)})
    profile = context.profile_environment()

    assert context.base_image == "example.test/holoscan:fixed"
    assert context.sdk_root == sdk.resolve()
    assert context.cuda == "13"
    assert context.ctest_script == "ci/container.ctest"
    assert context.docker_build_args == "--build-arg PROJECT_FEATURE=ON"
    assert context.docker_run_args == "--network=host"
    assert context.forward_env == ("CI",)
    assert context.search_paths == ("examples", "tools")
    assert profile["HOLOSCAN_CLI_SEARCH_PATH"] == "metadata.json,examples,tools"
    assert profile["HOLOSCAN_CLI_DEFAULT_CUDA_VERSION"] == "13"
    assert profile["HOLOSCAN_CLI_CTEST_SCRIPT"] == "ci/container.ctest"
    assert profile["HOLOSCAN_CLI_REPO_PREFIX"] == "sensor_repo"
    assert profile["HOLOSCAN_CLI_CONTAINER_PREFIX"] == "sensor-image"
    assert profile["HOLOSCAN_CLI_WORKSPACE_NAME"] == "sensor_workspace"
    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.setenv("HOLOSCAN_CLI_WORKSPACE_NAME", "custom_workspace")
    activate_project_context(context)
    assert os.environ["HOLOSCAN_CLI_WORKSPACE_NAME"] == "custom_workspace"
    assert {
        "HOLOSCAN_CLI_FORWARD_ENV",
        "HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS",
        "HOLOSCAN_CLI_DEFAULT_DOCKER_RUN_ARGS",
        "HOLOSCAN_CLI_BASE_IMAGE_FORMAT",
        "HOLOSCAN_CLI_DEFAULT_HSDK_DIR",
        "holoscan_ROOT",
    }.isdisjoint(profile)


@pytest.mark.parametrize(
    "sdk_path",
    [
        "module/holoscan-sdk/install-x86_64",
        "holoscan-sdk/install-x86_64",
        "holoscan-sdk/build-x86_64",
    ],
)
def test_module_ignores_sdk_checkouts_near_the_project(
    tmp_path, monkeypatch, make_sdk_directory, sdk_path
):
    root = _module(tmp_path / "module")
    make_sdk_directory(tmp_path / sdk_path, build="build-" in sdk_path)
    monkeypatch.setattr("holoscan_cli.project_context.platform.machine", lambda: "x86_64")

    context = discover_project_context(cwd=root, environ={})

    assert context.sdk_root is None
    assert context.sdk_root_source is None


def test_module_environment_resolves_4x_sdk_build_tree(tmp_path, monkeypatch, make_sdk_directory):
    root = _module(tmp_path / "module")
    sdk_root = tmp_path / "holoscan-sdk"
    build = sdk_root / "public/build-cu13-x86_64"
    (sdk_root / "public").mkdir(parents=True)
    (sdk_root / "public/VERSION").write_text("4.6.0\n", encoding="utf-8")
    make_sdk_directory(build, build=True)
    monkeypatch.setattr("holoscan_cli.project_context.platform.machine", lambda: "x86_64")

    context = discover_project_context(
        cwd=root,
        environ={
            "HOLOSCAN_SDK_ROOT": str(sdk_root),
            "HOLOSCAN_CLI_DEFAULT_CUDA_VERSION": "13",
        },
    )

    assert context.sdk_root == build.resolve()
    assert context.sdk_root_source == "HOLOSCAN_SDK_ROOT"
    assert context.warnings == ()


@pytest.mark.parametrize(
    ("triplet", "resolves"),
    [("aarch64-linux-gnu", True), ("x86_64-linux-gnu", False)],
)
def test_module_environment_checks_debian_libdir_for_target_arch(
    tmp_path, monkeypatch, make_sdk_directory, triplet, resolves
):
    root = _module(tmp_path / "module")
    usr = make_sdk_directory(tmp_path / "usr", libdir=f"lib/{triplet}")
    monkeypatch.setattr("holoscan_cli.project_context.platform.machine", lambda: "x86_64")
    monkeypatch.setattr("holoscan_cli.utils.sdk.get_host_arch", lambda: "x86_64")

    context = discover_project_context(
        cwd=root,
        environ={"HOLOSCAN_SDK_ROOT": str(usr), "HOLOSCAN_CLI_TARGET_ARCH": "aarch64"},
    )

    if resolves:
        assert context.sdk_root == usr.resolve()
        assert context.sdk_root_source == "HOLOSCAN_SDK_ROOT"
    else:
        assert context.sdk_root is None
        assert any("not a valid SDK directory for aarch64" in w for w in context.warnings)


@pytest.mark.parametrize(
    ("pyproject", "error"),
    [
        ("[tool.holoscan]\ncdua = 13\n", "unknown field.*cdua"),
        ("[tool.holoscan]\ncuda = '13'\n", "cuda"),
        ("[tool.holoscan]\nworkspace-name = '../outside'\n", "workspace-name"),
        ("[tool.holoscan]\ncontainer-prefix = 'invalid image'\n", "container-prefix"),
        ("[tool.holoscan]\nctest-script = '../container.ctest'\n", "ctest-script"),
        ("[tool.holoscan]\nforward-env = ['HOME']\n", "forward-env"),
        ("[tool.holoscan]\ndocker-run-args = ['']\n", "docker-run-args"),
        ("[tool.holoscan]\nsearch-paths = 'examples'\n", "search-paths must"),
        ("[tool.holoscan]\nsearch-paths = []\n", "search-paths must"),
        ("[tool.holoscan]\nsearch-paths = ['../examples']\n", "search-paths must"),
        ("[tool.holoscan]\nsearch-paths = ['a,b']\n", "search-paths must"),
        ("[tool.holoscan]\nbase-images = 'x86_64'\n", "base-images must be a table"),
        (
            "[tool.holoscan.base-images]\n"
            "x86_64 = 'invalid image'\n"
            "aarch64 = 'invalid image'\n",
            "base-images",
        ),
    ],
)
def test_module_pyproject_rejects_unsafe_or_unknown_values(tmp_path, pyproject, error):
    root = _module(tmp_path / "module", pyproject=pyproject)

    with pytest.raises(ProjectContextError, match=error):
        discover_project_context(cwd=root, environ={})


def test_module_search_paths_reject_a_symlink_outside_the_module(tmp_path):
    root = _module(tmp_path / "module", pyproject="[tool.holoscan]\nsearch-paths = ['examples']\n")
    (tmp_path / "outside").mkdir()
    (root / "examples").symlink_to(tmp_path / "outside", target_is_directory=True)

    with pytest.raises(ProjectContextError, match="search-paths must stay within"):
        discover_project_context(cwd=root, environ={})


def test_lightweight_import_does_not_load_project_cli(tmp_path):
    script = """
import sys
import holoscan_cli.__main__
import holoscan_cli.commands.registry
import holoscan_cli.utils.holohub
blocked = ('holoscan_cli.cli', 'holoscan_cli.container.core')
assert not any(name in sys.modules for name in blocked)
"""
    environment = _subprocess_env()
    environment["HOLOSCAN_CLI_ROOT"] = str(tmp_path / "missing")

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""


def test_dispatch_activates_module_without_a_runtime_version_gate(tmp_path):
    root = _module(tmp_path / "module")

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "holoscan_cli",
            "--project-root",
            str(root),
            "list",
            "--json",
        ],
        cwd=tmp_path,
        env=_subprocess_env(),
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    projects = json.loads(result.stdout)["projects"]
    module = next(project for project in projects if project["project_type"] == "module")
    assert module["source_folder"] == str(root)


@pytest.mark.parametrize("args", [("list",), ("list", "--json"), ("autocompletion_list",)])
def test_discovery_ignores_unsupported_project_types(tmp_path, args):
    # A checkout's parent directory does not determine its project types.
    root = _source_project(tmp_path / "modules" / "checkout")
    extra = root / "unrelated"
    extra.mkdir()
    (extra / "metadata.json").write_text('{"other": {}}', encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "holoscan_cli", *args],
        cwd=root,
        env={**_subprocess_env(), "HOLOSCAN_CLI_SEARCH_PATH": "."},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "example" in result.stdout
    assert "unrelated" not in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("search_path", ["", "."])
def test_discovery_reports_unknown_type_in_project_directory(tmp_path, search_path):
    root = _source_project(tmp_path)
    path = root / "applications/example/metadata.json"
    path.write_text('{"applications": {}}', encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "holoscan_cli", "list", "--json"],
        cwd=root,
        env={**_subprocess_env(), "HOLOSCAN_CLI_SEARCH_PATH": search_path},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["projects"] == []
    assert f'No valid project object in metadata file "{path}"' in result.stderr


def test_list_uses_search_paths_and_skips_generated_folders(tmp_path):
    root = _module(
        tmp_path / "module",
        pyproject='[tool.holoscan]\nsearch-paths = ["examples"]\n',
    )
    application = json.dumps({"application": {"name": "ex_app"}})
    for folder in (
        "examples/ex_app",
        "operators/ex_op",
        ".venv/lib/placeholder",
        "build/ex_app/examples/ex_app",
    ):
        (root / folder).mkdir(parents=True)
        (root / folder / "metadata.json").write_text(application, encoding="utf-8")
    (root / "build/ex_app/CMakeCache.txt").touch()

    def list_projects(**environment: str) -> list[tuple[str, str]]:
        result = subprocess.run(
            [sys.executable, "-m", "holoscan_cli", "--project-root", str(root), "list", "--json"],
            cwd=tmp_path,
            env={**_subprocess_env(), **environment},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        projects = json.loads(result.stdout)["projects"]
        return sorted((project["project_type"], project["source_folder"]) for project in projects)

    module = ("module", str(root))
    example = ("application", str(root / "examples/ex_app"))
    operator = ("application", str(root / "operators/ex_op"))
    # search-paths replaces the default folders; the Module itself is always listed.
    assert list_projects() == [example, module]
    assert list_projects(HOLOSCAN_CLI_SEARCH_PATH="operators") == [operator, module]
    assert list_projects(HOLOSCAN_CLI_SEARCH_PATH=".") == [example, operator, module]


def _source_project(root: Path, pyproject: str | None = None) -> Path:
    app = root / "applications/example"
    app.mkdir(parents=True)
    (app / "metadata.json").write_text('{"application": {}}', encoding="utf-8")
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root


def test_source_project_reads_shared_pyproject_defaults(tmp_path, monkeypatch):
    from holoscan_cli.project_context import activated_environment_source

    root = _source_project(
        tmp_path / "apps",
        "[tool.ruff]\nline-length = 100\n\n"
        "[tool.holoscan]\ncuda = 13\nforward-env = ['IS_CI_BUILD']\n"
        "docker-run-args = ['--shm-size=1g']\n\n"
        "[tool.holoscan.base-images]\n"
        "x86_64 = 'registry.example.com/sdk:x86'\naarch64 = 'registry.example.com/sdk:arm'\n",
    )

    context = discover_project_context(
        cwd=root / "applications/example", environ={"HOLOSCAN_CLI_TARGET_ARCH": "aarch64"}
    )

    assert (context.kind, context.root) == ("source", root)
    assert context.base_image == "registry.example.com/sdk:arm"
    assert context.cuda == "13"
    assert context.forward_env == ("IS_CI_BUILD",)
    assert context.docker_run_args == "--shm-size=1g"
    # Module-derived defaults stay off source projects.
    assert context.profile_environment() == {
        "HOLOSCAN_CLI_ROOT": str(root),
        "HOLOSCAN_CLI_DEFAULT_CUDA_VERSION": "13",
        "HOLOSCAN_CLI_BASE_IMAGE": "registry.example.com/sdk:arm",
    }

    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.delenv("HOLOSCAN_CLI_BASE_IMAGE", raising=False)
    activate_project_context(context)
    assert os.environ["HOLOSCAN_CLI_BASE_IMAGE"] == "registry.example.com/sdk:arm"
    assert activated_environment_source("HOLOSCAN_CLI_BASE_IMAGE") == "project"

    monkeypatch.setenv("HOLOSCAN_CLI_BASE_IMAGE", "registry.example.com/override:1")
    activate_project_context(context)
    assert os.environ["HOLOSCAN_CLI_BASE_IMAGE"] == "registry.example.com/override:1"
    assert activated_environment_source("HOLOSCAN_CLI_BASE_IMAGE") == "environment"


def test_source_project_without_holoscan_table_is_unchanged(tmp_path):
    root = _source_project(tmp_path / "apps", "[tool.ruff]\nline-length = 100\n")

    context = discover_project_context(cwd=root, environ={})

    assert context.kind == "source"
    assert context.profile_environment() == {"HOLOSCAN_CLI_ROOT": str(root)}


def test_source_project_naming_keys_are_opt_in(tmp_path):
    root = _source_project(
        tmp_path / "apps", "[tool.holoscan]\nrepo-prefix = 'holoscan-applications'\n"
    )

    environment = discover_project_context(cwd=root, environ={}).profile_environment()

    assert environment["HOLOSCAN_CLI_REPO_PREFIX"] == "holoscan-applications"
    assert environment["HOLOSCAN_CLI_CONTAINER_PREFIX"] == "holoscan-applications"
    assert "HOLOSCAN_CLI_WORKSPACE_NAME" not in environment


@pytest.mark.parametrize(
    "pyproject",
    [
        "[tool.holoscan]\nsearch-paths = ['applications']\n",
        "[tool.holoscan]\nctest-script = 'ci/container.ctest'\n",
    ],
)
def test_source_project_rejects_module_only_keys(tmp_path, pyproject):
    root = _source_project(tmp_path / "apps", pyproject)

    with pytest.raises(ProjectContextError, match="can be set only at a Module root"):
        discover_project_context(cwd=root, environ={})


@pytest.mark.parametrize("kind", ["source", "module"])
def test_missing_base_image_architecture_defers_the_error(tmp_path, kind):
    pyproject = "[tool.holoscan.base-images]\nx86_64 = 'registry.example.com/sdk:x86'\n"
    if kind == "source":
        root = _source_project(tmp_path / "apps", pyproject)
    else:
        root = _module(tmp_path / "module", pyproject=pyproject)

    context = discover_project_context(cwd=root, environ={"HOLOSCAN_CLI_TARGET_ARCH": "aarch64"})

    assert context.base_image is None
    assert "HOLOSCAN_CLI_BASE_IMAGE" not in context.profile_environment()
    assert "base-images has no entry for 'aarch64'" in context.base_image_error


def test_source_project_validates_shared_keys(tmp_path):
    root = _source_project(tmp_path / "apps", "[tool.holoscan.base-images]\nx86_64 = 'bad image'\n")

    with pytest.raises(ProjectContextError, match="base-images"):
        discover_project_context(cwd=root, environ={"HOLOSCAN_CLI_TARGET_ARCH": "x86_64"})


@pytest.mark.parametrize("kind", ["source", "module"])
@pytest.mark.parametrize(
    ("pyproject", "container_prefix"),
    [
        (None, None),
        ("[tool.holoscan]\nrepo-prefix = 'from-file'\n", None),
        ("[tool.holoscan]\nrepo-prefix = 'from-file'\ncontainer-prefix = 'images'\n", "images"),
    ],
)
def test_environment_repo_prefix_sets_the_default_container_prefix(
    tmp_path, monkeypatch, kind, pyproject, container_prefix
):
    if kind == "source":
        root = _source_project(tmp_path / "apps", pyproject)
    else:
        root = _module(tmp_path / "module", pyproject=pyproject)
    context = discover_project_context(cwd=root, environ={})

    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.delenv("HOLOSCAN_CLI_CONTAINER_PREFIX", raising=False)
    monkeypatch.setenv("HOLOSCAN_CLI_REPO_PREFIX", "from-env")
    activate_project_context(context)

    assert os.environ["HOLOSCAN_CLI_REPO_PREFIX"] == "from-env"
    assert os.environ.get("HOLOSCAN_CLI_CONTAINER_PREFIX") == container_prefix


def test_standalone_application_reads_shared_pyproject_defaults(tmp_path):
    root = tmp_path / "my_app"
    root.mkdir()
    application = {"name": "Example", "holoscan_sdk": {"minimum_required_version": "5.0.0"}}
    (root / "metadata.json").write_text(json.dumps({"application": application}), encoding="utf-8")
    defaults = {"HOLOSCAN_CLI_ROOT": str(root), "HOLOSCAN_CLI_SEARCH_PATH": "metadata.json"}
    environ = {"HOLOSCAN_CLI_TARGET_ARCH": "x86_64"}

    context = discover_project_context(cwd=root, environ=environ)
    assert (context.kind, context.application_name) == ("application", "my_app")
    assert context.profile_environment() == defaults

    (root / "pyproject.toml").write_text(
        "[tool.holoscan.base-images]\nx86_64 = 'registry.example.com/sdk:x86'\n", encoding="utf-8"
    )
    context = discover_project_context(cwd=root, environ=environ)
    assert (context.kind, context.application_name) == ("application", "my_app")
    assert context.profile_environment() == {
        **defaults,
        "HOLOSCAN_CLI_BASE_IMAGE": "registry.example.com/sdk:x86",
    }

    (root / "pyproject.toml").write_text(
        "[tool.holoscan]\nctest-script = 'ci/container.ctest'\n", encoding="utf-8"
    )
    with pytest.raises(ProjectContextError, match="can be set only at a Module root"):
        discover_project_context(cwd=root, environ=environ)
