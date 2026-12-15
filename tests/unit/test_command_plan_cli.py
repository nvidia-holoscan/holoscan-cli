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
from holoscan_cli.utils.json_output import SCHEMA_VERSION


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

record = [sys.argv, os.getcwd(), os.environ["DOCKER_BUILDKIT"]]
for name in os.environ.get("DOCKER_TEST_RECORD_ENV", "").split():
    record.append(os.environ.get(name))
with open(os.environ["DOCKER_TEST_LOG"], "a") as log:
    print(json.dumps(record), file=log)
if sys.argv[1:] == ["buildx", "version"]:
    print(os.environ.get("DOCKER_TEST_BUILDX_STDERR", ""), file=sys.stderr)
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
    assert payload["schema_version"] == SCHEMA_VERSION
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


@pytest.fixture
def configured_build(project, monkeypatch):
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
    monkeypatch.setenv("FROM_HOST", "host-only-value")
    return [
        "smoke_app",
        "dev",
        "--img",
        "example:plan",
        "--base-img",
        "example/base:latest",
        "--build-args=--build-arg CUSTOM=cli-value --build-arg FROM_HOST",
        "--",
        "--progress",
        "plain",
        "--label=tail=trailing value",
    ]


def test_all_raw_option_layers_are_hidden_by_default(configured_build):
    for fmt in ("--json", "--shell"):
        result = invoke("--dryrun", fmt, *configured_build)
        for value in ("mode-value", "project-value", "env-value", "cli-value", "trailing value"):
            assert value not in result.stdout + result.stderr
        if fmt == "--json":
            plan = read_plan(result)
            assert plan["replay"]["script"] is None
            assert plan["replay"]["unavailable_reason"] == "hidden_build_options"
            action = plan["steps"][-1]
            assert action["redacted"] is True
            assert "<13 configured Docker build option token(s) hidden>" in action["argv"]
        else:
            assert result.returncode == 1
            assert result.stdout == ""
            assert "Error: Bash replay unavailable" in result.stderr
            assert "Backtrace:" not in result.stderr
            assert "--include-build-args" in result.stderr


def test_abbreviated_flag_cannot_reveal_configured_options(configured_build):
    result = invoke("--dryrun", "--json", "--in", *configured_build)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "env-value" not in result.stderr
    assert not Path(os.environ["DOCKER_TEST_LOG"]).exists()


@pytest.mark.parametrize("fmt", ["--json", "--shell"])
def test_malformed_options_do_not_expose_values_in_diagnostics(project, monkeypatch, fmt):
    monkeypatch.setenv("HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS", "--build-arg TOKEN='private-value")
    result = invoke("--dryrun", fmt, "--base-img", "example/base:latest")
    assert result.returncode == 1
    assert result.stdout == ""
    assert "No closing quotation" in result.stderr
    assert "private-value" not in result.stderr


def test_dash_prefix_hint_does_not_echo_build_options(project):
    result = invoke("--dryrun", "--json", "--build-args", "--build-arg=TOKEN=private-value")
    assert result.returncode == 2
    assert result.stdout == ""
    assert "--build-args=" in result.stderr
    assert "private-value" not in result.stderr


def test_trailing_options_are_reported_as_hidden_cli_values(project):
    result = invoke(
        "--dryrun",
        "--json",
        "--base-img",
        "example/base:latest",
        "--",
        "--label",
        "a=private-value",
    )
    assert read_plan(result)["steps"][-1]["redacted"]
    assert "Docker build options: configured by command line (values hidden)" in result.stderr
    assert "private-value" not in result.stdout + result.stderr


