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

"""Structured previews of build-container's resolved Docker commands."""

from __future__ import annotations

import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from holoscan_cli.utils.json_output import dumps as json_dumps


@dataclass
class ProcessStep:
    id: str
    role: Literal["probe", "action"]
    argv: list[str]
    cwd: str
    environment: dict[str, str]
    redacted: bool


class BuildPlan:
    """Collect preview arguments and the environment overrides owned by the build."""

    def __init__(
        self, *, include_build_args: bool = False, project_env: dict[str, str] | None = None
    ) -> None:
        self.include_build_args = include_build_args
        self._project_env = project_env or {}
        self.steps: list[ProcessStep] = []
        self.warnings: list[dict[str, str]] = []

    def add_step(
        self,
        role: Literal["probe", "action"],
        argv: list[str],
        *,
        cwd: str | None = None,
        environment: dict[str, str] | None = None,
        redacted: bool = False,
    ) -> None:
        self.steps.append(
            ProcessStep(
                id=f"step-{len(self.steps) + 1:03d}",
                role=role,
                argv=list(argv),
                cwd=str(Path(cwd).resolve() if cwd is not None else Path.cwd()),
                environment=self._project_env | (environment or {}),
                redacted=redacted,
            )
        )

    def _replay(self) -> tuple[str | None, str | None]:
        actions = [step for step in self.steps if step.role == "action"]
        if not actions:
            raise ValueError("No Docker build actions were planned.")
        if any(step.redacted for step in actions):
            return None, "hidden_build_options"

        lines = ["#!/usr/bin/env bash", "set -e"]
        for step in actions:
            # argv is already tokenized. Keep these boundaries, including empty
            # arguments, when rendering editable Bash.
            lines.extend(
                ["", f"# {step.id} (action): docker build", "(", f"  cd -- {shlex.quote(step.cwd)}"]
            )
            for name, value in step.environment.items():
                lines.append("  " + shlex.join(["export", f"{name}={value}"]))
            command = [shlex.join(["exec", "--", *step.argv[:2]])]
            command.extend(shlex.quote(arg) for arg in step.argv[2:])
            lines.append("  " + " \\\n    ".join(command))
            lines.append(")")
        return "\n".join(lines) + "\n", None

    def render(self, output_format: Literal["json", "shell"]) -> str:
        script, reason = self._replay()
        if output_format == "shell":
            if script is None:
                raise ValueError(
                    "Bash replay unavailable because configured Docker build options are hidden. "
                    "Use --json for a redacted plan or --include-build-args to write their values."
                )
            return script

        payload = {
            "scope": "current_cli_process",
            "steps": [asdict(step) for step in self.steps],
            "warnings": self.warnings,
            "replay": {"format": "bash", "script": script, "unavailable_reason": reason},
        }
        return json_dumps(payload) + "\n"


# Observe the probes the resolvers actually execute, including cache misses.
# Only build-container activates this context. Process execution remains the
# responsibility of the caller.
_active_plan: ContextVar[BuildPlan | None] = ContextVar("build_container_plan", default=None)


@contextmanager
def capture_build_plan(
    *, include_build_args: bool = False, project_env: dict[str, str] | None = None
) -> Iterator[BuildPlan]:
    plan = BuildPlan(include_build_args=include_build_args, project_env=project_env)
    token = _active_plan.set(plan)
    try:
        yield plan
    finally:
        _active_plan.reset(token)


def record_probe(
    argv: list[str], cwd: str | None = None, *, environment: dict[str, str] | None = None
) -> None:
    plan = _active_plan.get()
    if plan is not None:
        plan.add_step("probe", argv, cwd=cwd, environment=environment)


def record_probe_fallback(message: str) -> None:
    plan = _active_plan.get()
    if plan is None:
        return
    warning = {"code": "probe_fallback_used", "message": message}
    if warning not in plan.warnings:
        plan.warnings.append(warning)
