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

"""``holoscan test`` — drive ctest for a source project (host or in-container).

The module is named ``test_cmd.py`` (rather than the bare ``test.py``
that would shadow the stdlib ``test`` package and confuse pytest
collection conventions) so the file's purpose is unambiguous.
"""

import argparse
import base64
import contextlib
import gzip
import io
import math
import os
import shlex
import sys
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

from holoscan_cli.commands.registry import help_for
from holoscan_cli.container.parsers import add_docker_build_args, add_local_container_args
from holoscan_cli.metadata.utils import normalize_language
from holoscan_cli.utils.docker import apply_container_cli_overrides, resolve_cli_docker_opts
from holoscan_cli.utils.holohub import (
    check_skip_builds,
    determine_project_prefix,
    is_env_request_local_build,
)
from holoscan_cli.utils.io import Color, format_cmd, run_command
from holoscan_cli.utils.json_output import dumps as json_dumps
from holoscan_cli.utils.project import language_cmake_args, report_effective_configuration
from holoscan_cli.utils.sdk import (
    get_sdk_cmake_prefix_path,
    get_sdk_python_paths,
    resolve_local_sdk_dir,
)


def register_test_parser(
    cli, subparsers, *, container_build, container_run
) -> argparse.ArgumentParser:
    """Register the ``test`` subcommand."""
    parser = subparsers.add_parser(
        "test", help=help_for("test"), parents=[container_build, container_run]
    )
    parser.add_argument("project", nargs="?", help="Project to test")
    add_local_container_args(parser, "Test")
    parser.add_argument("--verbose", action="store_true", help="Print extra output")
    parser.add_argument(
        "--dryrun", action="store_true", help="Print commands without executing them"
    )
    parser.add_argument("--clear-cache", action="store_true", help="Clear cache folders")
    parser.add_argument(
        "--language", choices=["cpp", "python"], help="Specify language implementation"
    )
    parser.add_argument("--site-name", help="Site name")
    parser.add_argument("--cdash-url", help="CDash URL")
    parser.add_argument("--platform-name", help="Platform name")
    parser.add_argument(
        "-k",
        "--filter",
        help="Filter CTest targets by regex (sets CTEST_TEST_INCLUDE)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output test summary as JSON (redirects test runner stdout to stderr)",
    )
    parser.add_argument(
        "--cmake-options",
        action="append",
        help="CMake options, "
        "example: --cmake-options='-DCUSTOM_OPTION=ON' --cmake-options='-DDEBUG_MODE=1'",
    )
    parser.add_argument(
        "--ctest-options",
        action="append",
        help="CTest options, "
        "example: --ctest-options='-DGPU_TYPE=rtx4090' --ctest-options='-DDEBUG_MODE=ON'",
    )
    parser.add_argument(
        "--no-xvfb",
        action="store_true",
        help="Skip Xvfb detection and run tests directly",
    )
    parser.add_argument(
        "--ctest-script",
        help=(
            "CTest script (defaults to HOLOSCAN_CLI_CTEST_SCRIPT, "
            "tool.holoscan.ctest-script, then the bundled script)"
        ),
    )
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="Enable code coverage in CTest (adds coverage compile flags and runs ctest_coverage)",
    )
    add_docker_build_args(parser)
    parser.add_argument(
        "--build-name-suffix",
        help="Suffix to use for ctest build name (defaulting to the image tag)",
    )
    parser.set_defaults(func=lambda args: handle_test(cli, args))
    return parser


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


def _ctest_report_signature(binary_dir: Path) -> Optional[tuple[str, int, int, int]]:
    """Return a freshness signature for ``Testing/<TAG>/Test.xml``, or ``None``."""
    testing_dir = binary_dir / "Testing"
    tag_file = testing_dir / "TAG"
    if not tag_file.is_file():
        return None
    lines = tag_file.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or not lines[0].strip():
        return None
    tag = lines[0].strip()
    test_xml = testing_dir / tag / "Test.xml"
    try:
        st = test_xml.stat()
    except OSError:
        return None
    return (tag, st.st_ino, st.st_mtime_ns, st.st_size)


