# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Machine-readable completion reports for run and test."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Optional

from holoscan_cli.command_preview import capture_preview
from holoscan_cli.utils.io import termination_signals
from holoscan_cli.utils.json_output import dumps


class _NonTtyWriter:
    """Wrap a stream so ``isatty()`` is always ``False`` (prevents Docker ``--tty``)."""

    def __init__(self, stream: Any):
        self._stream = stream

    def write(self, data: str) -> int:
        return self._stream.write(data)

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        return False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


@contextlib.contextmanager
def _redirect_stdout_to_stderr() -> Iterator[None]:
    """Redirect both Python stdout and OS fd 1 to stderr without exposing a TTY."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved_fd: Optional[int] = None
    try:
        stdout_fd = sys.stdout.fileno()
        stderr_fd = sys.stderr.fileno()
        if stdout_fd != stderr_fd:
            saved_fd = os.dup(stdout_fd)
            os.dup2(stderr_fd, stdout_fd)
    except (AttributeError, OSError, io.UnsupportedOperation):
        saved_fd = None

    try:
        with contextlib.redirect_stdout(_NonTtyWriter(sys.stderr)):
            yield
    finally:
        sys.stderr.flush()
        if saved_fd is not None:
            try:
                os.dup2(saved_fd, stdout_fd)
            finally:
                os.close(saved_fd)


def _inspect(docker: str, refs: list[str]) -> dict[str, list[str]]:
    """Read IDs and tags only. A first build can have some missing tags."""
    if not refs:
        return {}
    try:
        proc = subprocess.run(
            [docker, "image", "inspect", "--format", "{{.Id}} {{json .RepoTags}}", "--", *refs],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}

    images = {}
    for line in proc.stdout.splitlines():
        image_id, _, raw = line.partition(" ")
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            continue
        try:
            tags = json.loads(raw)
        except ValueError:
            continue
        if tags is None or isinstance(tags, list):
            images[image_id] = tags or []
    return images


@dataclass
class CommandResult:
    command: str
    project: str | None
    build_dir: str | None = None
    image: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    _docker: str | None = None
    _previous: set[str] = field(default_factory=set)
    _selected: dict[str, list[str]] | None = None

    def before_build(self, docker: str, tags: list[str]) -> None:
        self._docker = docker
        self.image = tags[0]
        self._previous.update(key for key, names in _inspect(docker, tags).items() if names)

    def before_run(self, docker: str, image: str, *, pull_always: bool = False) -> None:
        self._docker = docker
        self.image = image
        self._selected = {} if pull_always else _inspect(docker, [image])

    def payload(self, exit_code: int) -> dict[str, Any]:
        untagged = []
        if self._docker and self.image:
            # A forced pull can replace a cached image during the launch.
            if self._selected == {}:
                self._selected = _inspect(self._docker, [self.image])
            previous = _inspect(self._docker, sorted(self._previous))
            untagged = sorted(key for key, tags in previous.items() if not tags)
        image_id, tags = next(iter((self._selected or {}).items()), (None, []))
        return {
            "command": self.command,
            "project": self.project,
            "exit_code": exit_code,
            "build_dir": self.build_dir,
            "image": self.image,
            "image_id": image_id,
            "image_tags": tags,
            "untagged_image_ids": untagged,
            **self.fields,
        }


@contextlib.contextmanager
def command_result(command: str, args: argparse.Namespace) -> Iterator[CommandResult | None]:
    """Reserve stdout for one result, including failures before the application starts."""
    if not getattr(args, "json", False):
        yield None
        return

    def cancel(signum, _frame):
        # Cover preparation between supervised steps, including image probes.
        raise SystemExit(128 + signum)

    result = CommandResult(command, args.project)
    if args.dryrun:
        with capture_preview(command, getattr(args, "include_args", False)) as preview:
            yield result
        print(
            dumps(
                {
                    "command": command,
                    "dryrun": True,
                    "project": result.project,
                    "language": result.fields.get("language", getattr(args, "language", None)),
                    "build_dir": result.build_dir,
                    "image": result.image,
                    "configuration": preview.configuration,
                    "cache_dirs_to_remove": sorted(preview.cache_dirs_to_remove),
                    "steps": preview.steps,
                }
            )
        )
        return

    exit_code = 1
    try:
        with _redirect_stdout_to_stderr(), termination_signals(cancel):
            yield result
        exit_code = 0
    except SystemExit as exc:
        exit_code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
        if exit_code < 0:
            exit_code = 128 - exit_code
            raise SystemExit(exit_code) from None
        raise
    except KeyboardInterrupt:
        exit_code = 130
        raise
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(exit_code) from None
    finally:
        print(dumps(result.payload(exit_code)))
