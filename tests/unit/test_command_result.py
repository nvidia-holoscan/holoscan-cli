# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exercise real dispatch and file-descriptor inheritance without a Docker daemon."""

import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from holoscan_cli.command_result import CommandResult

FIXTURE = Path(__file__).parents[1] / "fixtures/holohub_smoke"
OLD = "sha256:" + "1" * 64
NEW = "sha256:" + "2" * 64


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project copy"
    shutil.copytree(FIXTURE, root)
    (root / "build/smoke_app").mkdir(parents=True)
    return root


def cli_environment(**options):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HOLOSCAN_")}
    env.update(
        PYTHONPATH=str(Path(__file__).resolve().parents[2] / "src"),
        HOLOSCAN_CLI_BASE_SDK_VERSION="5.0.0",
        HOLOSCAN_CLI_DEFAULT_CUDA_VERSION="13",
        **options,
    )
    return env


def invoke(project, *argv, **options):
    return subprocess.run(
        [sys.executable, "-m", "holoscan_cli", argv[0], "--json", *argv[1:]],
        cwd=project,
        env=cli_environment(**options),
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("code", [0, 9])
def test_local_run_keeps_child_output_off_stdout(project, code):
    script = f'import os; os.write(1, b"application output"); raise SystemExit({code})'
    metadata = project / "applications/smoke_app/metadata.json"
    data = json.loads(metadata.read_text())
    data["application"]["run"]["command"] = f"python -c '{script}'"
    metadata.write_text(json.dumps(data))
    proc = invoke(project, "run", "smoke_app", "--local", "--no-local-build")
    assert proc.returncode == code, proc.stderr
    report = json.loads(proc.stdout)
    assert report["exit_code"] == code
    assert report["build_dir"] == str(project / "build/smoke_app")
    assert report["image"] is report["image_id"] is None
    assert "application output" in proc.stderr


@pytest.fixture
def terminal():
    # Give only this subprocess a controlling terminal. Stdout and stderr
    # remain separate pipes, as when the report and logs go to files.
    launcher = """
import fcntl, os, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)
os.execv(sys.executable, [sys.executable, "-m", "holoscan_cli", *sys.argv[1:]])
"""
    master, slave = os.openpty()
    try:
        yield [sys.executable, "-c", launcher], master, slave
    finally:
        os.close(master)
        os.close(slave)


def test_local_json_preserves_the_foreground_terminal(project, terminal):
    launcher, master, slave = terminal
    prompt = """
import os
with open("/dev/tty") as terminal:
    assert os.tcgetpgrp(terminal.fileno()) == os.getpgrp()
    print("response", terminal.readline().strip())
"""
    metadata = project / "applications/smoke_app/metadata.json"
    data = json.loads(metadata.read_text())
    data["application"]["run"]["command"] = shlex.join([sys.executable, "-c", prompt])
    metadata.write_text(json.dumps(data))
    os.write(master, b"accepted\n")
    proc = subprocess.run(
        [*launcher, "run", "smoke_app", "--local", "--no-local-build", "--json"],
        cwd=project,
        env=cli_environment(),
        stdin=slave,
        start_new_session=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["exit_code"] == 0
    assert "response accepted" in proc.stderr


def wait_until_ready(proc, project):
    deadline = time.monotonic() + 10
    while not (project / "ready").exists() and proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.02)


@pytest.mark.parametrize("stage", ["configure", "application"])
def test_local_json_suspends_and_resumes_with_the_terminal(project, terminal, stage):
    launcher, master, slave = terminal
    prompt = """
import os
from pathlib import Path
with open("/dev/tty") as terminal:
    Path("ready").write_text(str(os.getpid()))
    print("resumed", terminal.readline().strip())
    assert os.tcgetpgrp(terminal.fileno()) == os.getpgrp()
"""
    if stage == "configure":
        cmake = project / "cmake"
        cmake.write_text(f"""#!{sys.executable}
import sys
if sys.argv[1] == "--build":
    sys.exit(0)
assert "-DVALUE=one *; two" in sys.argv
{prompt}
""")
        cmake.chmod(0o755)
        flags = ["--configure-args=-DVALUE=one *; two"]
    else:
        metadata = project / "applications/smoke_app/metadata.json"
        data = json.loads(metadata.read_text())
        data["application"]["run"]["command"] = shlex.join([sys.executable, "-c", prompt])
        metadata.write_text(json.dumps(data))
        flags = ["--no-local-build"]
    with subprocess.Popen(
        [*launcher, "run", "smoke_app", "--local", *flags, "--json"],
        cwd=project,
        env=cli_environment(PATH=f"{project}:{os.environ['PATH']}"),
        stdin=slave,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            ready = project / "ready"
            wait_until_ready(proc, project)
            assert ready.exists(), proc.stderr.read() if proc.poll() is not None else "Timed out"
            deadline = time.monotonic() + 5
            os.write(master, b"\x1a")  # Ctrl-Z in the foreground process group
            while time.monotonic() < deadline:
                pid, status = os.waitpid(proc.pid, os.WUNTRACED | os.WNOHANG)
                if pid:
                    assert os.WIFSTOPPED(status)
                    break
                time.sleep(0.02)
            else:
                pytest.fail(f"The CLI did not suspend during {stage}")
            assert os.tcgetpgrp(master) == proc.pid
            proc.send_signal(signal.SIGCONT)
            os.write(master, b"accepted\n")
            stdout, stderr = proc.communicate(timeout=5)
        finally:
            if proc.poll() is None:
                if ready.exists():
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(int(ready.read_text()), signal.SIGKILL)
                proc.kill()
    assert proc.returncode == 0, stderr
    assert json.loads(stdout)["exit_code"] == 0
    assert "resumed accepted" in stderr


def test_local_ctest_cancellation_reaches_descendants_with_terminal(project, terminal):
    launcher, _, slave = terminal
    ctest = project / "ctest"
    ctest.write_text(f"""#!{sys.executable}
import os, signal, sys, time
from pathlib import Path
if os.fork():
    os.wait()
    sys.exit(0)
def stopped(sig, frame):
    Path("stopped").touch()
    sys.exit(128 + sig)
signal.signal(signal.SIGTERM, stopped)
signal.signal(signal.SIGHUP, signal.SIG_IGN)
Path("ready").touch()
time.sleep(3)
""")
    ctest.chmod(0o755)
    with subprocess.Popen(
        [*launcher, "test", "smoke_app", "--local", "--no-xvfb", "--json"],
        cwd=project,
        env=cli_environment(PATH=f"{project}:{os.environ['PATH']}"),
        stdin=slave,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        wait_until_ready(proc, project)
        proc.terminate()
        stdout, stderr = proc.communicate(timeout=10)
    assert proc.returncode == 143, stderr
    assert json.loads(stdout)["exit_code"] == 143
    assert (project / "stopped").exists()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("docker_run", [False, True])
def test_cancelling_only_the_cli_stops_the_app_and_reports_status(project, docker_run, sig):
    runner = project / "runner"
    runner.write_text(f"""#!{sys.executable}
import signal, sys, time
from pathlib import Path
cmd = sys.argv[1:]
if cmd and cmd[0] == "stop":
    Path("stopped").write_text(cmd[-1])
    sys.exit(0)
if cmd and cmd[0] != "run":
    sys.exit(0)
if cmd:
    Path(cmd[cmd.index("--cidfile")+1]).write_text("abc123")
else:
    def stop(sig, frame):
        Path("stopped").write_text("local")
        sys.exit(128 + sig)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
Path("ready").touch()
time.sleep(5)
""")
    runner.chmod(0o755)
    metadata = project / "applications/smoke_app/metadata.json"
    data = json.loads(metadata.read_text())
    data["application"]["run"]["command"] = "./runner"
    metadata.write_text(json.dumps(data))
    env = cli_environment(HOLOSCAN_CLI_DOCKER_EXE=str(runner))
    args = (
        ["--no-docker-build", "--img", "app:ci", "--docker-opts=--runtime=runc"]
        if docker_run
        else ["--local"]
    )
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "holoscan_cli",
            "run",
            "smoke_app",
            "--json",
            "--no-local-build",
            *args,
        ],
        cwd=project,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        wait_until_ready(proc, project)
        proc.send_signal(sig)
        stdout, stderr = proc.communicate(timeout=10)
    assert proc.returncode == 128 + sig, stderr
    assert json.loads(stdout)["exit_code"] == 128 + sig
    assert (project / "stopped").read_text() == ("abc123" if docker_run else "local")


@pytest.mark.parametrize("ctrl_c", [False, True], ids=["sigterm", "terminal-ctrl-c"])
@pytest.mark.parametrize(
    "command, stage",
    [("run", "configure"), ("run", "compile"), ("run", "docker"), ("test", "docker")],
)
def test_json_cancellation_stops_build_before_launch(project, terminal, command, stage, ctrl_c):
    launcher, master, slave = terminal
    metadata = project / "applications/smoke_app/metadata.json"
    data = json.loads(metadata.read_text())
    data["application"]["run"]["command"] = "touch launched"
    metadata.write_text(json.dumps(data))
    tool = project / ("docker" if stage == "docker" else "cmake")
    tool.write_text(f"""#!{sys.executable}
import signal, sys, time
from pathlib import Path
cmd = sys.argv[1:]
if cmd[0] == "run":
    Path("launched").touch()
if "{stage}" == "configure" and cmd[0] == "--build":
    Path("compiled").touch()
    sys.exit(0)
if "{stage}" == "docker" and cmd[0] != "build":
    sys.exit(0)
if "{stage}" == "compile" and cmd[0] != "--build":
    sys.exit(0)
def stopped(sig, frame):
    Path("stopped").touch()
    sys.exit(0)  # Even a graceful shutdown must cancel the next step.
signal.signal(signal.SIGTERM, stopped)
signal.signal(signal.SIGINT, stopped)
Path("ready").touch()
time.sleep(3)
""")
    tool.chmod(0o755)
    env = cli_environment(PATH=f"{project}:{os.environ['PATH']}")
    flags = (
        ["--local"] if stage != "docker" else ["--img", "app:ci", "--docker-opts=--runtime=runc"]
    )
    cli = launcher if ctrl_c else [sys.executable, "-m", "holoscan_cli"]
    with subprocess.Popen(
        [*cli, command, "smoke_app", "--json", *flags],
        cwd=project,
        env=env,
        stdin=slave if ctrl_c else None,
        start_new_session=ctrl_c,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        wait_until_ready(proc, project)
        if ctrl_c:
            os.write(master, b"\x03")
        else:
            proc.terminate()
        stdout, stderr = proc.communicate(timeout=10)
    assert (project / "stopped").exists(), stderr
    assert not (project / "compiled").exists()
    assert not (project / "launched").exists()
    assert proc.returncode == json.loads(stdout)["exit_code"] == (130 if ctrl_c else 143)


@pytest.fixture
def docker(project):
    executable = project / "docker"
    executable.write_text(f"""#!{sys.executable}
import os, sys
from pathlib import Path
cmd = sys.argv[1:]
image = Path(".built")
if cmd[:2] == ["image", "inspect"]:
    ref = cmd[-1]
    if ref == "{OLD}" and image.exists():
        print("{OLD} []")
    elif image.exists():
        print('{NEW} ["app:ci", "app:second"]')
    else:
        print('{OLD} ["app:ci"]')
elif cmd[0] == "build":
    print("build output without image hashes")
    if "BUILD_FAILURE" in os.environ:
        sys.exit(7)
    image.touch()
elif cmd[0] == "run":
    print("runner output")
    if "--pull=always" in cmd or "--pull" in cmd:
        image.touch()
    sys.exit(8)
""")
    executable.chmod(0o755)
    return {"HOLOSCAN_CLI_DOCKER_EXE": str(executable)}


@pytest.mark.parametrize("cmd", ["run", "test"])
def test_reports_selected_image_and_displaced_id_on_runner_failure(project, docker, cmd):
    proc = invoke(
        project, cmd, "smoke_app", "--img", "app:ci", "--docker-opts=--runtime=runc", **docker
    )
    assert proc.returncode == 8, proc.stderr
    report = json.loads(proc.stdout)
    assert report["exit_code"] == 8
    assert report["image"] == "app:ci"
    assert report["image_id"] == NEW
    assert report["image_tags"] == ["app:ci", "app:second"]
    assert report["untagged_image_ids"] == [OLD]
    assert "build output" in proc.stderr and "runner output" in proc.stderr


@pytest.mark.parametrize("cmd", ["run", "test"])
def test_build_failure_still_emits_a_result(project, docker, cmd):
    proc = invoke(project, cmd, "smoke_app", "--img", "app:ci", BUILD_FAILURE="1", **docker)
    report = json.loads(proc.stdout)
    assert proc.returncode == report["exit_code"] == 7
    assert report["image_id"] is None
    assert report["untagged_image_ids"] == []
    assert "runner output" not in proc.stderr
    if cmd == "test":
        assert not report["results_available"]
        assert report["tests"] == []


@pytest.mark.parametrize("pull", ["--pull=always", "--pull always"])
def test_forced_pull_reports_updated_image(project, docker, pull):
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--img",
        "app:ci",
        "--no-docker-build",
        f"--docker-opts=--runtime=runc {pull}",
        **docker,
    )
    assert proc.returncode == 8, proc.stderr
    report = json.loads(proc.stdout)
    assert report["image_id"] == NEW
    assert report["image_tags"] == ["app:ci", "app:second"]


def test_prebuilt_image_does_not_report_displaced_tags(project, docker):
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--img",
        "app:ci",
        "--no-docker-build",
        "--docker-opts=--runtime=runc",
        **docker,
    )
    report = json.loads(proc.stdout)
    assert report["image_id"] == OLD
    assert report["untagged_image_ids"] == []
    assert "build output" not in proc.stderr


@pytest.mark.parametrize("remaining", [["app:kept"], None])
def test_does_not_claim_another_tag_or_missing_image_is_untagged(monkeypatch, remaining):
    snapshots = iter([{OLD: ["app:ci"]}, {NEW: ["app:ci"]}, {OLD: remaining} if remaining else {}])
    monkeypatch.setattr("holoscan_cli.command_result._inspect", lambda *_: next(snapshots))
    report = CommandResult("run", "app")
    report.before_build("docker", ["app:ci"])
    report.before_run("docker", "app:ci")
    assert report.payload(0)["untagged_image_ids"] == []


@pytest.mark.parametrize("cmd", ["run", "test"])
def test_container_preview_records_configuration_and_actions_without_docker(project, cmd):
    executable = project / "docker"
    executable.write_text("#!/bin/sh\ntouch docker-called\nexit 1\n")
    executable.chmod(0o755)
    mount = project / "input files"
    mount.mkdir()
    proc = invoke(
        project,
        cmd,
        "smoke_app",
        "--dryrun",
        "--verbose",
        "--img",
        "app:ci",
        "--base-img",
        "base:ci",
        "--forward-env",
        "MY_TOKEN",
        "--add-volume",
        str(mount),
        HOLOSCAN_CLI_DOCKER_EXE=str(executable),
        MY_TOKEN="secret-value",
    )
    assert proc.returncode == 0, proc.stderr
    assert "secret-value" not in proc.stdout + proc.stderr
    assert not (project / "docker-called").exists()
    plan = json.loads(proc.stdout)
    assert plan["dryrun"] is True and "exit_code" not in plan
    assert plan["image"] == "app:ci"
    assert plan["configuration"]["base_image"]["value"] == "base:ci"
    assert plan["configuration"]["run_image"]["source"] == "command line (--img)"
    assert plan["configuration"]["project_root"]["value"] == str(project)
    build, run = plan["steps"]
    assert build["kind"] == "docker_build"
    assert build["argv"][:2] == [str(executable), "build"]
    assert "BASE_IMAGE=base:ci" in build["argv"]
    assert build["tags"] == ["app:ci"]
    assert build["environment"] == {"DOCKER_BUILDKIT": "1"}
    assert run["kind"] == "docker_run"
    assert run["argv"][:2] == [str(executable), "run"]
    assert run["image"] == plan["image"]
    assert run["environment"]["MY_TOKEN"] is None
    assert run["environment"]["HOLOSCAN_CLI_BUILD_LOCAL"] == "1"
    assert f"{mount}:/workspace/volumes/input files" in run["mounts"]
    if cmd == "test":
        assert "--entrypoint=bash" in run["argv"]
        assert "ctest " in run["argv"][-1]
    else:
        assert "run smoke_app" in run["argv"][-1]


def test_preview_preserves_build_layers_and_separate_root_launch(project):
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--dryrun",
        "--img",
        "app:ci",
        "--extra-scripts",
        "coverage",
        "--as-root",
    )
    assert proc.returncode == 0, proc.stderr
    base, layer, builder, app = json.loads(proc.stdout)["steps"]
    assert base["tags"] == ["app:ci", "app:ci-base"]
    assert layer["tags"] == ["app:ci-coverage", "app:ci"]
    assert "build smoke_app" in builder["argv"][-1]
    assert "--no-local-build" in app["argv"][-1]
    assert "0:0" in app["argv"]