def _candidate_ctest_binary_dirs(
    root: Path, project_name: str, proj_prefix: Optional[str]
) -> list[Path]:
    """Candidate CTest binary directories in priority order.

    The bundled ``container.ctest`` sets ``PROJ_NAME`` from ``OP``/``PKG``/``APP``
    and writes ``build-${PROJ_NAME}``. Module invocations pass ``-DMODULE=...``,
    so the bundled script writes to ``build-`` while custom scripts may write to
    ``build-<module>``; check both.
    """
    candidates: list[Path] = []
    if project_name and proj_prefix in {"APP", "OP", "PKG"}:
        candidates.append(root / f"build-{project_name}")
    elif project_name:
        candidates.append(root / f"build-{project_name}")
        candidates.append(root / "build-")
    else:
        candidates.append(root / "build-")
    return candidates


def _decode_measurement_value(element: Optional[ET.Element]) -> str:
    """Decode a CTest ``<Measurement><Value>`` element, handling base64/gzip."""
    if element is None or not element.text:
        return ""
    text = element.text
    if element.attrib.get("encoding") == "base64":
        try:
            raw = base64.b64decode(text)
            if element.attrib.get("compression") == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    raw = zlib.decompress(raw)
            return raw.decode("utf-8", errors="replace")
        except (ValueError, zlib.error):
            return text
    return text


def _is_ctest_skipped(completion_status: str) -> bool:
    """Return True when CTest's Completion Status indicates an intentional skip."""
    return completion_status in {"skipped", "disabled"} or completion_status.startswith("skip_")


def parse_ctest_results(binary_dir: Path) -> Optional[dict[str, Any]]:
    """Parse CTest's latest ``Test.xml`` and locate its ``LastTest_*.log``."""
    testing_dir = binary_dir / "Testing"
    tag_file = testing_dir / "TAG"
    if not tag_file.is_file():
        return None
    lines = tag_file.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or not lines[0].strip():
        return None
    tag = lines[0].strip()

    test_xml = testing_dir / tag / "Test.xml"
    if not test_xml.is_file():
        return None
    try:
        root = ET.parse(test_xml).getroot()
    except (ET.ParseError, OSError):
        return None

    temp_dir = testing_dir / "Temporary"
    log_path: Optional[Path] = None
    for candidate in (temp_dir / f"LastTest_{tag}.log", temp_dir / "LastTest.log"):
        if candidate.is_file():
            log_path = candidate
            break

    tests: list[dict[str, Any]] = []
    passed = failed = skipped = 0
    total_duration = 0.0

    for test_el in root.findall("./Testing/Test"):
        raw_status = (test_el.attrib.get("Status") or "").lower()
        name = (test_el.findtext("Name") or "").strip()
        duration = 0.0
        completion_status = ""
        for named in test_el.findall("./Results/NamedMeasurement"):
            m_name = named.attrib.get("name", "")
            val = (named.findtext("Value") or "").strip()
            if (
                m_name == "Execution Time"
                and named.attrib.get("type", "numeric/double") == "numeric/double"
            ):
                try:
                    parsed = float(val)
                except ValueError:
                    parsed = float("nan")
                if math.isfinite(parsed):
                    duration = parsed
            elif m_name == "Completion Status":
                completion_status = val.lower()

        if raw_status == "failed":
            status = "failed"
            failed += 1
        elif raw_status == "notrun":
            if _is_ctest_skipped(completion_status):
                status = "skipped"
                skipped += 1
            else:
                status = "failed"
                failed += 1
        elif _is_ctest_skipped(completion_status):
            status = "skipped"
            skipped += 1
        else:
            status = "passed"
            passed += 1

        total_duration += duration
        entry: dict[str, Any] = {
            "name": name,
            "status": status,
            "duration_s": round(duration, 3),
        }
        if status == "failed":
            entry["output"] = _decode_measurement_value(test_el.find("./Results/Measurement/Value"))
        tests.append(entry)

    return {
        "passed": passed,
        "failed": failed,
        "skipped": skipped,
        "total": len(tests),
        "duration_s": round(total_duration, 3),
        "log_path": str(log_path) if log_path is not None else None,
        "tests": tests,
    }


