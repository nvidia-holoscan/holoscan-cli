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

"""Unit tests for ``HoloscanContainer`` image naming + dockerfile resolution.

These pin two pieces of the container layer that were uncovered:

* ``image_name`` / ``image_names`` — the project-tag sanitizer and the
  branch-tag + sha-tag + legacy-tag dedup logic used by ``build`` to
  apply multiple ``-t`` tags on a single ``docker build``.
* ``dockerfile_path`` — the six-step fallback chain used by every
  container subcommand to pick a Dockerfile (metadata override,
  language-specific, source-folder, parent traversal, env, default).
"""

from __future__ import annotations

import signal
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from holoscan_cli.container import core as container_core
from holoscan_cli.container.core import HoloscanContainer
from holoscan_cli.project_context import ProjectContext
from holoscan_cli.utils import sdk as sdk_utils

# ---- helpers ----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolate_container_class_attrs(monkeypatch):
    """Pin HoloscanContainer class attrs so individual tests can assert against
    known container/image defaults irrespective of the user's env.
    """
    monkeypatch.setattr(HoloscanContainer, "REPO_PREFIX", "holohub", raising=False)
    monkeypatch.setattr(HoloscanContainer, "CONTAINER_PREFIX", "holohub", raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", "4.2.0", raising=False)
    monkeypatch.setattr(
        HoloscanContainer, "DEFAULT_BASE_IMAGE_NAME", "nvcr.io/x/holoscan", raising=False
    )
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_NAME", "nvcr.io/x/holoscan", raising=False)
    monkeypatch.setattr(
        HoloscanContainer,
        "BASE_IMAGE_FORMAT",
        "{base_image}:v{sdk_version}-{cuda_tag}",
        raising=False,
    )
    monkeypatch.setattr(
        HoloscanContainer,
        "DEFAULT_IMAGE_FORMAT",
        "{container_prefix}:ngc-v{sdk_version}-{cuda_tag}",
        raising=False,
    )
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.delenv("BUILDX_BUILDER", raising=False)
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: None)
    monkeypatch.setattr(container_core, "get_cgroup_cpu_limits", list)
    monkeypatch.setattr(container_core, "docker_build_supports_resource", lambda _docker_exe: True)


def _stub_container(tmp_path, project_metadata=None, language=None):
    """Build a HoloscanContainer that doesn't print 'No project provided'."""
    if project_metadata is None:
        project_metadata = {"metadata": {"language": "python"}}
    # Anchor HOLOHUB_ROOT (used for relative-path Dockerfile resolution) to
    # a writable tmp path so tests can drop fake Dockerfiles.
    HoloscanContainer.HOLOHUB_ROOT = tmp_path  # type: ignore[assignment]
    return HoloscanContainer(project_metadata=project_metadata, language=language)


def _project_metadata(project_dir, **metadata):
    return {
        "project_name": "my_app",
        "source_folder": str(project_dir),
        "metadata": {"language": "python", **metadata},
    }


# ---- get_project_name -------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Endoscopy Tool Tracking", "endoscopy-tool-tracking"),
        ("UPPER_case_NAME", "upper_case_name"),
        ("with/illegal/chars", "with-illegal-chars"),
        ("---leading-dashes", "leading-dashes"),
        ("collapse--multiple---dashes", "collapse-multiple-dashes"),
        ("", ""),
    ],
)
def test_get_project_name_sanitises(tmp_path, raw, expected):
    c = _stub_container(tmp_path, project_metadata={"project_name": raw, "metadata": {}})
    assert c.get_project_name() == expected


def test_get_project_name_empty_when_no_metadata(tmp_path):
    HoloscanContainer.HOLOHUB_ROOT = tmp_path  # type: ignore[assignment]
    c = HoloscanContainer(project_metadata=None)
    assert c.get_project_name() == ""


# ---- image_name / image_names ----------------------------------------------


def test_image_name_falls_back_to_default_image_when_dockerfile_is_default(tmp_path, monkeypatch):
    """If the container is using the default Dockerfile, ``image_name`` must
    return the SDK-tagged default image (the same one ``build`` would emit
    from ``default_image``)."""
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    c = _stub_container(tmp_path, project_metadata=None)

    name = c.image_name
    # Default image format: "{container_prefix}:ngc-v{sdk_version}-{cuda_tag}"
    assert name.startswith("holohub:ngc-v4.2.0-cuda13")


def test_default_image_does_not_include_sdk_version_unless_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "DEFAULT_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    c = _stub_container(tmp_path, project_metadata=None)

    assert c.image_name == "holohub:ngc-cuda13"


def test_default_base_image_requires_explicit_base_when_sdk_version_unset(tmp_path, monkeypatch):
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    c = _stub_container(tmp_path, project_metadata=None)

    with pytest.raises(SystemExit):
        c.default_base_image()


def test_default_base_image_uses_explicit_base_image_without_sdk_version(tmp_path, monkeypatch):
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_NAME", "example.com/base:tag", raising=False)
    c = _stub_container(tmp_path, project_metadata=None)

    assert c.default_base_image() == "example.com/base:tag"


