# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import json
import os
import subprocess

import pytest

from holoscan_cli.cli import HoloscanCLI
from holoscan_cli.command_plan import capture_build_plan
from holoscan_cli.container import core
from holoscan_cli.utils import docker, holohub, sdk


@pytest.mark.parametrize("resource_supported", [True, False])
def test_build_resource_and_buildkit_environment_match_execution(
    tmp_path, monkeypatch, capsys, resource_supported
):
    exe = str(tmp_path / "docker")
    monkeypatch.setattr(core.HoloscanContainer, "DOCKER_EXE", exe)
    monkeypatch.setattr(core.HoloscanContainer, "BASE_SDK_VERSION", None)
    monkeypatch.setattr(core, "get_effective_cpu_set", lambda: "2,3")
    monkeypatch.setattr(core, "get_host_gpu", lambda: "dgpu")
    monkeypatch.setattr(core, "get_compute_capacity", lambda: "9.0")
    for name in ("DOCKER_CONTEXT", "DOCKER_HOST", "BUILDX_BUILDER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS", "")
    monkeypatch.setenv("DOCKER_BUILDKIT", "0")
    calls = []

    def fake_run(argv, **kwargs):
        buildkit = kwargs.get("env", os.environ)["DOCKER_BUILDKIT"]
        calls.append((argv, buildkit))
        # With BuildKit disabled Docker shows legacy builder help.
        build_help = argv[1:] == ["build", "--help"] and buildkit == "1"
        output = "--resource" if resource_supported and build_help else ""
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    monkeypatch.setattr(docker.subprocess, "run", fake_run)
    cli = HoloscanCLI(script_name="holoscan")
    args = [
        "holoscan",
        "build-container",
        "--docker-file",
        "Dockerfile",
        "--img",
        "example:plan",
        "--base-img",
        "example/base:latest",
        "--cuda",
        "13",
    ]
    cli.run([*args, "--dryrun", "--json"])
    plan = json.loads(capsys.readouterr().out)
    probes = [step["argv"] for step in plan["steps"] if step["role"] == "probe"]
    assert probes == [[exe, "buildx", "version"], [exe, "build", "--help"]]
    assert calls == [(probes[0], "0"), (probes[1], "1")]
    assert plan["steps"][0]["environment"] == {}
    assert plan["steps"][1]["environment"] == {"DOCKER_BUILDKIT": "1"}
    action = plan["steps"][-1]
    assert ("cpuset-cpus=2,3" in action["argv"]) == resource_supported
    assert bool(plan["warnings"]) != resource_supported
    assert os.environ["DOCKER_BUILDKIT"] == "0"

    calls.clear()
    cli.run(args)
    assert calls[-1] == (action["argv"], "1")
    assert os.environ["DOCKER_BUILDKIT"] == "0"


def test_record_only_host_probes_executed_during_this_invocation(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.delenv("GIT_DIR", raising=False)
    monkeypatch.delenv("GIT_INDEX_FILE", raising=False)
    monkeypatch.setattr(holohub, "get_holohub_root", lambda: tmp_path)
    monkeypatch.setattr(sdk.shutil, "which", lambda _name: "/bin/nvidia-smi")
    revision = ("git", "--git-dir=.git", "--work-tree=.", "rev-parse", "--short=12", "HEAD")
    outputs = {
        ("nvidia-smi", "--query-gpu=name", "--format=csv,noheader"): "NVIDIA H100",
        ("/bin/nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"): "9.0",
        ("git", "rev-parse", "--local-env-vars"): "GIT_DIR\nGIT_INDEX_FILE",
        revision: "deadbeef1234",
    }
    monkeypatch.setattr(subprocess, "check_output", lambda argv, **kwargs: outputs[tuple(argv)])
    sdk.get_gpu_name.cache_clear()
    try:
        with capture_build_plan() as plan:
            assert sdk.get_gpu_name() == "NVIDIA H100"
            assert sdk.get_compute_capacity() == "9.0"
            assert holohub.get_git_short_sha() == "deadbeef1234"
        assert [step.argv for step in plan.steps] == [list(argv) for argv in outputs]
        assert all(step.role == "probe" for step in plan.steps)
        assert all(step.cwd == str(tmp_path) for step in plan.steps if step.argv[0] == "git")
        with capture_build_plan() as second:
            assert sdk.get_gpu_name() == "NVIDIA H100"
            assert holohub.get_git_short_sha() == "deadbeef1234"
        # Cache the environment variable names, never the project revision.
        assert [step.argv for step in second.steps] == [list(revision)]
    finally:
        sdk.get_gpu_name.cache_clear()
