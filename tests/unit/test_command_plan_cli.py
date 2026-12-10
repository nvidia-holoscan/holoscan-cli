# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exercise structured previews and Bash replay against a recording Docker executable."""

import json
import os
import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from holoscan_cli import __file__ as cli_file


def invoke(*arguments):
    return subprocess.run(
        [sys.executable, "-m", "holoscan_cli", "build-container", *arguments],
        text=True,
        capture_output=True,
    )


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "project's build files"
    shutil.copytree(Path(__file__).parents[1] / "fixtures/holohub_smoke", root)
    monkeypatch.chdir(root)
    log = tmp_path / "docker.jsonl"
    docker = tmp_path / "recording docker"
    docker.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["DOCKER_TEST_LOG"], "a") as log:
    print(json.dumps([sys.argv, os.getcwd(), os.environ["DOCKER_BUILDKIT"]]), file=log)
if sys.argv[1:] == ["buildx", "version"]:
    sys.exit(int(os.environ.get("DOCKER_TEST_BUILDX_EXIT", "0")))
if sys.argv[1:] == ["build", "--help"]:
    print("--resource")
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    for name in list(os.environ):
        if name.startswith("HOLOSCAN_CLI_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PYTHONPATH", str(Path(cli_file).resolve().parents[1]))
    monkeypatch.setenv("HOLOSCAN_CLI_ROOT", str(root))
    monkeypatch.setenv("HOLOSCAN_CLI_DOCKER_EXE", str(docker))
    monkeypatch.setenv("DOCKER_TEST_LOG", str(log))
    monkeypatch.setenv("DOCKER_BUILDKIT", "0")
    (root / "Dockerfile").touch()
    return root


def docker_calls():
    log = Path(os.environ["DOCKER_TEST_LOG"])
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    log.write_text("")
    return calls


def read_plan(result):
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    schema = files("holoscan_cli").joinpath("command_plan.schema.json").read_text()
    Draft202012Validator(json.loads(schema)).validate(payload)
    return payload


def test_preview_and_shell_match_the_build_and_extra_layers(project, tmp_path, monkeypatch):
    setup = project / "setup scripts"
    setup.mkdir()
    (setup / "coverage.sh").touch()
    monkeypatch.setenv("HOLOSCAN_CLI_SETUP_SCRIPTS_DIR", str(setup))
    dockerfile = project / "Dockerfile for 'development'"
    dockerfile.touch()
    args = [
        "smoke_app",
        "--docker-file",
        str(dockerfile),
        "--img",
        "example:plan",
        "--base-img",
        "example/base:latest",
        "--cuda",
        "13",
        "--no-cache",
        "--extra-scripts",
        "coverage",
    ]
    result = invoke(*args, "--dryrun", "--json")
    plan = read_plan(result)
    assert "Effective configuration" in result.stderr
    probes = [step["argv"] for step in plan["steps"] if step["role"] == "probe"]
    planned_probes = [argv for argv in probes if argv[0] == os.environ["HOLOSCAN_CLI_DOCKER_EXE"]]
    assert [call[0] for call in docker_calls()] == planned_probes
    assert planned_probes[0][1:] == ["buildx", "version"]
    assert all(argv[1:] in (["buildx", "version"], ["build", "--help"]) for argv in planned_probes)
    actions = [step for step in plan["steps"] if step["role"] == "action"]
    assert len(actions) == 2
    assert "--no-cache" in actions[0]["argv"]
    assert "SCRIPT=setup scripts/coverage.sh" in actions[1]["argv"]
    assert all(step["environment"] == {"DOCKER_BUILDKIT": "1"} for step in actions)
    expected = [[step["argv"], step["cwd"], "1"] for step in actions]

    shell = invoke(*args, "--dryrun", "--shell")
    assert shell.returncode == 0, shell.stderr
    assert shell.stdout == plan["replay"]["script"]
    assert [call[0] for call in docker_calls()] == planned_probes
    subprocess.run(["bash"], input=shell.stdout, text=True, check=True, cwd=tmp_path)
    assert docker_calls() == expected

    actual = invoke(*args)
    assert actual.returncode == 0, actual.stderr
    assert [call for call in docker_calls() if call[0] not in planned_probes] == expected


def test_all_raw_option_layers_are_hidden(project, monkeypatch):
    metadata = project / "applications/smoke_app/metadata.json"
    app = json.loads(metadata.read_text())
    app["application"]["modes"] = {
        "dev": {"build": {"docker_build_args": ["--label", "mode=mode-value"]}}
    }
    metadata.write_text(json.dumps(app))
    (project / "pyproject.toml").write_text(
        '[tool.holoscan]\ndocker-build-args = ["--label", "project=project-value"]\n'
    )
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS", "--label env=env-value")
    args = [
        "smoke_app",
        "dev",
        "--img",
        "example:plan",
        "--base-img",
        "example/base:latest",
        "--build-args=--build-arg CUSTOM=cli-value",
        "--",
        "--label=tail=trailing value",
    ]
    for fmt in ("--json", "--shell"):
        result = invoke("--dryrun", fmt, *args)
        for value in ("mode-value", "project-value", "env-value", "cli-value", "trailing value"):
            assert value not in result.stdout + result.stderr
        if fmt == "--json":
            plan = read_plan(result)
            assert plan["replay"]["script"] is None
            assert plan["replay"]["unavailable_reason"] == "hidden_build_options"
            action = plan["steps"][-1]
            assert action["redacted"] is True
            assert "<9 configured Docker build option token(s) hidden>" in action["argv"]
        else:
            assert result.returncode == 1
            assert result.stdout == ""
            assert "Docker build options are hidden" in result.stderr

    actual = invoke(*args)
    assert actual.returncode == 0, actual.stderr
    argv = docker_calls()[-1][0]
    values = [
        "project=project-value",
        "mode=mode-value",
        "env=env-value",
        "CUSTOM=cli-value",
        "--label=tail=trailing value",
    ]
    assert [token for token in argv if token in values] == values


def test_failed_buildx_and_late_script_validation_leave_stdout_empty(project, monkeypatch):
    args = ["--dryrun", "--json", "--base-img", "example/base:latest", "--img", "example:plan"]
    monkeypatch.setenv("DOCKER_TEST_BUILDX_EXIT", "19")
    missing = invoke(*args)
    assert missing.returncode == 19
    assert missing.stdout == ""
    assert "Docker Buildx check failed (exit 19)" in missing.stderr
    monkeypatch.delenv("DOCKER_TEST_BUILDX_EXIT")
    late = invoke(*args, "--extra-scripts", "missing-script")
    assert late.returncode == 1
    assert late.stdout == ""
    assert "missing-script.sh not found" in late.stderr
    assert all(
        call[0][1:] in (["buildx", "version"], ["build", "--help"]) for call in docker_calls()
    )


def test_plain_preview_works_without_docker(project, monkeypatch):
    monkeypatch.setenv("HOLOSCAN_CLI_DOCKER_EXE", str(project / "absent"))
    result = invoke("--dryrun", "--base-img", "example/base:latest", "--img", "example:plan")
    assert result.returncode == 0, result.stderr
    assert "[dryrun]" in result.stdout
    assert not Path(os.environ["DOCKER_TEST_LOG"]).exists()