def test_exact_project_base_image_does_not_probe_host(tmp_path, monkeypatch):
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_NAME", "example.com/arm64", raising=False)
    monkeypatch.setattr(container_core, "activated_environment_source", lambda _name: "project")

    def _boom(*_args, **_kwargs):
        raise AssertionError("an exact target image must not probe the host")

    monkeypatch.setattr(container_core, "get_cuda_tag", _boom)
    c = _stub_container(tmp_path, project_metadata=None)

    assert c.default_base_image() == "example.com/arm64"


def test_default_base_image_does_not_probe_host_when_unconfigured(tmp_path, monkeypatch):
    """When nothing is configured the method must fatal *without* probing the
    host GPU. Computing ``cuda_tag`` eagerly used to emit a spurious driver
    warning before the fatal."""
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)

    def _boom(*_args, **_kwargs):
        raise AssertionError("cuda_tag must not be computed on the fatal path")

    monkeypatch.setattr(container_core, "get_cuda_tag", _boom)
    c = _stub_container(tmp_path, project_metadata=None)

    with pytest.raises(SystemExit):
        c.default_base_image()


@pytest.mark.parametrize(
    ("source", "expected"),
    [("default", None), ("environment", "example.com/from-env:tag")],
)
def test_missing_project_base_image_fails_only_without_an_override(
    tmp_path, monkeypatch, capsys, source, expected
):
    error = "pyproject.toml: tool.holoscan.base-images has no entry for 'aarch64'."
    context = ProjectContext(
        root=tmp_path, kind="source", discovery="ancestor", base_image_error=error
    )
    monkeypatch.setattr(container_core, "get_active_project_context", lambda: context)
    monkeypatch.setattr(container_core, "activated_environment_source", lambda _name: source)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(
        HoloscanContainer, "BASE_IMAGE_NAME", "example.com/from-env:tag", raising=False
    )
    c = _stub_container(tmp_path, project_metadata=None)

    if expected is None:
        with pytest.raises(SystemExit):
            c.default_base_image()
        assert error in capsys.readouterr().err
    else:
        assert c.default_base_image() == expected


# ---- _format_image_template validation --------------------------------------


@pytest.mark.parametrize("template", ["{bogus}", "{base_image"])
def test_format_image_template_fatals_on_invalid_template(template):
    with pytest.raises(SystemExit):
        HoloscanContainer._format_image_template(template, base_image="x")


def test_format_image_template_fatals_on_missing_value():
    """A referenced field whose value is unset (e.g. sdk_version) fatals."""
    with pytest.raises(SystemExit):
        HoloscanContainer._format_image_template(
            "{base_image}:v{sdk_version}-{cuda_tag}",
            base_image="x",
            sdk_version=None,
            cuda_tag="cuda13",
        )


def test_format_image_template_allows_escaped_braces():
    """Escaped ``{{...}}`` is a literal, not an ``sdk_version`` placeholder, so it
    must not trigger the missing-value fatal (regression for the old substring
    check)."""
    assert (
        HoloscanContainer._format_image_template("{base_image}:{{sdk_version}}", base_image="x")
        == "x:{sdk_version}"
    )


def test_image_name_uses_project_tag_when_dockerfile_is_overridden(tmp_path):
    """A project-specific Dockerfile must produce a project-tagged image
    even when ``--img`` is not supplied. Dockerfile detection is via
    ``dockerfile_path`` — drop a Dockerfile alongside the project's
    source_folder to trip strategy 3."""
    project_dir = tmp_path / "applications" / "endoscopy_tool_tracking"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

    metadata = {
        "project_name": "Endoscopy Tool Tracking",
        "source_folder": str(project_dir),
        "metadata": {"language": "python"},
    }
    c = _stub_container(tmp_path, project_metadata=metadata)
    # CONTAINER_PREFIX + sanitized project name → "holohub:endoscopy-tool-tracking"
    assert c.image_name == "holohub:endoscopy-tool-tracking"


def test_image_names_dedupes_when_branch_equals_sha(tmp_path, monkeypatch):
    """``image_names`` must dedupe across (branch_tag, sha_tag, legacy_tag).
    When branch + sha are the same string, the deduper keeps the first."""
    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "abc1234")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "abc1234")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    c = _stub_container(tmp_path)

    names = c.image_names
    # No duplicates.
    assert len(names) == len(set(names))
    # Branch/SHA tag wins the first slot when they collide.
    assert names[0] == "holohub:abc1234"


def test_image_names_produces_branch_sha_and_legacy_tags(tmp_path, monkeypatch):
    """Distinct branch + sha + legacy default-image → three tags."""
    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "feature-x")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "abcdef012345")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    c = _stub_container(tmp_path)

    names = c.image_names
    assert "holohub:feature-x" in names
    assert "holohub:abcdef012345" in names
    # The third (legacy) tag is the format used by build for cache-friendliness.
    assert any(name.startswith("holohub:ngc-v4.2.0-cuda13") for name in names)


