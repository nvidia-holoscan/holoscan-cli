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

from holoscan_cli.metadata.gather_metadata import extract_project_name, gather_metadata


def test_extract_project_name_from_language_subdirectory():
    assert extract_project_name("applications/smoke_app/python/metadata.json") == "smoke_app"


def test_module_uses_declared_name_instead_of_mount_directory(tmp_path):
    mounted_root = tmp_path / "normalized_workspace"
    mounted_root.mkdir()
    cases = (
        ("holoscan-example-module", "holoscan-example-module"),
        ("  holoscan-example-module  ", "holoscan-example-module"),
        ("   ", mounted_root.name),
        (None, mounted_root.name),
    )

    for declared_name, expected_name in cases:
        (mounted_root / "metadata.json").write_text(
            json.dumps({"module": {"name": declared_name}}), encoding="utf-8"
        )

        projects = gather_metadata([str(mounted_root)])

        assert projects[0]["project_name"] == expected_name


def test_legacy_entries_do_not_hide_supported_projects(tmp_path, caplog):
    legacy = {"gxf_extension": {"name": "legacy"}}
    entries = [legacy, {**legacy, "package": {"name": "supported"}}]
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(entries), encoding="utf-8")

    projects = gather_metadata([str(path)])

    assert [project["project_type"] for project in projects] == ["package"]
    assert not caplog.records


@pytest.mark.parametrize(
    "entry",
    [{"gxf_extension": {}, "application": None}, {"gxf_extension": None}, {"unknown_type": {}}],
)
def test_discovery_reports_invalid_project_objects(tmp_path, caplog, entry):
    path = tmp_path / "metadata.json"
    path.write_text(json.dumps(entry), encoding="utf-8")

    assert gather_metadata([str(path)]) == []
    assert caplog.messages == [f'No valid project object in metadata file "{path}"']


def test_search_skips_generated_folders_and_lists_each_file_once(tmp_path):
    root = tmp_path / "module"
    application = json.dumps({"application": {"name": "ex_app"}})
    for folder in (
        "examples/ex_app",
        ".venv/lib/placeholder",  # hidden folder
        "venv/lib/placeholder",  # virtual environment
        "conda/lib/placeholder",  # Conda environment
        "build/ex_app/examples/ex_app",  # CMake build tree
        "examples/in_source_app",  # in-source CMake build
    ):
        (root / folder).mkdir(parents=True)
        (root / folder / "metadata.json").write_text(application, encoding="utf-8")
    (root / "metadata.json").write_text(json.dumps({"module": {"name": "m"}}), encoding="utf-8")
    (root / "venv/pyvenv.cfg").touch()
    (root / "conda/conda-meta").mkdir()
    (root / "build/ex_app/CMakeCache.txt").touch()
    (root / "examples/in_source_app/CMakeCache.txt").touch()

    projects = gather_metadata([str(root / "metadata.json"), str(root), str(root / "examples")])

    assert sorted(project["source_folder"] for project in projects) == [
        str(root),
        str(root / "examples/ex_app"),
        str(root / "examples/in_source_app"),
    ]
    # A folder named directly in the search path is always searched.
    assert len(gather_metadata([str(root / "build/ex_app")])) == 1


def test_search_lists_a_file_reached_through_a_symlinked_folder_once(tmp_path):
    root = tmp_path / "module"
    (root / "applications/ex_app").mkdir(parents=True)
    (root / "applications/ex_app/metadata.json").write_text(
        json.dumps({"application": {"name": "ex_app"}}), encoding="utf-8"
    )
    (root / "examples").symlink_to(root / "applications", target_is_directory=True)

    assert len(gather_metadata([str(root / "examples")])) == 1
    projects = gather_metadata([str(root / "applications"), str(root / "examples")])

    assert [project["source_folder"] for project in projects] == [str(root / "applications/ex_app")]
    # An excluded path doesn't hide the same file reached through another path.
    projects = gather_metadata(
        [str(root / "applications"), str(root / "examples")], exclude_paths=["applications"]
    )
    assert [project["source_folder"] for project in projects] == [str(root / "examples/ex_app")]
