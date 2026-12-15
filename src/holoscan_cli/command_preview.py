# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Collect run and test dry-run actions before they are formatted for a terminal."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def add_json_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        action="store_true",
        help="Write a JSON result to stdout, or a command preview with --dryrun",
    )
    parser.add_argument(
        "--include-args",
        action="store_true",
        help="Include free-form arguments in --dryrun --json output. May expose secrets.",
    )


# Docker switches that can stand alone. Other options consume an operand,
# even when it starts with a dash (e.g. --label '-e=NAME=value').
_BUILD_SWITCHES = {
    "--check",
    "--compress",
    "--debug",
    "--disable-content-trust",
    "--force-rm",
    "--help",
    "--load",
    "--no-cache",
    "--provenance",
    "--pull",
    "--push",
    "--quiet",
    "--rm",
    "--sbom",
    "--squash",
}
_RUN_SWITCHES = {
    "--detach",
    "--disable-content-trust",
    "--help",
    "--init",
    "--interactive",
    "--no-healthcheck",
    "--oom-kill-disable",
    "--privileged",
    "--publish-all",
    "--quiet",
    "--read-only",
    "--rm",
    "--sig-proxy",
    "--tty",
    "--use-api-socket",
}


def _options(argv: list[str], *flags: str) -> Iterator[str]:
    """Read Docker option values without interpreting operands as flags."""
    build = argv[1] == "build"
    switches = _BUILD_SWITCHES if build else _RUN_SWITCHES
    short_switches = "Dq" if build else "diPqt"
    tokens = iter(argv[2:])
    for token in tokens:
        if token == "--":
            break
        if token.startswith("--"):
            flag, sep, value = token.partition("=")
            if flag in switches:
                continue
            if not sep:
                value = next(tokens, "")
        elif token.startswith("-"):
            # Short switches may be combined before a value-taking flag.
            option = token[1:].lstrip(short_switches)
            if not option or option.startswith("="):
                continue
            flag = "-" + option[0]
            value = option[1:].removeprefix("=") if len(option) > 1 else next(tokens, "")
        else:
            continue
        if flag in flags:
            yield value


@dataclass
class CommandPreview:
    command: str
    include_args: bool
    configuration: dict[str, dict[str, str | list[str]]] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    cache_dirs_to_remove: list[str] = field(default_factory=list)
    is_local: bool = False
    local_cwd: Path | None = None

    def setting(self, label: str, **details: str | list[str]) -> None:
        key = label.lower().replace(" ", "_").replace("-", "_")
        self.configuration[key] = details

    def build(self, argv: list[str]) -> None:
        self.steps.append(
            {
                "kind": "docker_build",
                "argv": argv,
                "cwd": os.getcwd(),
                "tags": list(_options(argv, "-t", "--tag")),
                "environment": {"DOCKER_BUILDKIT": "1"},
            }
        )

    def run(self, argv: list[str], image: str, command_length: int) -> None:
        # Never mistake flags after the image for Docker options.
        options = argv[: len(argv) - command_length - 1]
        environment = {}
        for value in _options(options, "-e", "--env"):
            name, sep, setting = value.partition("=")
            environment[name] = setting if sep else None
        self.steps.append(
            {
                "kind": "docker_run",
                "argv": argv,
                "cwd": os.getcwd(),
                "image": image,
                "mounts": list(_options(options, "-v", "--volume", "--mount")),
                "environment": environment,
            }
        )

    def local(self, argv: list[str], prefix: list[str], env: Mapping[str, str]) -> None:
        # Only describe overrides. Host variables and sudo's re-applied values
        # may include credentials, even in a preview with --include-args.
        environment = {k: None for k, v in env.items() if os.environ.get(k) != v}
        if self.local_cwd is None:
            kind = "local_build"
        elif self.command == "test":
            kind = "ctest"
        else:
            kind = "application"
            if not self.include_args and len(argv) > 1:
                argv = [argv[0], "<application arguments hidden>"]
        self.steps.append(
            {
                "kind": kind,
                "argv": [*prefix, *argv],
                "cwd": str((self.local_cwd or Path.cwd()).resolve()),
                "environment": environment,
            }
        )


# The same dry-run execution paths also serve commands without JSON output.
# Keep the collector local to this invocation, including nested build helpers.
active_preview: ContextVar[CommandPreview | None] = ContextVar("command_preview", default=None)


@contextlib.contextmanager
def capture_preview(command: str, include_args: bool) -> Iterator[CommandPreview]:
    preview = CommandPreview(command, include_args)
    token = active_preview.set(preview)
    try:
        # Plain dry-run output can contain the application's arguments. Keep
        # diagnostics on stderr, discard human-readable commands and exports.
        with contextlib.redirect_stdout(io.StringIO()):
            yield preview
    finally:
        active_preview.reset(token)