def test_image_names_uses_project_repo_when_project_set(tmp_path, monkeypatch):
    """When a project name is set, the repo segment becomes
    ``<container_prefix>-<project>``, not the bare prefix."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "main")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "0123456789ab")

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    names = c.image_names
    assert "holohub-my_app:main" in names
    assert "holohub-my_app:0123456789ab" in names


def test_explicit_local_sdk_root_is_validated(tmp_path):
    container = _stub_container(tmp_path)

    with pytest.raises(SystemExit):
        container.resolve_local_sdk_root(tmp_path / "missing-sdk")


def test_standalone_explicit_sdk_parent_resolves_to_concrete_installation(
    tmp_path, monkeypatch, make_sdk_directory
):
    sdk_root = tmp_path / "holoscan-sdk"
    installation = make_sdk_directory(sdk_root / "install-x86_64")
    context = ProjectContext(
        root=tmp_path,
        kind="module",
        discovery="project-root",
        target_arch="x86_64",
    )
    monkeypatch.setattr(container_core, "get_active_project_context", lambda: context)
    monkeypatch.setenv("HOLOSCAN_CLI_TARGET_ARCH", "x86_64")
    container = _stub_container(tmp_path)

    assert container.resolve_local_sdk_root(sdk_root) == installation.resolve()


def test_local_sdk5_install_pythonpath_uses_site_packages(
    tmp_path, monkeypatch, make_sdk_directory
):
    sdk_root = make_sdk_directory(tmp_path / "sdk")
    (sdk_root / "lib/python3.12/site-packages/holoscan").mkdir(parents=True)
    monkeypatch.setattr(container_core, "get_image_pythonpath", lambda img, dryrun: "/image/python")
    container = _stub_container(tmp_path)

    options = container.get_pythonpath_options(sdk_root, "custom:image")

    assert options[1].startswith(
        "PYTHONPATH=/workspace/holoscan-sdk/lib/python3.12/site-packages:/image/python:"
    )


def test_explicit_cuda_selects_matching_local_sdk_build(tmp_path, monkeypatch):
    sdk_root = tmp_path / "holoscan-sdk"
    resolver = Mock(return_value=sdk_root)
    monkeypatch.setattr(container_core, "resolve_local_sdk_dir", resolver)
    container = _stub_container(tmp_path)
    container.cuda_version = "12"

    container.resolve_local_sdk_root(sdk_root)

    resolver.assert_called_once_with(container.SDK_PATH, sdk_root, cuda_version="12")


# ---- dockerfile_path strategies ---------------------------------------------


def test_dockerfile_path_strategy_5_env_default(tmp_path, monkeypatch):
    """No project metadata → fall back to the
    ``HOLOSCAN_CLI_DEFAULT_DOCKERFILE`` value (resolved at class-load
    time, exposed as ``DEFAULT_DOCKERFILE``)."""
    fake_dockerfile = tmp_path / "MyDockerfile"
    fake_dockerfile.write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.setattr(HoloscanContainer, "DEFAULT_DOCKERFILE", fake_dockerfile, raising=False)
    c = _stub_container(tmp_path, project_metadata=None)

    assert Path(c.dockerfile_path) == fake_dockerfile


def test_dockerfile_path_strategy_1_metadata_override_wins(tmp_path):
    """metadata.json:dockerfile takes priority over folder-search fallbacks."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    # Strategy-3 candidate at applications/my_app/Dockerfile.
    (project_dir / "Dockerfile").write_text("WRONG\n", encoding="utf-8")
    # Strategy-1 candidate explicitly named in metadata.
    explicit = project_dir / "WinningDockerfile"
    explicit.write_text("RIGHT\n", encoding="utf-8")

    metadata = {
        "project_name": "my_app",
        "source_folder": str(project_dir),
        "metadata": {
            "language": "python",
            "dockerfile": str(explicit),
        },
    }
    c = _stub_container(tmp_path, project_metadata=metadata)
    assert Path(c.dockerfile_path) == explicit


def test_dockerfile_path_strategy_2_language_specific(tmp_path):
    """A Dockerfile under ``<source_folder>/<language>/`` wins over the
    bare-source one."""
    project_dir = tmp_path / "applications" / "my_app"
    (project_dir / "python").mkdir(parents=True)
    # Strategy-3 candidate (lower priority).
    (project_dir / "Dockerfile").write_text("WRONG\n", encoding="utf-8")
    # Strategy-2 candidate (higher priority).
    lang_df = project_dir / "python" / "Dockerfile"
    lang_df.write_text("RIGHT\n", encoding="utf-8")

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    assert Path(c.dockerfile_path) == lang_df


def test_dockerfile_path_strategy_3_source_folder(tmp_path):
    """A Dockerfile directly in source_folder wins when no language one
    exists."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    df = project_dir / "Dockerfile"
    df.write_text("RIGHT\n", encoding="utf-8")

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    assert Path(c.dockerfile_path) == df


def test_dockerfile_path_strategy_4_parent_traversal(tmp_path):
    """When neither source_folder nor the language subdir has a Dockerfile,
    walk up to HOLOHUB_ROOT, returning the first Dockerfile found."""
    project_dir = tmp_path / "applications" / "deep" / "my_app"
    project_dir.mkdir(parents=True)
    # Drop a Dockerfile at applications/deep/Dockerfile — the parent of source_folder.
    parent_df = project_dir.parent / "Dockerfile"
    parent_df.write_text("RIGHT\n", encoding="utf-8")

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    assert Path(c.dockerfile_path) == parent_df


def test_dockerfile_path_strategy_6_default_when_no_match(tmp_path, monkeypatch):
    """No metadata Dockerfile, no folder Dockerfile, no parent Dockerfile →
    fall back to DEFAULT_DOCKERFILE."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    fake_default = tmp_path / "Dockerfile"
    fake_default.write_text("DEFAULT\n", encoding="utf-8")
    monkeypatch.setattr(HoloscanContainer, "DEFAULT_DOCKERFILE", fake_default, raising=False)

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    assert Path(c.dockerfile_path) == fake_default


