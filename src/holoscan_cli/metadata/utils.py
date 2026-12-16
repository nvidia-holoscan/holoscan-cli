# SPDX-FileCopyrightText: Copyright (c) 2024-2026, NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
# Utility helpers shared across metadata consumers.

import functools
import json
import os
import stat
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

METADATA_DIRECTORY_CONFIG = {
    "applications": {
        "ignore_patterns": ["template"],
        "metadata_is_required": True,
        "schema": "application",
    },
    "modules": {
        "ignore_patterns": ["template"],
        "metadata_is_required": True,
        "schema": "module",
    },
    "benchmarks": {"schema": "benchmark"},
    "operators": {
        "ignore_patterns": ["template"],
        "metadata_is_required": True,
        "schema": "operator",
    },
    "pkg": {"metadata_is_required": False, "schema": "package"},
    "tutorials": {
        "ignore_patterns": ["template"],
        "metadata_is_required": False,
        "schema": "tutorial",
    },
}

SCHEMA_DIR = Path(__file__).resolve().parent
BASE_SCHEMA_PATH = SCHEMA_DIR / "project.schema.json"

DEFAULT_INCLUDE_PATHS = tuple(METADATA_DIRECTORY_CONFIG.keys())
MAX_METADATA_BYTES = 1024 * 1024
# Entries that mark a Python or Conda environment or a CMake build tree. Such
# folders can hold copies of project metadata, so discovery skips them.
SKIPPED_FOLDER_MARKERS = ("pyvenv.cfg", "conda-meta", "CMakeCache.txt")


def read_metadata(path: str | os.PathLike):
    """Read at most 1 MiB of JSON from a regular, non-symlink metadata file."""
    # Nonblocking open prevents a substituted FIFO from hanging discovery.
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("metadata must be a regular file")
        if info.st_size > MAX_METADATA_BYTES:
            raise ValueError("metadata exceeds the 1 MiB limit")
        # Bound the read too: the file may grow after fstat().
        content = file.read(MAX_METADATA_BYTES + 1)
        if len(content) > MAX_METADATA_BYTES:
            raise ValueError("metadata exceeds the 1 MiB limit")
    return json.loads(content.decode("utf-8"))


def get_schema_path(directory: str | os.PathLike) -> Path:
    """Return the schema file path for a given project directory name."""
    dir_name = Path(directory).name
    config = METADATA_DIRECTORY_CONFIG.get(dir_name, {})
    schema_name = config.get("schema", dir_name)
    return SCHEMA_DIR / f"{schema_name}.schema.json"


def normalize_language(language: str | None, *, strict: bool = False) -> str:
    """Normalize language names, optionally enforcing known HoloHub languages."""
    if not language or not isinstance(language, str):
        return ""
    lang = language.strip().lower()
    if lang in ("cpp", "c++"):
        normalized = "cpp"
    elif lang in ("python", "py"):
        normalized = "python"
    else:
        normalized = lang

    if strict and normalized not in ("", "cpp", "python"):
        raise ValueError(f"Invalid language: {language}")
    return normalized


def resolve_module_name(metadata: dict, fallback: str) -> str:
    """Return a trimmed declared Module name, or ``fallback`` when invalid."""
    declared_name = metadata.get("name")
    if isinstance(declared_name, str) and declared_name.strip():
        return declared_name.strip()
    return fallback


def list_normalized_languages(language, *, strict: bool = False) -> list[str]:
    """Return a list of normalized language tags from a single value or sequence."""
    if isinstance(language, str) or language is None:
        values = [language]
    elif isinstance(language, Iterable):
        values = list(language)
    else:
        values = []

    normalized = [
        normalize_language(value, strict=strict)
        for value in values
        if value is None or isinstance(value, str)
    ]
    normalized = [value for value in normalized if value]
    return normalized or [""]