def format_test_summary(results: dict[str, Any]) -> str:
    """Format a concise human-readable CTest summary plus failing test outputs."""
    total = results["total"]
    passed = results["passed"]
    failed = results["failed"]
    skipped = results["skipped"]
    duration = results["duration_s"]

    counts = [f"{passed}/{total} passed"]
    if failed:
        counts.append(f"{failed} failed")
    if skipped:
        counts.append(f"{skipped} skipped")
    header = f"Test summary ({', '.join(counts)} in {duration:.2f}s):"
    lines = [Color.white(header, bold=True)]

    for item in results["tests"]:
        status = item["status"]
        if status == "passed":
            badge = Color.green("PASS")
        elif status == "failed":
            badge = Color.red("FAIL", bold=True)
        else:
            badge = Color.yellow("SKIP")
        lines.append(f"  {badge}  {item['name']} ({item['duration_s']:.2f}s)")

    if results.get("log_path"):
        lines.append(f"Log: {results['log_path']}")

    for item in results["tests"]:
        if item["status"] == "failed":
            output = (item.get("output") or "").rstrip()
            lines.append("")
            lines.append(Color.red(f"--- FAILED: {item['name']} ---", bold=True))
            if output:
                lines.append(output)

    return "\n".join(lines)


def _ctest_script_arg(cli, args: argparse.Namespace, in_container: bool) -> str:
    """Render the ``ctest -S <script>`` argument with the right resolution context.

    When the ctest invocation will run inside a separate container (i.e. the
    host is recursing in via ``docker run ... bash -c "<ctest_cmd>"``), the
    host's ``HoloscanCLI.DEFAULT_CTEST_SCRIPT`` points at the host's
    ``site-packages`` and will not exist inside the container if the install
    prefix differs. Defer the resolution to runtime: use the
    ``HOLOSCAN_CLI_CTEST_SCRIPT`` value forwarded into the container when
    set (no in-container CLI install required), and only fall back to
    importing the in-container package for its bundled script. The host's
    local path (``--local`` on the host, or the in-container ``--local``
    recursion branch) keeps the direct host-resolved path.
    """
    if args.ctest_script:
        return f"-S {shlex.quote(args.ctest_script)}"
    if not in_container:
        return f"-S {cli.DEFAULT_CTEST_SCRIPT}"
    return (
        '-S "${HOLOSCAN_CLI_CTEST_SCRIPT:-'
        "$(python3 -c 'from holoscan_cli.cli import HoloscanCLI; "
        "print(HoloscanCLI.DEFAULT_CTEST_SCRIPT)')}\""
    )