def test_dockerfile_path_metadata_missing_path_falls_through(tmp_path):
    """If metadata.json:dockerfile points at a non-existent file, the
    resolver must warn and fall through to the folder-search chain rather
    than returning a broken path."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    folder_df = project_dir / "Dockerfile"
    folder_df.write_text("FALLBACK\n", encoding="utf-8")

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(
            project_dir, dockerfile=str(project_dir / "does-not-exist")
        ),
    )
    assert Path(c.dockerfile_path) == folder_df


# ---- build / run command assembly -------------------------------------------


def test_build_dryrun_emits_base_and_extra_script_layers(tmp_path, monkeypatch):
    """Dry-run container builds still assemble the full docker argv, including
    cache tags and named setup-script layers, without requiring Docker."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    dockerfile = project_dir / "Dockerfile"
    dockerfile.write_text("FROM scratch\n", encoding="utf-8")
    setup_dir = tmp_path / "utilities" / "setup"
    setup_dir.mkdir(parents=True)
    (setup_dir / "coverage.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (setup_dir / "Dockerfile.util").write_text("FROM scratch\n", encoding="utf-8")

    calls = []
    monkeypatch.setenv("HOLOSCAN_CLI_SETUP_SCRIPTS_DIR", str(setup_dir))
    monkeypatch.setenv("HOLOSCAN_CLI_SOURCE", "/tmp/cli-src")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "feature-x")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "abcdef0")
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: "0,1")
    monkeypatch.setattr(
        container_core.HoloscanContainer,
        "DEFAULT_DOCKER_BUILD_ARGS",
        "--build-arg DEFAULT=1",
        raising=False,
    )
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.build(no_cache=True, build_args="--build-arg CUSTOM=1", extra_scripts=["coverage"])

    first = calls[0]
    assert first[:2] == ["docker", "build"]
    assert "--no-cache" in first
    assert "BASE_IMAGE=nvcr.io/x/holoscan:v4.2.0-cuda13" in first
    assert "GPU_TYPE=dgpu" in first
    assert "COMPUTE_CAPACITY=90" in first
    assert "--build-context" in first
    assert "holoscan-cli-src=/tmp/cli-src" in first
    assert "--build-arg" in first
    assert "DEFAULT=1" in first
    assert "CUSTOM=1" in first
    assert "-f" in first
    assert str(dockerfile) in first
    assert "holohub-my_app:feature-x-base" in first
    resource_index = first.index("--resource")
    assert first[resource_index + 1] == "cpuset-cpus=0,1"

    layer = calls[1]
    assert layer[:2] == ["docker", "build"]
    assert "BASE_IMAGE=holohub-my_app:feature-x" in layer
    assert "SCRIPT=utilities/setup/coverage.sh" in layer
    assert str(setup_dir / "Dockerfile.util") in layer
    assert "holohub-my_app:feature-x-coverage" in layer
    resource_index = layer.index("--resource")
    assert layer[resource_index + 1] == "cpuset-cpus=0,1"


def test_build_uses_cuda13_for_sdk5_on_cuda12_host(tmp_path, monkeypatch):
    """SDK 5 images exist only as cuda13, so a CUDA 12 host driver must not
    select a cuda12 tag or a CUDA 12 build argument."""
    calls = []
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", "5.0.0", raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "DEFAULT_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "12")
    monkeypatch.setattr(sdk_utils, "get_default_cuda_version", lambda: "12")
    monkeypatch.setattr(sdk_utils, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(tmp_path, project_metadata=None)
    c.dryrun = True
    c.build()

    first = calls[0]
    assert "BASE_IMAGE=nvcr.io/x/holoscan:v5.0.0-cuda13" in first
    assert "CUDA_MAJOR=13" in first
    assert "holohub:ngc-v5.0.0-cuda13" in first


def test_build_rejects_cuda12_for_sdk5_even_with_explicit_images(tmp_path, monkeypatch):
    """SDK 5 supports CUDA 13 only, so an explicit CUDA 12 build must fail."""
    calls = []
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", "5.0.0", raising=False)
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(tmp_path, project_metadata=None)
    c.dryrun = True
    with pytest.raises(SystemExit):
        c.build(img="example/app:test", base_img="example/sdk:5", cuda_version="12")
    assert calls == []


@pytest.mark.parametrize(
    "build_args",
    [
        "--resource cpuset-cpus=4,5",
        "--resource=memory=2g --resource=cpuset-cpus=4,5",
    ],
)
def test_build_preserves_explicit_cpu_resource(tmp_path, monkeypatch, build_args):
    project_dir = _stub_build_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: "0,1")
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.build(build_args=build_args)

    assert "cpuset-cpus=4,5" in " ".join(calls[0])
    assert "cpuset-cpus=0,1" not in calls[0]