def _walk_metadata_files(top: Path) -> Iterator[str]:
    """Yield metadata.json files below ``top``, skipping generated folders.

    Hidden folders (``.git``, ``.venv``, tool caches), Python and Conda
    environments, and CMake build trees are skipped below ``top``. ``top`` and
    folders with their own metadata.json, such as in-source builds, are searched.
    """
    for root, dirs, files in os.walk(top):
        if (
            root != os.fspath(top)
            and "metadata.json" not in files
            and not {*files, *dirs}.isdisjoint(SKIPPED_FOLDER_MARKERS)
        ):
            dirs.clear()
            continue
        dirs[:] = [name for name in dirs if not name.startswith(".")]
        if "metadata.json" in files:
            yield os.path.join(root, "metadata.json")


def iter_metadata_paths(
    repo_paths: Sequence[str | os.PathLike],
    *,
    exclude_patterns: Sequence[str] | None = None,
) -> Iterator[str]:
    """Yield filtered metadata.json paths."""
    excludes = [pattern for pattern in (exclude_patterns or []) if pattern]

    def _matches_segment(path: str, patterns: Sequence[str]) -> bool:
        # Pattern must appear as a complete (slash-bordered) path segment, so
        # ignore_pattern "template" matches "applications/template/foo" but
        # not "holoscan-module-template/foo". Multi-segment patterns like
        # "applications/holoviz/template" still work.
        norm = "/" + path.replace(os.sep, "/").strip("/") + "/"
        return any(
            ("/" + pattern.replace(os.sep, "/").strip("/") + "/") in norm for pattern in patterns
        )

    # Overlapping search paths, such as "." and "applications", list each file once.
    seen: set[str] = set()
    for repo_path in repo_paths:
        path = Path(repo_path)
        if path.is_file():
            candidates = [str(path)] if path.name == "metadata.json" else []
        else:
            candidates = _walk_metadata_files(path)

        for file_path in candidates:
            if excludes and _matches_segment(file_path, excludes):
                continue

            directory_config: dict = {}
            for part in Path(file_path).parts:
                if part in METADATA_DIRECTORY_CONFIG:
                    directory_config = METADATA_DIRECTORY_CONFIG[part]
                    break

            ignore_patterns = directory_config.get("ignore_patterns", [])
            if ignore_patterns and _matches_segment(file_path, ignore_patterns):
                continue

            # Resolve symlinks so aliased search folders list a file once.
            resolved_path = os.path.realpath(file_path)
            if resolved_path in seen:
                continue
            seen.add(resolved_path)
            yield file_path


@functools.cache
def project_schema_ids() -> dict[str, str]:
    """Map supported project schema IDs and legacy aliases to envelope names."""
    result = {}
    for config in METADATA_DIRECTORY_CONFIG.values():
        kind = config["schema"]
        schema = json.loads((SCHEMA_DIR / f"{kind}.schema.json").read_text())
        identifier = schema["$id"]
        result[identifier] = kind
        result[identifier.replace("urn:holoscan:", "urn:holohub:", 1)] = kind
    return result


def resolve_project_schema(data: object) -> str | None:
    """Return the project type of a metadata entry without validating its contents.

    A supported ``$schema`` selects the type and must match a single project
    object. Without ``$schema``, a single project object selects the type.
    Foreign declarations and entries without a project object are unrelated
    metadata. Unsupported Holoscan declarations and mismatched objects raise
    ValueError so discovery can explain the skip.
    """
    if not isinstance(data, dict):
        return None
    schemas = project_schema_ids()
    kinds = set(schemas.values())
    envelopes = data.keys() & kinds
    if "$schema" not in data:
        kind = next(iter(envelopes)) if len(envelopes) == 1 else None
        return kind if isinstance(data.get(kind), dict) else None
    label = data["$schema"]
    if not isinstance(label, str):
        return None
    if label not in schemas:
        if label.startswith(("urn:holoscan:", "urn:holohub:")):
            supported = ", ".join(k for k in schemas if k.startswith("urn:holoscan:"))
            raise ValueError(f"Unsupported $schema {label!r}; supported schemas: {supported}")
        return None
    kind = schemas[label]
    if envelopes != {kind} or not isinstance(data.get(kind), dict):
        raise ValueError(f"Invalid project envelope for $schema {label!r}")
    return kind