@pytest.mark.parametrize("flags", [("--local", "--no-local-build"), ("--no-docker-build",)])
@pytest.mark.parametrize("include", [False, True])
def test_mode_preview_warns_without_printing_run_args(project, flags, include):
    metadata = project / "applications/smoke_app/metadata.json"
    data = json.loads(metadata.read_text())
    data["application"]["modes"] = {"ci": {"run": {"command": "python smoke.py"}}}
    metadata.write_text(json.dumps(data))
    marker = "synthetic-private-marker"
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "ci",
        *flags,
        f"--run-args={marker}",
        "--dryrun",
        *(["--include-args"] if include else []),
    )
    assert proc.returncode == 0, proc.stderr
    assert "will be appended to mode command" in proc.stderr
    assert marker not in proc.stderr
    assert (marker in proc.stdout) == include


@pytest.mark.parametrize("include", [False, True])
def test_raw_preview_values_require_opt_in_and_forwarding_stays_by_name(project, include):
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--dryrun",
        *(["--include-args"] if include else []),
        "--build-args=--build-arg TOKEN=raw-build",
        "--docker-opts=--env NAME=raw-env --mount=type=bind,src=/in,dst=/out",
        "--configure-args=-DKEY=raw-config",
        "--run-args=raw-app",
        "--forward-env",
        "MY_TOKEN",
        "--",
        "raw-tail",
        "-e",
        "NOT_DOCKER=1",
        MY_TOKEN="never-print-this",
        HOLOSCAN_CLI_DEFAULT_DOCKER_BUILD_ARGS="--build-arg DEFAULT=raw-default",
        HOLOSCAN_CLI_FORWARD_ENV="NOT_SET_HERE",
    )
    assert proc.returncode == 0, proc.stderr
    for text in ("raw-default", "raw-build", "raw-env", "raw-config", "raw-app", "raw-tail"):
        assert (text in proc.stdout) == include
        assert text not in proc.stderr
    assert "never-print-this" not in proc.stdout + proc.stderr
    plan = json.loads(proc.stdout)
    config = plan["configuration"]
    assert config["docker_build_options"]["sources"] == ["environment", "command line"]
    assert config["docker_run_options"]["sources"] == ["command line"]
    assert config["cmake_configure_options"]["sources"] == ["command line"]
    assert config["forward_env"] == {
        "names": ["NOT_SET_HERE", "MY_TOKEN"],
        "sources": ["environment", "command line"],
    }
    run = plan["steps"][-1]
    assert "NOT_SET_HERE" not in run["environment"]
    assert "NOT_DOCKER" not in run["environment"]
    if include:
        assert run["environment"]["NAME"] == "raw-env"
        assert "type=bind,src=/in,dst=/out" in run["mounts"]