@pytest.mark.parametrize(
    ("cpu_set", "expected_probe_count", "expected_warning_count"),
    [("0,1", 1, 1), (None, 0, 0)],
)
def test_build_handles_missing_resource_support(
    tmp_path, monkeypatch, cpu_set, expected_probe_count, expected_warning_count
):
    project_dir = _stub_build_env(tmp_path, monkeypatch)
    calls = []
    probes = []
    warnings = []
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: cpu_set)
    monkeypatch.setattr(
        container_core,
        "docker_build_supports_resource",
        lambda _exe: probes.append(True) and False,
    )
    monkeypatch.setattr(container_core, "warn", warnings.append)
    monkeypatch.setattr(
        container_core,
        "run_command",
        lambda cmd, **kwargs: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0),
    )
    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )

    c.build()

    build = next(cmd for cmd in calls if cmd[:2] == ["docker", "build"])
    assert "--resource" not in build
    assert len(probes) == expected_probe_count
    assert len(warnings) == expected_warning_count


def test_build_dryrun_allows_bundled_extra_script_dir(tmp_path, monkeypatch):
    """Bundled setup scripts live outside the source project but can still
    serve as the Docker build context for extra-script layers."""
    root = tmp_path / "project"
    project_dir = root / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    dockerfile = project_dir / "Dockerfile"
    dockerfile.write_text("FROM scratch\n", encoding="utf-8")
    setup_dir = tmp_path / "package_setup"
    setup_dir.mkdir()
    (setup_dir / "coverage.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (setup_dir / "Dockerfile.util").write_text("FROM scratch\n", encoding="utf-8")

    calls = []
    monkeypatch.setenv("HOLOSCAN_CLI_SETUP_SCRIPTS_DIR", str(setup_dir))
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "feature-x")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "abcdef0")
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(
        root,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.build(extra_scripts=["coverage"])

    layer = calls[1]
    assert "SCRIPT=coverage.sh" in layer
    assert str(setup_dir / "Dockerfile.util") in layer
    assert str(setup_dir) in layer


def test_build_dryrun_omits_base_sdk_version_when_not_configured(tmp_path, monkeypatch):
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    dockerfile = project_dir / "Dockerfile"
    dockerfile.write_text("FROM scratch\n", encoding="utf-8")

    calls = []
    monkeypatch.setattr(HoloscanContainer, "BASE_SDK_VERSION", None, raising=False)
    monkeypatch.setattr(HoloscanContainer, "BASE_IMAGE_FORMAT", None, raising=False)
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "13")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.build(base_img="example.com/base:tag")

    first = calls[0]
    assert "BASE_IMAGE=example.com/base:tag" in first
    assert not any(arg.startswith("BASE_SDK_VERSION=") for arg in first)


def test_run_assembles_docker_command_without_ctk_for_custom_runtime(tmp_path, monkeypatch):
    """A custom Docker runtime bypasses NVIDIA Container Toolkit validation."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    volume = tmp_path / "input-data"
    volume.mkdir()
    calls = []
    ctk_checks = []
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("HOLOSCAN_CLI_ENABLE_SCCACHE", raising=False)
    monkeypatch.setenv("NVIDIA_VISIBLE_DEVICES", "0")
    monkeypatch.setenv("NGC_CLI_API_KEY", "secret")
    monkeypatch.setattr(container_core, "get_image_pythonpath", lambda img, dryrun: "/image/python")
    monkeypatch.setattr(container_core, "get_group_id", lambda group: {"video": 44}.get(group))
    # The default SDK directory depends on the host's SDK install.
    monkeypatch.setattr(container_core.HoloscanContainer, "SDK_PATH", "/usr")
    monkeypatch.setattr(container_core.sys.stdin, "isatty", lambda: True)

    def record_command(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(container_core, "run_command", record_command)
    monkeypatch.setattr(container_core, "check_nvidia_ctk", lambda: ctk_checks.append(True))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.verbose = True

    c.run(
        img="custom:image",
        use_tini=True,
        persistent=False,
        as_root=False,
        docker_opts="--name smoke --cidfile /tmp/custom.cid --runtime runc",
        add_volumes=[str(volume)],
        nsys_profile=True,
        nsys_location="/opt/nsys",
        extra_args=["bash", "-lc", "echo ok"],
    )

    cmd = calls[0]
    assert cmd[:2] == ["docker", "run"]
    assert "--interactive" in cmd
    assert cmd.count("--cidfile") == 1
    assert "-u" in cmd
    assert f"{tmp_path}:/workspace/holohub" in cmd
    assert f"{volume}:/workspace/volumes/input-data" in cmd
    assert "NVIDIA_VISIBLE_DEVICES=0" in cmd
    assert "--init" in cmd
    assert "--rm" in cmd
    assert "--group-add" in cmd
    assert "--cap-add=SYS_ADMIN" in cmd
    assert "/opt/nsys:/opt/nvidia/nsys-host" in cmd
    assert (
        "PYTHONPATH=/image/python:/usr/python/lib:/workspace/holohub/benchmarks/holoscan_flow_benchmarking"
        in cmd
    )
    assert "NGC_CLI_API_KEY" in cmd
    assert "NGC_CLI_ORG=nvidia" in cmd
    assert "--name" in cmd
    assert "/tmp/custom.cid" in cmd
    assert container_core.get_cli_arg_value(cmd, "--runtime") == "runc"
    assert not ctk_checks
    assert cmd[-4:] == ["custom:image", "bash", "-lc", "echo ok"]


@pytest.mark.parametrize("stderr_closed", [False, True])
def test_run_stops_container_on_signal_before_warning(tmp_path, monkeypatch, stderr_closed):
    """A signal stops the container even when stderr is a closed pipe (`2>&1 | tee`)."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(container_core, "get_image_pythonpath", lambda img, dryrun: "")
    monkeypatch.setattr(container_core, "get_group_id", lambda group: None)
    monkeypatch.setattr(container_core.HoloscanContainer, "SDK_PATH", "/usr")
    events = []
    kills = []

    def interrupted_launch(cmd, **kwargs):
        Path(container_core.get_cli_arg_value(cmd, "--cidfile")).write_text("abc123\n")
        raise container_core._ContainerTerminationSignal(signal.SIGINT)

    def warn(message):
        if stderr_closed:
            raise BrokenPipeError
        events.append(("warn", message))

    def record_run(cmd, **kwargs):
        events.append(("run", cmd))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(container_core, "run_command", interrupted_launch)
    monkeypatch.setattr(container_core, "warn", warn)
    monkeypatch.setattr(container_core.subprocess, "run", record_run)
    # Keep the test process's own signal handling and exit path intact.
    monkeypatch.setattr(container_core.signal, "signal", lambda signum, handler: None)
    monkeypatch.setattr(container_core.os, "kill", lambda pid, signum: kills.append(signum))

    c = _stub_container(tmp_path, project_metadata=_project_metadata(project_dir))
    with pytest.raises(SystemExit) as exit_info:
        c.run(img="custom:image", docker_opts="--runtime runc")

    expected = [("run", ["docker", "stop", "--time", "10", "abc123"])]
    if not stderr_closed:
        expected.append(("warn", "Received SIGINT; stopped container abc123"))
    assert events == expected
    assert kills == [signal.SIGINT]
    assert exit_info.value.code == 128 + signal.SIGINT


