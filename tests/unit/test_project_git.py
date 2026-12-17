# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Exercise the same checkout boundary for Docker tags and diagnostics."""

import os
import shutil
import subprocess

import pytest

from holoscan_cli import status
from holoscan_cli.command_plan import capture_build_plan
from holoscan_cli.utils import env_info, holohub


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    if not shutil.which("git"):
        pytest.skip("Git is unavailable")
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_COMMON_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q", "-b", "workspace")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.org")
    (tmp_path / "tracked").write_text("original")
    git("add", "tracked")
    git("commit", "-q", "--no-gpg-sign", "-m", "fixture")
    return git


def test_source_copy_ignores_enclosing_workspace(tmp_path, workspace, monkeypatch, capsys):
    project = tmp_path / "copy"
    project.mkdir()
    monkeypatch.setattr(holohub, "get_holohub_root", lambda: project)
    with capture_build_plan() as plan:
        assert holohub.get_current_branch_slug() == "latest"
        assert holohub.get_git_short_sha() == "latest"
    assert plan.steps == []
    assert [warning["code"] for warning in plan.warnings] == ["probe_fallback_used"] * 2
    assert status.collect_git_info(project) is None
    assert env_info.gather_git_info(project) is None
    env_info.collect_git_info(project)
    assert "Git information not available" in capsys.readouterr().out


def test_detached_checkout_keeps_revision_and_only_falls_back_for_branch(
    tmp_path, workspace, monkeypatch
):
    workspace("checkout", "-q", "--detach")
    sha = workspace("rev-parse", "--short=12", "HEAD")
    monkeypatch.setattr(holohub, "get_holohub_root", lambda: tmp_path)

    with capture_build_plan() as plan:
        assert holohub.get_git_short_sha() == sha
        assert holohub.get_current_branch_slug() == "latest"
    assert len(plan.warnings) == 1
    assert "Git branch" in plan.warnings[0]["message"]
    assert all(step.cwd == str(tmp_path) for step in plan.steps)


def test_recorded_git_probe_clears_inherited_settings_by_name(tmp_path, workspace, monkeypatch):
    monkeypatch.setattr(holohub, "get_holohub_root", lambda: tmp_path)
    names = ("GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR")
    for name in names:
        monkeypatch.setenv(name, str(tmp_path / f"foreign-{name}"))

    with capture_build_plan() as plan:
        assert holohub.get_current_branch_slug() == "workspace"

    probe = plan.steps[-1]
    for name in names:
        assert name in probe.argv
        assert os.environ[name] not in probe.argv
    branch = subprocess.check_output(
        probe.argv, cwd=probe.cwd, env={**os.environ, **probe.environment}, text=True
    )
    assert branch.strip() == "workspace"


def test_linked_worktree_uses_its_own_branch_index_and_objects(tmp_path, workspace, monkeypatch):
    project = tmp_path / "project"
    workspace("worktree", "add", "-q", "-b", "topic", str(project))
    sha = workspace("rev-parse", "--short=12", "HEAD")
    monkeypatch.setattr(holohub, "get_holohub_root", lambda: project)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))
    alternate_index = str(tmp_path / "empty.index")
    monkeypatch.setenv("GIT_INDEX_FILE", alternate_index)
    workspace("read-tree", "--empty")
    foreign_objects = tmp_path / "foreign-objects"
    foreign_objects.mkdir()
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(foreign_objects))
    assert holohub.get_current_branch_slug() == "topic"
    assert holohub.get_git_short_sha() == sha
    assert status.collect_git_info(project).branch == "topic"
    assert env_info.gather_git_info(project)["branch"] == "topic"
    assert not status.collect_git_info(project).dirty
    assert env_info.gather_git_info(project)["modified"] == []
    (project / "tracked").write_text("changed")
    assert status.collect_git_info(project).dirty
    assert env_info.gather_git_info(project)["modified"] == ["M tracked"]
    assert os.environ["GIT_INDEX_FILE"] == alternate_index
    assert os.environ["GIT_OBJECT_DIRECTORY"] == str(foreign_objects)
