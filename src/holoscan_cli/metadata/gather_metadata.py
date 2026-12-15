# SPDX-FileCopyrightText: Copyright (c) 2022-2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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

import logging
import os
from collections.abc import Sequence
from pathlib import Path

from holoscan_cli.metadata.utils import (
    METADATA_DIRECTORY_CONFIG,
    iter_metadata_paths,
    read_metadata,
    resolve_module_name,
)

logger = logging.getLogger(__name__)
SCHEMA_TYPES = {config["schema"] for config in METADATA_DIRECTORY_CONFIG.values()}


def extract_project_name(metadata_filepath: str) -> str:
    """Extract the project name from the metadata.json file path.

    HoloHub convention is such that a `metadata.json` file
    must be located at either:
    - the named project folder; or
    - a language subfolder one level below the project folder.

    The following are valid examples:
    - applications/my_application/metadata.json -> my_application
    - applications/nested/paths/my_application/cpp/metadata.json -> my_application

    """
    parts = metadata_filepath.split(os.sep)
    if parts[-2] in ["cpp", "python", "py"]:
        return parts[-3]
    return parts[-2]


def _is_unrelated_metadata(data: object, path: Path, project_root: Path | None) -> bool:
    """A broad search can find other tools' metadata outside project directories."""
    if not isinstance(data, dict) or not any(isinstance(value, dict) for value in data.values()):
        return False
    if project_root is not None and path.is_relative_to(project_root):
        path = path.relative_to(project_root)
    return METADATA_DIRECTORY_CONFIG.keys().isdisjoint(path.parts)


def gather_metadata(
    repo_paths: Sequence[str | os.PathLike],
    exclude_paths: list[str] | None = None,
    *,
    project_root: Path | None = None,
) -> list[dict]:
    """Collect projects from the selected files and folders.

    Check directory names relative to the project root so a checkout's parent
    folders cannot make an unrelated file look like a project.
    """
    metadata = []

    # Iterate over the found metadata files
    for file_path in iter_metadata_paths(repo_paths, exclude_patterns=exclude_paths):
        try:
            entries = read_metadata(file_path)
        except (OSError, ValueError, RecursionError) as exc:
            logger.error('Invalid metadata file "%s": %s', file_path, exc)
            continue
        entries = entries if isinstance(entries, list) else [entries]
        for data in entries:
            schema_type = (
                next((key for key in data if key in SCHEMA_TYPES), None)
                if isinstance(data, dict)
                else None
            )
            if schema_type is None and _is_unrelated_metadata(data, Path(file_path), project_root):
                continue
            if schema_type is None or not isinstance(data[schema_type], dict):
                logger.error('No valid project object in metadata file "%s"', file_path)
                continue

            data["project_type"] = schema_type
            data["metadata"] = data.pop(schema_type)

            project_name = extract_project_name(file_path)
            if schema_type == "module":
                # Module identity must survive renamed checkouts and container mounts.
                project_name = resolve_module_name(data["metadata"], project_name)
            data["project_name"] = project_name
            data["source_folder"] = str(Path(file_path).parent)
            metadata.append(data)

    return metadata