def test_preview_ignores_option_shaped_docker_operands(project):
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--dryrun",
        "--include-args",
        "--img=app:ci",
        "--build-args=--label '-t=bogus:ci' --no-cache --tag extra:ci",
        "--docker-opts=--label '-v=/fake:/fake' -l '-e=FAKE=1' --label '--mount=bogus' "
        "--read-only -e REAL=1 --volume=/input:/data:ro",
    )
    assert proc.returncode == 0, proc.stderr
    build, run = json.loads(proc.stdout)["steps"]
    assert "-t=bogus:ci" in build["argv"]
    assert build["tags"] == ["extra:ci", "app:ci"]
    assert "-v=/fake:/fake" in run["argv"] and "-e=FAKE=1" in run["argv"]
    assert "/fake:/fake" not in run["mounts"] and "bogus" not in run["mounts"]
    assert "FAKE" not in run["environment"]
    assert run["environment"]["REAL"] == "1"
    assert "/input:/data:ro" in run["mounts"]


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("include", [False, True])
def test_ctest_preview_hides_free_form_values_and_does_not_clear_cache(project, local, include):
    marker = project / "build/smoke_app/keep"
    marker.touch()
    proc = invoke(
        project,
        "test",
        "smoke_app",
        "--dryrun",
        "--clear-cache",
        *(["--include-args"] if include else []),
        "--local" if local else "--no-docker-build",
        "--cmake-options=-DKEY=secret-cmake",
        "--ctest-options=-R secret-ctest",
        "--cdash-url=https://example.com/secret-url",
        "--filter=secret-filter",
        "--site-name=secret-site",
        "--platform-name=secret-platform",
        "--build-name-suffix=secret-suffix",
    )
    assert proc.returncode == 0, proc.stderr
    assert "secret-" not in proc.stderr
    if not include:
        assert "secret-" not in proc.stdout
    plan = json.loads(proc.stdout)
    assert marker.exists()
    assert plan["configuration"]["cmake_configure_options"]["sources"] == ["command line"]
    assert str(project / "build") in plan["cache_dirs_to_remove"]
    (step,) = plan["steps"]
    assert step["kind"] == ("ctest" if local else "docker_run")
    assert "ctest " in step["argv"][-1]
    command = step["argv"][-1]
    for name, value in (
        ("CTEST_TEST_INCLUDE", "secret-filter"),
        ("CTEST_SITE", "secret-site"),
        ("PLATFORM_NAME", "secret-platform"),
        ("TAG", "secret-suffix"),
        ("CTEST_SUBMIT_URL", "https://example.com/secret-url"),
    ):
        expected = value if include else "<hidden>"
        assert f"-D{name}={expected}" in command
    assert ("secret-cmake" in command) == include
    assert ("secret-ctest" in command) == include
    assert not (project / "build-smoke_app").exists()