def test_include_build_args_replays_every_option_layer(configured_build):
    actual = invoke(*configured_build)
    assert actual.returncode == 0, actual.stderr
    build = docker_calls()[-1]
    values = [
        "project=project-value",
        "mode=mode-value",
        "env=env-value",
        "CUSTOM=cli-value",
        "FROM_HOST",
        "--label=tail=trailing value",
    ]
    assert [token for token in build[0] if token in values] == values

    flags = ["--dryrun", "--include-build-args"]
    result = invoke(*flags, "--json", *configured_build)
    plan = read_plan(result)
    action = plan["steps"][-1]
    assert action["redacted"] is False
    assert action["argv"] == build[0]
    assert plan["replay"]["unavailable_reason"] is None
    shell = invoke(*flags, "--shell", *configured_build)
    assert shell.returncode == 0, shell.stderr
    assert shell.stdout == plan["replay"]["script"]
    assert "host-only-value" not in result.stdout + result.stderr + shell.stdout + shell.stderr
    for value in values:
        assert value not in result.stderr + shell.stderr + actual.stdout + actual.stderr
    assert all(
        call[0][1:] in (["buildx", "version"], ["build", "--help"]) for call in docker_calls()
    )
    subprocess.run(["bash"], input=shell.stdout, text=True, check=True)
    assert docker_calls() == [build]


@pytest.mark.parametrize("root", [None, "."])
def test_replay_preserves_project_defaults_for_name_only_build_args(project, monkeypatch, root):
    if root is None:
        monkeypatch.delenv("HOLOSCAN_CLI_ROOT")
    else:
        monkeypatch.setenv("HOLOSCAN_CLI_ROOT", root)
    (project / "pyproject.toml").write_text(
        '[tool.holoscan]\ncuda = 13\nworkspace-name = "default"\n'
    )
    monkeypatch.setenv("HOLOSCAN_CLI_WORKSPACE_NAME", "host-only-value")
    names = [
        "HOLOSCAN_CLI_ROOT",
        "HOLOSCAN_CLI_DEFAULT_CUDA_VERSION",
        "HOLOSCAN_CLI_WORKSPACE_NAME",
    ]
    monkeypatch.setenv("DOCKER_TEST_RECORD_ENV", " ".join(names))
    args = ["smoke_app", "--base-img", "example/base:latest", "--"]
    for name in names:
        args.extend(["--build-arg", name])

    result = invoke("--dryrun", "--json", "--include-build-args", *args)
    plan = read_plan(result)
    assert "host-only-value" not in result.stdout
    for step in plan["steps"]:
        assert step["environment"]["HOLOSCAN_CLI_ROOT"] == str(project)
        assert step["environment"]["HOLOSCAN_CLI_DEFAULT_CUDA_VERSION"] == "13"
        assert "HOLOSCAN_CLI_WORKSPACE_NAME" not in step["environment"]
    docker_calls()
    subprocess.run(["bash"], input=plan["replay"]["script"], text=True, check=True)
    replay = docker_calls()
    actual = invoke(*args)
    assert actual.returncode == 0, actual.stderr
    build = docker_calls()[-1]
    assert build[3:] == [str(project), "13", "host-only-value"]
    assert replay == [build]


@pytest.mark.parametrize(
    ("flags", "detail"),
    [
        ([], "docker: permission denied"),
        (["--dryrun", "--json"], "docker: buildx is unavailable"),
        (["--dryrun", "--shell"], ""),
    ],
)
def test_failed_buildx_reports_docker_error_and_install_hint(project, monkeypatch, flags, detail):
    monkeypatch.setenv("DOCKER_TEST_BUILDX_EXIT", "19")
    monkeypatch.setenv("DOCKER_TEST_BUILDX_STDERR", detail)
    result = invoke(*flags, "--base-img", "example/base:latest", "--img", "example:plan")
    assert result.returncode == 19
    if flags:
        assert result.stdout == ""
    assert "Error: Docker Buildx check failed (exit 19)" in result.stderr
    assert "Backtrace:" not in result.stderr
    if detail:
        assert detail in result.stderr
        assert detail not in result.stdout
    assert "docker-buildx-plugin" in result.stderr
    assert (
        "https://docs.docker.com/engine/install/ubuntu/#install-using-the-repository"
        in result.stderr
    )
    assert [call[0][1:] for call in docker_calls()] == [["buildx", "version"]]


def test_late_script_validation_leaves_stdout_empty(project):
    late = invoke(
        "--dryrun",
        "--json",
        "--base-img",
        "example/base:latest",
        "--img",
        "example:plan",
        "--extra-scripts",
        "missing-script",
    )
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
