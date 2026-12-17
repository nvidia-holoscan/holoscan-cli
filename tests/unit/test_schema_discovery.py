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

import json

import pytest

from holoscan_cli.metadata.gather_metadata import gather_metadata
from holoscan_cli.metadata.utils import resolve_project_schema
from holoscan_cli.project_context import discover_project_context


@pytest.mark.parametrize("prefix", ["holoscan", "holohub"])
def test_recognizes_project_aliases(prefix):
    assert (
        resolve_project_schema({"$schema": f"urn:{prefix}:package:v1", "package": {}}) == "package"
    )


@pytest.mark.parametrize(
    "entry",
    [
        {},
        None,
        {"package": None},
        {"application": {}, "module": {}},
        {"gxf_extension": {"name": "legacy"}},
        {"$schema": "https://example.org/inventory.json", "name": "library", "publish": ["source"]},
    ],
)
def test_foreign_metadata_is_silent(tmp_path, caplog, entry):
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(entry))
    assert gather_metadata([path]) == []
    assert not caplog.records


def test_mixed_array_and_unsupported_schema(tmp_path, caplog):
    path = tmp_path / "metadata.json"
    path.write_text(
        json.dumps(
            [
                {"package": {}},
                {"$schema": "urn:holoscan:package:v999", "package": {}},
                {"$schema": "urn:holoscan:package:v1", "application": {}},
                {"$schema": "urn:holoscan:package:v1", "package": {}},
            ]
        )
    )
    assert [p["project_type"] for p in gather_metadata([path])] == ["package", "package"]
    assert "supported schemas" in caplog.text
    assert "Invalid project envelope" in caplog.text


def test_unlabeled_projects_are_listed_beside_unrelated_metadata(tmp_path, caplog):
    for name, entry in {
        "applications/app": {"application": {"name": "app"}},
        "gxf_extensions/legacy": {"gxf_extension": {"name": "legacy"}},
        "inventory": {"$schema": "https://example.org/inventory.json", "application": {}},
    }.items():
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name / "metadata.json").write_text(json.dumps(entry))
    assert [p["project_name"] for p in gather_metadata([tmp_path])] == ["app"]
    assert not caplog.records


def test_unlabeled_root_activates_module(tmp_path):
    (tmp_path / "metadata.json").write_text('{"module": {"name": "holoscan-example"}}')
    context = discover_project_context(explicit_root=tmp_path, environ={})
    assert context.kind == "module"


def test_null_schema_is_not_treated_as_omitted():
    assert resolve_project_schema({"$schema": None, "module": {}}) is None


def test_rejected_root_keeps_source_defaults(tmp_path):
    (tmp_path / "metadata.json").write_text(
        '{"$schema": "urn:holoscan:project:v1", "module": {"name": "x"}}'
    )
    (tmp_path / "pyproject.toml").write_text(
        "[tool.holoscan]\nctest-script = 'ci/container.ctest'\n\n"
        "[tool.holoscan.base-images]\nx86_64 = 'registry.example.com/sdk:x86'\n"
    )
    app = tmp_path / "applications/viewer"
    app.mkdir(parents=True)
    (app / "metadata.json").write_text('{"application": {"name": "viewer"}}')
    context = discover_project_context(cwd=app, environ={"HOLOSCAN_CLI_TARGET_ARCH": "x86_64"})
    assert (context.kind, context.root) == ("source", tmp_path)
    assert context.base_image == "registry.example.com/sdk:x86"
    assert any("supported schemas" in warning for warning in context.warnings)


@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"module": {"name": "holoscan-example"}}, "holoscan-example"),
        (
            {"$schema": "urn:holoscan:module:v2", "module": {"name": "holoscan-example"}},
            "holoscan-example",
        ),
        ({"$schema": "https://example.org/inventory.json", "module": {"name": "inventory"}}, None),
    ],
)
def test_standalone_module_lookups_use_schema_recognition(tmp_path, monkeypatch, entry, expected):
    from types import SimpleNamespace

    from holoscan_cli.commands import install, package

    (tmp_path / "metadata.json").write_text(json.dumps(entry))
    cli = SimpleNamespace(
        HOLOHUB_ROOT=tmp_path,
        find_project=lambda name, language=None: {
            "project_type": "module",
            "project_name": "fallback",
        },
    )
    assert install._standalone_module_name(cli) == expected
    monkeypatch.chdir(tmp_path)
    resolved = package._resolve_module_project(cli, project_arg=tmp_path.name, language=None)
    assert resolved["project_name"] == (expected or "fallback")


def test_rejected_module_root_stops_container_lookups(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from holoscan_cli.commands import install, package

    (tmp_path / "metadata.json").write_text(
        '{"$schema": "urn:holoscan:module:v999", "module": {"name": "holoscan-viewer"}}'
    )
    cli = SimpleNamespace(HOLOHUB_ROOT=tmp_path)
    assert install._standalone_module_name(cli) is None
    with pytest.raises(SystemExit):
        install._standalone_module_name(cli, strict=True)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        package._resolve_module_project(cli, project_arg=None, language=None)
    assert "urn:holoscan:module:v999" in capsys.readouterr().err


@pytest.mark.parametrize(
    "entry",
    [
        {"$schema": "https://example.org/inventory.json", "module": {"name": "inventory"}},
        {"gxf_extension": {"name": "legacy"}},
        [{"gxf_extension": {"name": "legacy"}}],
    ],
)
@pytest.mark.parametrize("location", ["metadata.json", "operators/inventory/metadata.json"])
def test_unrelated_metadata_does_not_select_root(tmp_path, entry, location):
    vendor = tmp_path / "vendor"
    (vendor / "cache").mkdir(parents=True)
    (vendor / location).parent.mkdir(parents=True, exist_ok=True)
    (vendor / location).write_text(json.dumps(entry))
    context = discover_project_context(cwd=vendor / "cache", environ={})
    assert context.root != vendor


def test_metadata_array_selects_fallback_root(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "metadata.json").write_text(
        '[{"gxf_extension": {}}, {"package": {"dockerfile": "Dockerfile"}}]'
    )
    context = discover_project_context(cwd=tmp_path / "docs", environ={})
    assert context.root == tmp_path


def test_language_subfolder_apps_mark_source_root(tmp_path):
    for app in ("applications/camera/python", "applications/viewer/cpp"):
        (tmp_path / app).mkdir(parents=True)
        (tmp_path / app / "metadata.json").write_text(
            json.dumps(
                {
                    "application": {
                        "name": app.split("/")[1],
                        "holoscan_sdk": {"minimum_required_version": "3.0.0"},
                    }
                }
            )
        )
    (tmp_path / "operators/vendor").mkdir(parents=True)
    (tmp_path / "operators/vendor/metadata.json").write_text('{"gxf_extension": {}}')
    (tmp_path / "docs").mkdir()
    for cwd in ("applications/camera/python", "docs"):
        assert discover_project_context(cwd=tmp_path / cwd, environ={}).root == tmp_path


def test_rejected_metadata_array_keeps_source_recovery(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.holoscan]\nsearch-paths = ['examples']\n")
    (tmp_path / "metadata.json").write_text(
        '[{"$schema": "urn:holoscan:module:v999", "module": {"name": "demo"}}]'
    )
    (tmp_path / "docs").mkdir()
    context = discover_project_context(cwd=tmp_path / "docs", environ={})
    assert (context.kind, context.root) == ("source", tmp_path)
    assert any("supported schemas" in warning for warning in context.warnings)
