#!/usr/bin/env python3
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
"""Validate metadata.json files against holoscan-cli JSON schemas.

Walks the repository, loads every metadata.json that isn't under an
excluded directory, and validates it using holoscan_cli's schema
registry (operator, application, module, package, …).  The correct
schema is chosen automatically from the top-level envelope key.  The root
module.language must also list every language its operators declare, and
module.version must match the CMake project version and pyproject.toml.
"""

import json
import os
import re
import sys
import tomllib
from pathlib import Path

# .venv holds the installed holoscan-cli, whose wheel ships an unrendered
# template; its metadata.json files are not valid instances of any schema.
_EXCLUDE_DIRS = {
    ".cache",
    ".git",
    ".local",
    ".venv",
    "_CPack_Packages",
    "build",
    "install",
    "venv",
}


def iter_metadata_files(repo_root: Path):
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDE_DIRS]
        if "metadata.json" in filenames:
            yield Path(dirpath) / "metadata.json"


def _languages(entry):
    language = entry.get("language", [])
    return [language] if isinstance(language, str) else language


def find_undeclared_languages(repo_root: Path):
    """Return (operator metadata path, language) pairs absent from the Module."""
    module = json.loads((repo_root / "metadata.json").read_text(encoding="utf-8"))
    declared = set(_languages(module.get("module", {})))
    missing = []
    for path in sorted((repo_root / "operators").glob("*/metadata.json")):
        operator = json.loads(path.read_text(encoding="utf-8")).get("operator", {})
        missing.extend(
            (path.relative_to(repo_root), language)
            for language in _languages(operator)
            if language not in declared
        )
    return missing


_CMAKE_PROJECT_VERSION = re.compile(
    r'^\s*project\s*\([^)]*?\bVERSION\s+"?([^\s)"]+)"?', re.IGNORECASE | re.MULTILINE
)


def find_version_mismatches(repo_root: Path):
    """Return (source, version, module.version) for versions that disagree."""
    module = json.loads((repo_root / "metadata.json").read_text(encoding="utf-8"))
    expected = module.get("module", {}).get("version")
    found = []
    cmake = repo_root / "CMakeLists.txt"
    if cmake.is_file():
        match = _CMAKE_PROJECT_VERSION.search(cmake.read_text(encoding="utf-8"))
        found.append(("CMakeLists.txt project(VERSION)", match and match.group(1)))
    pyproject = repo_root / "pyproject.toml"
    if pyproject.is_file():
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        found.append(("pyproject.toml [project].version", project.get("version")))
    return [(source, version, expected) for source, version in found if version != expected]


def main():
    try:
        from holoscan_cli.metadata.metadata_validator import validate_json
    except ImportError:
        print(
            "error: holoscan-cli is not installed in the active Python environment.\n"
            "       Activate the environment that has holoscan-cli before running "
            "pre-commit.",
            file=sys.stderr,
        )
        sys.exit(1)

    repo_root = Path(__file__).resolve().parents[3]
    failed = False

    for path in sorted(iter_metadata_files(repo_root)):
        rel = path.relative_to(repo_root)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"{rel}: invalid JSON — {exc}", file=sys.stderr)
            failed = True
            continue

        ok, message = validate_json(data, path.parent)
        if not ok:
            print(f"{rel}: {message}", file=sys.stderr)
            failed = True
        else:
            print(f"{rel}: ok")

    if not failed:
        for operator_path, language in find_undeclared_languages(repo_root):
            print(
                f"metadata.json: module.language lacks {language!r}, declared by {operator_path}",
                file=sys.stderr,
            )
            failed = True
        for source, version, expected in find_version_mismatches(repo_root):
            print(
                f"{source} is {version!r}, but metadata.json module.version is {expected!r}",
                file=sys.stderr,
            )
            failed = True

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