def test_run_composes_default_args_and_as_root_user_override(tmp_path, monkeypatch):
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    calls = []
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(HoloscanContainer, "DEFAULT_DOCKER_RUN_ARGS", "--name default --detach")
    monkeypatch.setattr(container_core, "get_image_pythonpath", lambda img, dryrun: "")
    monkeypatch.setattr(container_core, "get_group_id", lambda group: None)
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))
    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.run(img="custom:image", docker_opts="--network host")
    c.run(img="custom:image", as_root=True, docker_opts="--user 1234:1234")

    composed, elevated = calls
    assert "default" in composed and "--detach" in composed
    assert "--network" in composed
    image_index = elevated.index("custom:image")
    assert elevated[image_index - 2 : image_index] == ["--user", "0:0"]


def test_run_reasserts_typed_cleanup_after_raw_docker_options(tmp_path, monkeypatch):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.delenv("HOLOSCAN_SDK_ROOT", raising=False)
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))
    container = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    container.dryrun = True

    container.run(img="custom:image", persistent=False, docker_opts="--rm=false")
    container.run(img="custom:image", persistent=True, docker_opts="--rm")

    transient, persistent = calls
    assert [arg for arg in transient if arg.startswith("--rm")] == ["--rm=false", "--rm"]
    assert [arg for arg in persistent if arg.startswith("--rm")] == ["--rm", "--rm=false"]


@pytest.mark.parametrize("limit_build_parallelism", [False, True])
def test_run_uses_cgroup_limits_unless_compiling(tmp_path, monkeypatch, limit_build_parallelism):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: "0,2,4")
    monkeypatch.setattr(
        container_core,
        "get_cgroup_cpu_limits",
        lambda: ["--cpuset-cpus=0-7,11-13", "--cpu-quota=150000", "--cpu-period=100000"],
    )
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))
    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.run(img="custom:image", limit_build_parallelism=limit_build_parallelism)

    if limit_build_parallelism:
        assert "--cpuset-cpus=0,2,4" in calls[0]
        assert not any(arg.startswith("--cpu-quota") for arg in calls[0])
    else:
        assert "--cpuset-cpus=0-7,11-13" in calls[0]
        assert "--cpu-quota=150000" in calls[0]
        assert "--cpu-period=100000" in calls[0]
        assert "--cpuset-cpus=0,2,4" not in calls[0]


@pytest.mark.parametrize(
    ("cpu_option", "use_default"),
    [
        ("--cpuset-cpus=4,5", False),
        ("--cpus=2", True),
        ("--cpu-quota=200000", False),
        ("--cpu-period=100000", False),
    ],
)
def test_run_preserves_explicit_cpu_limit(tmp_path, monkeypatch, cpu_option, use_default):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "get_effective_cpu_set", lambda: "0,1")
    monkeypatch.setattr(
        container_core,
        "get_cgroup_cpu_limits",
        lambda: pytest.fail("explicit CPU options must override cgroup forwarding"),
    )
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))
    if use_default:
        monkeypatch.setattr(HoloscanContainer, "DEFAULT_DOCKER_RUN_ARGS", cpu_option)
    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.run(img="custom:image", docker_opts="" if use_default else cpu_option)

    assert cpu_option in calls[0]
    assert "--cpuset-cpus=0,1" not in calls[0]


