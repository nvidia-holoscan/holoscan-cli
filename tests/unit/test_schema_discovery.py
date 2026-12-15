# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
import json

import pytest

from holoscan_cli.metadata.gather_metadata import gather_metadata
from holoscan_cli.metadata.utils import resolve_project_schema
from holoscan_cli.project_context import discover_project_context


@pytest.mark.parametrize("prefix", ["holoscan", "holohub"])
def test_recognizes_project_aliases(prefix):
    assert resolve_project_schema({"$schema": f"urn:{prefix}:package:v1"}) == "package"


@pytest.mark.parametrize(
    "entry",
    [
        {},
        None,
        {"package": {}},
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
    assert [p["project_type"] for p in gather_metadata([path])] == ["package"]
    assert "supported schemas" in caplog.text
    assert "Invalid project envelope" in caplog.text


def test_unlabeled_root_does_not_activate_module(tmp_path):
    (tmp_path / "metadata.json").write_text('{"module": {"name": "holoscan-example"}}')
    context = discover_project_context(explicit_root=tmp_path, environ={})
    assert context.kind == "source"
