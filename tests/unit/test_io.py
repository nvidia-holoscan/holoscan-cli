# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import logging
import subprocess

import pytest

from holoscan_cli.utils import io


def test_run_command_display_override_hides_value_without_changing_execution(monkeypatch, capsys):
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(io.subprocess, "run", fake_run)

    io.run_command(
        ["tool", "--token", "secret-value"],
        display_override=["tool", "<configured options hidden>"],
    )

    assert calls == [["tool", "--token", "secret-value"]]
    output = capsys.readouterr().out
    assert "<configured options hidden>" in output
    assert "secret-value" not in output


def test_run_command_missing_sudo_respects_display_override(monkeypatch, capsys):
    monkeypatch.setattr(io.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(io.shutil, "which", lambda _: None)
    cmd = ["tool", "--token", "secret-value"]

    with pytest.raises(SystemExit) as exc:
        io.run_command(cmd, as_root=True, display_override=["tool", "<hidden>"])

    assert exc.value.code == 1
    output = capsys.readouterr().err
    assert "'sudo' is not available" in output
    assert "tool <hidden>" in output
    assert "secret-value" not in output


def test_run_command_as_root_when_already_root_runs_directly(monkeypatch):
    monkeypatch.setattr(io.os, "geteuid", lambda: 0)
    seen = {}

    def fake_run(cmd, check=True, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(io.subprocess, "run", fake_run)

    io.run_command(["apt-get", "update"], as_root=True)

    assert seen["cmd"] == ["apt-get", "update"]  # no sudo prepended as root


def test_run_command_preserves_environment_for_elevated_application(monkeypatch, capsys):
    monkeypatch.setattr(io.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(io.shutil, "which", lambda _: "/usr/bin/sudo")
    seen = {}
    app_env = {
        "PATH": "/home/user/bin:/usr/bin",
        "PYTHONPATH": "/workspace/python",
        "LD_PRELOAD": "/opt/lib/libcamera.so",
        "API_TOKEN": "not-on-the-command-line",
    }

    def fake_run(cmd, check=True, **kwargs):
        seen["cmd"] = cmd
        seen["env"] = kwargs["env"]
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(io.subprocess, "run", fake_run)

    io.run_command(
        ["python3", "app.py"],
        as_root=True,
        preserve_env={"PATH", "PYTHONPATH", "LD_PRELOAD", "API_TOKEN"},
        env=app_env,
    )

    # loader vars go via /usr/bin/env; the rest via --preserve-env, off the argv
    assert seen["cmd"] == [
        "/usr/bin/sudo",
        "-H",
        "--preserve-env=API_TOKEN",
        "/usr/bin/env",
        "LD_PRELOAD=/opt/lib/libcamera.so",
        "PATH=/home/user/bin:/usr/bin",
        "PYTHONPATH=/workspace/python",
        "python3",
        "app.py",
    ]
    assert seen["env"] is app_env
    assert all("not-on-the-command-line" not in arg for arg in seen["cmd"])
    assert "PATH=<preserved>" in capsys.readouterr().out


def test_run_command_flushes_streams_before_subprocess_runs(monkeypatch):
    events = []

    class _Stream:
        def __init__(self, name):
            self.name = name

        def write(self, _text):
            return 0

        def flush(self):
            events.append(f"flush:{self.name}")

        def isatty(self):
            return False

    monkeypatch.setattr(io.sys, "stdout", _Stream("stdout"))
    monkeypatch.setattr(io.sys, "stderr", _Stream("stderr"))

    def fake_run(cmd, **_kwargs):
        events.append("subprocess.run")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(io.subprocess, "run", fake_run)

    io.run_command(["echo", "hi"])

    assert events == ["flush:stdout", "flush:stderr", "subprocess.run"]


def test_fatal_prints_clean_error_without_backtrace_by_default(monkeypatch, capsys):
    monkeypatch.setenv("NO_COLOR", "1")
    root_logger = logging.getLogger()
    old_level = root_logger.level
    root_logger.setLevel(logging.INFO)
    try:
        with pytest.raises(SystemExit) as exc:
            io.fatal("Mode 'bad' not found.")
    finally:
        root_logger.setLevel(old_level)

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Error: Mode 'bad' not found.\n"
    assert "Backtrace:" not in captured.err


def test_fatal_supports_custom_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("NO_COLOR", "1")
    root_logger = logging.getLogger()
    old_level = root_logger.level
    root_logger.setLevel(logging.WARNING)
    try:
        with pytest.raises(SystemExit) as exc:
            io.fatal("Invalid option", exit_code=2)
    finally:
        root_logger.setLevel(old_level)

    assert exc.value.code == 2
    assert capsys.readouterr().err == "Error: Invalid option\n"


def test_fatal_includes_caller_backtrace_at_debug_log_level(monkeypatch, capsys):
    monkeypatch.setenv("NO_COLOR", "1")
    root_logger = logging.getLogger()
    old_level = root_logger.level
    root_logger.setLevel(logging.DEBUG)
    try:
        with pytest.raises(SystemExit) as exc:
            io.fatal("Something went wrong")
    finally:
        root_logger.setLevel(old_level)

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Error: Something went wrong\n" in err
    assert "Backtrace: ..." in err
    assert "test_fatal_includes_caller_backtrace_at_debug_log_level" in err
    assert "traceback.extract_stack" not in err
