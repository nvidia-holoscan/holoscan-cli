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