@pytest.mark.parametrize("env_name", ["DOCKER_HOST", "DOCKER_CONTEXT"])
def test_run_does_not_copy_cpu_ids_to_remote_docker(tmp_path, monkeypatch, env_name):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setenv(env_name, "remote")
    monkeypatch.setattr(
        container_core,
        "get_effective_cpu_set",
        lambda: pytest.fail("must not inspect local limits for remote Docker"),
    )
    monkeypatch.setattr(
        container_core,
        "get_cgroup_cpu_limits",
        lambda: pytest.fail("must not inspect local limits for remote Docker"),
    )
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kwargs: calls.append(cmd))
    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True

    c.run(img="custom:image")

    assert not any(arg.startswith("--cpuset-cpus") for arg in calls[0])


# ---- build-args / cuda forwarding -------------------------------------------
#
# Each of the following pins one piece of build-time argument plumbing that
# the pre-consolidation HoloHub CTest suite exercised end-to-end. They live
# here as unit tests because the assertion is about CLI plumbing, not about
# a real HoloHub tree.


def _stub_build_env(tmp_path, monkeypatch):
    """Shared monkeypatching for the build-args / cuda assertions: drop the
    network / git / SDK probes so we can inspect the assembled `docker build`
    argv in isolation."""
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.setattr(container_core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(container_core, "get_compute_capacity", lambda: "90")
    monkeypatch.setattr(container_core, "get_default_cuda_version", lambda: "12")
    monkeypatch.setattr(container_core, "get_current_branch_slug", lambda: "main")
    monkeypatch.setattr(container_core, "get_git_short_sha", lambda: "deadbee")
    return project_dir


def test_build_forwards_explicit_build_args_to_docker(tmp_path, monkeypatch):
    """`--build-args "--build-arg TEST=value"` must land verbatim in
    `docker build` (pre-consolidation `test_holohub_build_container_build_args`)."""
    project_dir = _stub_build_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True
    trailing = [
        "--label",
        "description=two words",
        "--build-arg",
        "LITERAL=$HOME",
        "--label",
        "empty=",
    ]
    c.build(build_args="--build-arg TEST=value", extra_args=trailing)

    cmd = calls[0]
    assert cmd[:2] == ["docker", "build"]
    assert "--build-arg" in cmd
    assert "TEST=value" in cmd
    start = cmd.index("--label")
    assert cmd[start : start + len(trailing)] == trailing


def test_default_docker_build_args_env_propagates_to_docker_build(tmp_path, monkeypatch):
    """`HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS` must merge into the `docker
    build` argv even when the caller passes nothing
    (pre-consolidation `test_holohub_default_docker_build_args_env`)."""
    project_dir = _stub_build_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(
        container_core.HoloscanContainer,
        "DEFAULT_DOCKER_BUILD_ARGS",
        "--build-arg DEFAULT_FLAG=abc",
        raising=False,
    )

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True
    c.build()

    cmd = calls[0]
    assert "--build-arg" in cmd
    assert "DEFAULT_FLAG=abc" in cmd


def test_project_docker_args_are_composed_before_mode_environment_and_cli(tmp_path, monkeypatch):
    context = ProjectContext(
        root=tmp_path,
        kind="module",
        discovery="project-root",
        docker_build_args="--build-arg PROJECT=1",
        docker_run_args="--label project=1",
    )
    monkeypatch.setattr(container_core, "get_active_project_context", lambda: context)
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS", "--build-arg ENV=1")
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_RUN_ARGS", "--label env=1")
    container = _stub_container(tmp_path)

    assert container.compose_build_args(
        mode_build_args="--build-arg MODE=1", build_args="--build-arg CLI=1"
    ) == ("--build-arg PROJECT=1 --build-arg MODE=1 --build-arg ENV=1 --build-arg CLI=1")
    assert (
        container.compose_run_args(mode_docker_opts="--label mode=1", docker_opts="--label cli=1")
        == "--label project=1 --label mode=1 --label env=1 --label cli=1"
    )


def test_cuda_version_arg_lands_as_cuda_major_build_arg(tmp_path, monkeypatch):
    """`--cuda 13` propagates to a `CUDA_MAJOR=13` build-arg
    (pre-consolidation `test_holohub_build_container_cuda_version`)."""
    project_dir = _stub_build_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True
    c.build(cuda_version="13")

    cmd = calls[0]
    assert "CUDA_MAJOR=13" in cmd


# ---- run-args / volume forwarding -------------------------------------------


def _stub_run_env(tmp_path, monkeypatch):
    project_dir = tmp_path / "applications" / "my_app"
    project_dir.mkdir(parents=True)
    (project_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("HOLOSCAN_CLI_ENABLE_SCCACHE", raising=False)
    monkeypatch.setattr(container_core, "get_image_pythonpath", lambda img, dryrun: "/p")
    monkeypatch.setattr(container_core, "get_group_id", lambda g: None)
    return project_dir


def test_precomposed_run_args_are_not_composed_again(tmp_path, monkeypatch):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    context = ProjectContext(
        root=tmp_path,
        kind="module",
        discovery="project-root",
        docker_run_args="--label project=1",
    )
    monkeypatch.setattr(container_core, "get_active_project_context", lambda: context)
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_RUN_ARGS", "--label env=1")
    monkeypatch.delenv("HOLOSCAN_SDK_ROOT", raising=False)
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))
    container = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    container.dryrun = True
    effective = container.compose_run_args(
        mode_docker_opts="--label mode=1",
        docker_opts="--label cli=1",
    )

    container.run(img="custom:image", effective_docker_opts=effective)

    command = calls[0]
    for label in ("project=1", "mode=1", "env=1", "cli=1"):
        assert command.count(label) == 1