def handle_test(cli, args: argparse.Namespace) -> None:
    """Handle test command"""
    json_output = bool(getattr(args, "json", False))
    test_filter = getattr(args, "filter", None)

    def _run_test_body() -> tuple[str, Optional[str], dict[Path, Any], int]:
        skip_docker_build, _ = check_skip_builds(args)
        container = cli.make_project_container(
            project_name=args.project,
            language=args.language if hasattr(args, "language") else None,
        )
        apply_container_cli_overrides(args, container)
        if args.clear_cache:
            from argparse import Namespace

            from holoscan_cli.commands.clear_cache import handle_clear_cache

            # Clear build/install artifacts only — forwarding the test namespace
            # (no build/data/install flags) would mean "clear everything",
            # including the downloaded data cache.
            handle_clear_cache(
                cli,
                Namespace(dryrun=args.dryrun, build=True, data=False, install=True),
            )

        container.dryrun = args.dryrun
        container.verbose = args.verbose

        is_local_mode = args.local if args.local is not None else is_env_request_local_build()

        report_effective_configuration(
            args,
            is_local_mode=is_local_mode,
            default_sdk_root=cli.DEFAULT_SDK_DIR,
            container=container,
            include_build=not is_local_mode and not skip_docker_build,
            include_run=not is_local_mode,
        )

        project_name = ""
        module_name = None
        proj_prefix = None
        if args.project:
            project_metadata = container.project_metadata or {}
            project_name = project_metadata.get("project_name", args.project)
            project_type = project_metadata.get("project_type", "application")
            if project_type == "module":
                module_name = project_name
            proj_prefix = determine_project_prefix(project_type)

        candidate_dirs = _candidate_ctest_binary_dirs(
            Path(cli.HOLOHUB_ROOT), project_name, proj_prefix
        )
        prior_sigs = (
            {d: _ctest_report_signature(d) for d in candidate_dirs} if not args.dryrun else {}
        )

        if not is_local_mode and not skip_docker_build:
            build_args = args.build_args or ""
            extra_scripts = (getattr(args, "extra_scripts", None) or []).copy()

            # Configure coverage if enabled
            if getattr(args, "coverage", False):
                # Add COVERAGE build argument
                coverage_arg = "--build-arg COVERAGE=ON"
                build_args = f"{build_args} {coverage_arg}".strip()
                # Add coverage setup script
                if "coverage" not in extra_scripts:
                    extra_scripts.append("coverage")

            container.build(
                docker_file=args.docker_file,
                base_img=args.base_img,
                img=args.img,
                no_cache=args.no_cache,
                build_args=build_args,
                cuda_version=getattr(args, "cuda", None),
                extra_scripts=extra_scripts,
            )
        # TAG is used in CTest scripts by default
        if getattr(args, "build_name_suffix", None):
            tag = args.build_name_suffix
        elif is_local_mode:
            tag = "local"
        else:
            run_image = container.resolve_run_image(getattr(args, "img", None))
            tag = run_image.split(":")[-1]

        xvfb = ""
        if not args.no_xvfb:
            xvfb = (
                "if command -v xvfb-run >/dev/null 2>&1; then xvfb_cmd='xvfb-run -a'; "
                "else echo 'WARNING: xvfb-run is unavailable; running tests without a virtual "
                "display. Install Xvfb, or rebuild with --extra-scripts xvfb if these tests need "
                "one.' >&2; xvfb_cmd=''; fi; ${xvfb_cmd} "
            )
        ctest_cmd = f'{xvfb}ctest -DCTEST_SOURCE_DIRECTORY="$PWD" '
        if proj_prefix and project_name:
            ctest_cmd += shlex.quote(f"-D{proj_prefix}={project_name}") + " "
        ctest_cmd += shlex.quote(f"-DTAG={tag}") + " "

        # Aggregate configure options from CLI and language selection
        configure_opts: list[str] = []
        if args.cmake_options:
            configure_opts.extend(args.cmake_options)

        # Respect language selection by toggling build flags
        if hasattr(args, "language") and args.language:
            configure_opts.extend(
                language_cmake_args(normalize_language(args.language), module_name)
            )

        if configure_opts:
            cmake_opts = ";".join(configure_opts)
            ctest_cmd += shlex.quote(f"-DCONFIGURE_OPTIONS={cmake_opts}") + " "

        if test_filter:
            ctest_cmd += shlex.quote(f"-DCTEST_TEST_INCLUDE={test_filter}") + " "

        if getattr(args, "ctest_options", None):
            # Each entry may carry several ctest tokens (e.g. "-R my_test"). Split them and
            # quote every token so user input is passed to ctest as literal arguments.
            for opt in args.ctest_options:
                ctest_cmd += " ".join(shlex.quote(tok) for tok in shlex.split(opt)) + " "

        if args.cdash_url:
            ctest_cmd += shlex.quote(f"-DCTEST_SUBMIT_URL={args.cdash_url}") + " "

        if args.site_name:
            ctest_cmd += shlex.quote(f"-DCTEST_SITE={args.site_name}") + " "

        if args.platform_name:
            ctest_cmd += shlex.quote(f"-DPLATFORM_NAME={args.platform_name}") + " "

        if getattr(args, "coverage", False):
            ctest_cmd += "-DCOVERAGE=ON "

        ctest_cmd += _ctest_script_arg(cli, args, in_container=not is_local_mode) + " "

        if args.verbose:
            ctest_cmd += "-VV "

        if json_output:
            # Keep stdout strictly reserved for the final JSON payload.
            ctest_cmd = f"{{ {ctest_cmd.strip()}; }} >&2"

        if is_local_mode:
            print(format_cmd(f"cd {cli.HOLOHUB_ROOT}", is_dryrun=args.dryrun))
            if not args.dryrun:
                os.chdir(cli.HOLOHUB_ROOT)

            env = os.environ.copy()
            sdk_dir = resolve_local_sdk_dir(
                cli.DEFAULT_SDK_DIR, getattr(args, "local_sdk_root", None)
            )
            env["PYTHONPATH"] = ":".join(
                [env.get("PYTHONPATH", ""), *get_sdk_python_paths(sdk_dir), str(cli.HOLOHUB_ROOT)]
            )
            sdk_prefixes = get_sdk_cmake_prefix_path(sdk_dir).replace(";", os.pathsep)
            env["CMAKE_PREFIX_PATH"] = os.pathsep.join(
                filter(None, (sdk_prefixes, env.get("CMAKE_PREFIX_PATH")))
            )
            env["HOLOSCAN_CLI_DATA_PATH"] = str(cli.DEFAULT_DATA_DIR)
            env.setdefault("HOLOSCAN_INPUT_PATH", str(cli.DEFAULT_DATA_DIR))

            if args.dryrun:
                run_command(["bash", "-c", ctest_cmd], dry_run=True, env=env)
                return project_name, proj_prefix, prior_sigs, 0
            result = run_command(["bash", "-c", ctest_cmd], dry_run=False, check=False, env=env)
            return project_name, proj_prefix, prior_sigs, getattr(result, "returncode", 0)

        cli_docker_opts = resolve_cli_docker_opts(args)
        docker_opts = container.compose_run_args(docker_opts=cli_docker_opts)
        docker_opts = shlex.join(shlex.split(docker_opts) + ["--entrypoint=bash"])
        # Use the mounted SDK's container paths, preserving the image's other prefixes.
        ctest_cmd = (
            'if [ -n "${HOLOSCAN_LIB_PATH:-}" ]; then '
            'export CMAKE_PREFIX_PATH="${HOLOSCAN_LIB_PATH%/lib}:${HOLOSCAN_LIB_PATH}'
            '${CMAKE_PREFIX_PATH:+:${CMAKE_PREFIX_PATH}}"; fi; ' + ctest_cmd
        )
        try:
            container.run(
                limit_build_parallelism=True,
                img=container.resolve_run_image(getattr(args, "img", None)),
                local_sdk_root=getattr(args, "local_sdk_root", None),
                use_tini=True,
                persistent=getattr(args, "persistent", False),
                nsys_profile=getattr(args, "nsys_profile", False),
                nsys_location=getattr(args, "nsys_location", ""),
                effective_docker_opts=docker_opts,
                forward_env=getattr(args, "forward_env", None),
                as_root=getattr(args, "coverage", False) or getattr(args, "as_root", False),
                add_volumes=getattr(args, "add_volume", None),
                enable_mps=getattr(args, "mps", False),
                extra_args=["-c", ctest_cmd],
            )
            return project_name, proj_prefix, prior_sigs, 0
        except SystemExit as exc:
            return (
                project_name,
                proj_prefix,
                prior_sigs,
                (exc.code if isinstance(exc.code, int) else 1),
            )

    if json_output and not args.dryrun:
        with _redirect_stdout_to_stderr():
            project_name, proj_prefix, prior_sigs, exit_code = _run_test_body()
    else:
        project_name, proj_prefix, prior_sigs, exit_code = _run_test_body()

    if args.dryrun:
        return

    results: Optional[dict[str, Any]] = None
    for binary_dir in _candidate_ctest_binary_dirs(
        Path(cli.HOLOHUB_ROOT), project_name, proj_prefix
    ):
        current_sig = _ctest_report_signature(binary_dir)
        if current_sig is not None and current_sig != prior_sigs.get(binary_dir):
            results = parse_ctest_results(binary_dir)
            if results is not None:
                break

    if json_output:
        payload: dict[str, Any] = {
            "project": project_name or None,
            "exit_code": exit_code,
            **(
                results
                if results is not None
                else {
                    "passed": 0,
                    "failed": 0,
                    "skipped": 0,
                    "total": 0,
                    "duration_s": 0.0,
                    "log_path": None,
                    "tests": [],
                }
            ),
        }
        print(json_dumps(payload))
    elif results is not None and not args.verbose:
        print(format_test_summary(results))

    if exit_code:
        sys.exit(exit_code)
