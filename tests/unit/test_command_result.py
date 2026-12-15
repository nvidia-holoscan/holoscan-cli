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
        [sys.executable, "-m", "holoscan_cli", *argv, "--json"],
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