@pytest.mark.parametrize("include", [False, True])
def test_local_preview_preserves_argv_cwd_and_does_not_build(project, include):
    shutil.rmtree(project / "build")
    proc = invoke(
        project,
        "run",
        "smoke_app",
        "--local",
        "--dryrun",
        "--configure-args=-DKEY=raw-config",
        *(["--include-args"] if include else []),
        "--",
        "one argument",
        "",
        "--flag",
        UNRELATED_TOKEN="never-print-this",
    )
    assert proc.returncode == 0, proc.stderr
    assert not (project / "build").exists()
    assert "never-print-this" not in proc.stdout + proc.stderr
    plan = json.loads(proc.stdout)
    assert plan["configuration"]["execution"]["value"] == "local"
    configure, build, app = plan["steps"]
    assert configure["argv"][0] == "cmake"
    assert ("-DKEY=raw-config" in configure["argv"]) == include
    assert build["argv"][:2] == ["cmake", "--build"]
    assert app["kind"] == "application" and app["cwd"] == str(project)
    assert "PYTHONPATH" in app["environment"]
    assert ("one argument" in proc.stdout) == include
    if include:
        assert app["argv"][-3:] == ["one argument", "", "--flag"]


@pytest.mark.parametrize("flags", [("--include-args",), ("--dryrun", "--incl")])
def test_include_args_requires_explicit_json_preview(project, flags):
    proc = invoke(project, "run", "smoke_app", *flags)
    assert proc.returncode == 2
    assert "--include-args" in proc.stderr