def test_add_volume_appears_as_v_mount_in_docker_run(tmp_path, monkeypatch):
    """`--add-volume /some/path` lands as `-v /some/path:/workspace/volumes/...`
    in `docker run` (pre-consolidation `test_holohub_run_container_add_volume`)."""
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    volume = tmp_path / "extra"
    volume.mkdir()
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True
    c.run(img="custom:image", add_volumes=[str(volume)])

    cmd = calls[0]
    assert cmd[:2] == ["docker", "run"]
    expected_mount = f"{volume}:/workspace/volumes/extra"
    assert expected_mount in cmd
    # The mount must follow a `-v` arg.
    idx = cmd.index(expected_mount)
    assert cmd[idx - 1] == "-v"


def test_default_docker_run_args_env_propagates_to_docker_run(tmp_path, monkeypatch):
    """`HOLOSCAN_CLI_DEFAULT_DOCKER_RUN_ARGS` must reach the `docker run`
    argv even with no caller-supplied `--docker-opts`
    (pre-consolidation `test_holohub_default_docker_run_args_env`)."""
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(container_core, "run_command", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(
        container_core.HoloscanContainer,
        "DEFAULT_DOCKER_RUN_ARGS",
        "-e TEST_ENV=123",
        raising=False,
    )

    c = _stub_container(
        tmp_path,
        project_metadata=_project_metadata(project_dir),
    )
    c.dryrun = True
    c.run(img="custom:image")

    cmd = calls[0]
    assert "TEST_ENV=123" in cmd


@pytest.mark.parametrize("dryrun", [True, False])
def test_get_volume_args_only_creates_sccache_dir_for_real_run(tmp_path, monkeypatch, dryrun):
    sccache_dir = tmp_path / "sccache-cache"
    monkeypatch.setenv("HOLOSCAN_CLI_ENABLE_SCCACHE", "true")
    monkeypatch.setenv("SCCACHE_DIR", str(sccache_dir))

    c = _stub_container(tmp_path)
    c.dryrun = dryrun
    args = c.get_volume_args(add_volumes=[], enable_mps=False)

    assert sccache_dir.exists() == (not dryrun)
    assert f"{sccache_dir}:{container_core.SCCACHE_CONTAINER_DIR}" in args


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty", "expected"),
    [
        (False, False, ["--net", "host"]),
        (True, False, ["--net", "host", "--interactive"]),
        (False, True, ["--net", "host", "--tty"]),
        (True, True, ["--net", "host", "--interactive", "--tty"]),
    ],
)
def test_get_basic_args_gates_interactive_and_tty_on_isatty(
    tmp_path, monkeypatch, stdin_tty, stdout_tty, expected
):
    monkeypatch.setattr(container_core.sys.stdin, "isatty", lambda: stdin_tty)
    monkeypatch.setattr(container_core.sys.stdout, "isatty", lambda: stdout_tty)

    c = _stub_container(tmp_path)
    assert c.get_basic_args() == expected


@pytest.mark.parametrize(
    ("verbose", "dryrun", "expect_notice"),
    [
        (False, False, False),
        (True, False, True),
        (False, True, True),
    ],
)
def test_get_display_options_only_logs_missing_display_when_verbose_or_dryrun(
    tmp_path, monkeypatch, capsys, verbose, dryrun, expect_notice
):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    c = _stub_container(tmp_path)
    c.verbose = verbose
    c.dryrun = dryrun

    assert c.get_display_options(enable_x11=True, ssh_x11=False) == []
    out = capsys.readouterr().out
    assert (c.DISPLAY_FORWARDING_DISABLED_MESSAGE in out) is expect_notice


def test_run_uses_concise_display_unless_verbose_or_dryrun(tmp_path, monkeypatch, capsys):
    project_dir = _stub_run_env(tmp_path, monkeypatch)
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append((cmd, kwargs.get("display_override")))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(container_core, "run_command", fake_run)

    c = _stub_container(tmp_path, project_metadata=_project_metadata(project_dir))
    c.run(img="custom:image", extra_args=["-c", "echo ok"])
    _, concise = seen[-1]
    assert concise == ["docker", "run", "...", "custom:image", "-c", "echo ok"]
    assert "Launch command:" not in capsys.readouterr().out

    c.verbose = True
    c.run(img="custom:image", extra_args=["-c", "echo ok"])
    full_cmd, verbose_display = seen[-1]
    assert "--net" in verbose_display
    assert len(verbose_display) == len(full_cmd)
    assert "Launch command:" not in capsys.readouterr().out
