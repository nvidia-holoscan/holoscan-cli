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

"""Terminal output (Color + info/warn/fatal), path canonicalization, and
subprocess execution."""

import contextlib
import logging
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List, Mapping, NoReturn, Optional, Union

from holoscan_cli.command_preview import active_preview


def resolve(path) -> Path:
    """Canonicalize a path: expand ``~``, follow symlinks, make absolute."""
    return Path(path).expanduser().resolve()


# ---- terminal color formatting -----------------------------------------------


class Color:
    """Utility class for terminal color formatting.

    ANSI codes are emitted based on the destination stream and environment:
      - NO_COLOR=<non-empty>    always strip colors (no-color.org)
      - FORCE_COLOR=<non-empty> always emit colors
      - otherwise: emit only when the destination stream is a TTY

    Callers that write to stderr should pass stream=sys.stderr so the TTY
    check targets the correct destination.
    """

    # ANSI color codes
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"

    # Text attributes
    BOLD = "\033[1m"
    RESET = "\033[0m"

    @staticmethod
    def _should_color(stream=None) -> bool:
        if os.environ.get("NO_COLOR"):
            return False
        if os.environ.get("FORCE_COLOR"):
            return True
        stream = stream or sys.stdout
        return hasattr(stream, "isatty") and stream.isatty()

    @staticmethod
    def format(text: str, color: str, bold: bool = False, stream=None) -> str:
        """Format text with color and optional bold attribute.

        Returns plain text (no ANSI codes) when the destination stream is not
        a TTY, or when NO_COLOR is set. Set FORCE_COLOR to override.
        """
        if not Color._should_color(stream):
            return text
        result = color
        if bold:
            result += Color.BOLD
        result += text + Color.RESET
        return result

    def _create_color_method(color_code: str):
        """Create a color method for the given color code"""

        def color_method(text: str, bold: bool = False, stream=None) -> str:
            return Color.format(text, color_code, bold, stream=stream)

        return color_method

    # Create color methods dynamically
    red = _create_color_method(RED)
    green = _create_color_method(GREEN)
    yellow = _create_color_method(YELLOW)
    blue = _create_color_method(BLUE)
    cyan = _create_color_method(CYAN)
    white = _create_color_method(WHITE)


# ---- logging primitives ------------------------------------------------------


def get_timestamp() -> str:
    """Get current timestamp in the format used by the bash script"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def format_cmd(command: str, is_dryrun: bool = False) -> str:
    """Format command output with consistent timestamp and color formatting"""
    timestamp = Color.blue(get_timestamp())
    if is_dryrun:
        dryrun_tag = Color.cyan("[dryrun]")
        return f"{timestamp} {dryrun_tag} {Color.white('$')} {Color.green(command)}"
    return f"{timestamp} {Color.white('$')} {Color.green(command)}"


def info(message: str) -> None:
    """Print informational message with consistent formatting"""
    print(f"{Color.yellow('INFO:')} {message}")


def fatal(message: str, *, exit_code: int = 1) -> NoReturn:
    """Print an error message to stderr and exit.

    Includes a short Python backtrace only when root logging is enabled for
    ``DEBUG`` (for example ``holoscan --log-level DEBUG ...``) so expected
    user and configuration errors do not look like unhandled CLI crashes.
    """
    err = sys.stderr
    print(f"{Color.red('Error:', bold=True, stream=err)} {message}", file=err)
    if logging.getLogger().isEnabledFor(logging.DEBUG):
        print("\nBacktrace: ...", file=err)
        traceback.print_list(traceback.extract_stack()[:-1][-3:], file=err)
    sys.exit(exit_code)


def warn(message: str) -> None:
    print(f"{Color.yellow('WARNING:', stream=sys.stderr)} {message}", file=sys.stderr)


def format_long_command(cmd: List[str], max_line_length: int = 80) -> str:
    """Format a long command into multiple lines for better readability

    Args:
        cmd: Command to format as a list of strings
        max_line_length: Maximum line length before wrapping

    Returns:
        Formatted command string with line continuations
    """
    if not cmd:
        return ""

    # Check if total command length exceeds max length
    total_length = sum(len(arg) + 1 for arg in cmd) - 1
    if total_length <= max_line_length:
        return " ".join(cmd)

    # Start with the first command
    formatted = cmd[0]
    current_line = cmd[0]

    # Common patterns that suggest good break points
    break_patterns = {
        "--",  # Long options
        "-",  # Short options
        "&&",  # Command chaining
        "||",  # Command chaining
        "|",  # Pipes
        ";",  # Command separator
        ">",  # Output redirection
        "<",  # Input redirection
        ">>",  # Append redirection
        "2>",  # Error redirection
    }

    for i, arg in enumerate(cmd[1:]):
        # Check if this is a good place to break
        should_break = (
            # Break if we exceed max length
            len(current_line) + len(arg) + 1 > max_line_length
            or
            # Break before common command separators
            any(arg.startswith(pattern) for pattern in break_patterns)
            or
            # Break after common command separators
            any(cmd[i].endswith(pattern) for pattern in break_patterns)
        )

        if should_break:
            formatted += " \\\n    " + arg
            current_line = arg
        else:
            formatted += " " + arg
            current_line += " " + arg

    return formatted


# ---- subprocess execution + explicit privilege elevation ---------------------


# exec preserves ignored signals. Reset the signals Python normally restores
# when starting a child process.
_RESTORE_SIGNAL_NAMES = ("SIGPIPE", "SIGXFZ", "SIGXFSZ")


def _replace_process(argv: List[str], env: Mapping[str, str]) -> NoReturn:
    """Replace this process with ``argv``. Only raises if ``exec`` fails."""
    sys.stdout.flush()
    sys.stderr.flush()

    for name in _RESTORE_SIGNAL_NAMES:
        signum = getattr(signal, name, None)
        if signum is not None:
            signal.signal(signum, signal.SIG_DFL)

    os.execvpe(argv[0], argv, env)


def _restore_terminal(fd: int, group: int) -> None:
    # Reclaiming the terminal from the background would otherwise stop us.
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTTOU})
    try:
        with contextlib.suppress(OSError):
            os.tcsetpgrp(fd, group)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)


@contextlib.contextmanager
def _foreground_terminal(group: int):
    """Lend our foreground terminal to a child group, even with redirected stdin."""
    handed_off = False
    with contextlib.ExitStack() as stack:
        with contextlib.suppress(OSError):
            terminal = stack.enter_context(open(os.ctermid(), "rb"))
            fd = terminal.fileno()
            parent = os.getpgrp()
            if os.tcgetpgrp(fd) == parent:
                os.tcsetpgrp(fd, group)
                stack.callback(_restore_terminal, fd, parent)
                handed_off = True
        yield handed_off


@contextlib.contextmanager
def termination_signals(handler):
    """Temporarily replace the CLI cancellation handler during a foreground step."""
    with contextlib.ExitStack() as stack:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(sig) is None:
                    continue  # Native handlers cannot be restored by signal.signal.
                previous = signal.signal(sig, handler)
                stack.callback(signal.signal, sig, previous)
        yield


def _wait_foreground(child: subprocess.Popen) -> None:
    """Mirror job stops to the shell and resume the child after regaining the terminal."""
    resume = False
    while True:
        with _foreground_terminal(child.pid) as handed_off:
            if resume:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGCONT)
            _, status = os.waitpid(child.pid, os.WUNTRACED)
            if not os.WIFSTOPPED(status):
                child.returncode = os.waitstatus_to_exitcode(status)
                return
        # A child that accessed the terminal before handoff needs a retry,
        # not a job stop. For Ctrl-Z, return the terminal before suspending.
        resume = True
        if handed_off and os.WSTOPSIG(status) in (signal.SIGTTIN, signal.SIGTTOU):
            continue
        os.kill(os.getpid(), signal.SIGSTOP)


def _run_foreground(
    argv, *, check: bool, build_step: bool, **kwargs
) -> subprocess.CompletedProcess:
    """Wait for a foreground command and relay cancellation while reporting its result."""
    if threading.current_thread() is not threading.main_thread():
        return subprocess.run(argv, check=check, **kwargs)

    # A separate group lets us cancel CTest, its shell and its test processes
    # together without signalling the calling script or the CLI itself.
    child = None
    cancelled = None

    def forward(signum, _frame):
        nonlocal cancelled
        cancelled = signum
        if child is not None and child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signum)

    command = argv
    if build_step:
        # Ctrl-C goes only to the foreground group. Keep a shell in that group
        # to remember the interrupt even if the build tool exits successfully.
        # Traps run after the tool finishes. Pass argv verbatim as positional args.
        with contextlib.suppress(OSError), open(os.ctermid(), "rb"):
            script = "trap 'exit 130' INT; trap 'exit 143' TERM; trap 'exit 129' HUP; \"$@\""
            command = ["/bin/sh", "-c", script, "holoscan-build", *argv]

    with termination_signals(forward):
        with subprocess.Popen(command, process_group=0, **kwargs) as child:
            if cancelled is not None:  # Signal arrived while starting the child.
                forward(cancelled, None)
            _wait_foreground(child)
    # A build can handle SIGTERM and return success. Do not launch the next step.
    if cancelled is not None:
        raise SystemExit(128 + cancelled)
    result = subprocess.CompletedProcess(argv, child.returncode)
    if check:
        result.check_returncode()
    return result


def run_command(
    cmd: Union[str, List[str]],
    dry_run: bool = False,
    check: bool = True,
    as_root: bool = False,
    preserve_env: Optional[Iterable[str]] = None,
    replace_process: bool = False,
    display_override: Optional[Union[str, List[str]]] = None,
    forward_signals: bool = False,
    build_step: bool = False,
    **kwargs,
) -> subprocess.CompletedProcess:
    """Run a command, optionally elevated with ``sudo``.

    Elevation is explicit and per-operation; ``sudo`` is prepended only when
    ``as_root`` is set and the process is not already root. ``preserve_env``
    names the only variables the elevated command receives beyond sudo's reset
    environment; root keeps its own HOME (-H). PATH/``LD_*``/``PYTHON*`` are
    re-applied via ``/usr/bin/env`` (sudo and ld.so scrub them); all other
    names go through ``--preserve-env`` so their values — possibly secrets —
    stay out of the world-readable /proc/<pid>/cmdline. Missing sudo fails
    clearly rather than running unprivileged.

    ``replace_process`` is only for the final foreground application. It uses
    ``exec`` so the Python CLI cannot also receive terminal signals or overwrite
    the application's status. Do not use it for builds or the host Docker
    launch, where the caller must continue for cleanup. A dry run only prints.
    ``forward_signals`` supervises a foreground process with inherited or
    file-backed streams when JSON output needs the CLI to remain alive.
    ``build_step`` also propagates terminal interrupts from supervised builds
    so a graceful exit cannot start the next step.
    ``display_override`` may provide a redacted command for logs and command
    diagnostics while ``cmd`` remains the exact argv that is executed.
    """
    if preserve_env is not None and not as_root:
        raise ValueError("preserve_env requires as_root=True")
    if build_step and isinstance(cmd, str):
        raise ValueError("build_step requires an argv list")
    if replace_process:
        if isinstance(cmd, str):
            raise ValueError("replace_process requires an argv list, not a shell command string")
        if kwargs.get("env") is None:
            raise ValueError("replace_process requires an explicit environment")

    display_value = cmd if display_override is None else display_override
    elevate = as_root and os.geteuid() != 0
    sudo_prefix: List[str] = []
    sudo_display_prefix: List[str] = []
    if elevate:
        sudo = shutil.which("sudo") or ""
        if not sudo:
            if dry_run:
                sudo = "sudo"  # display only; a dry run executes nothing
            else:
                display = (
                    display_value
                    if isinstance(display_value, str)
                    else " ".join(str(x) for x in display_value)
                )
                fatal(
                    "This step needs root privileges but 'sudo' is not available:\n"
                    f"  {display}\n"
                    "Re-run it as an administrator, or install sudo."
                )
        sudo_prefix = [sudo]
        sudo_display_prefix = [sudo]
        if preserve_env is not None:
            env = kwargs.get("env")
            if env is None:
                env = os.environ
            present = [name for name in sorted(set(preserve_env)) if name in env]
            reapply = [
                name for name in present if name == "PATH" or name.startswith(("LD_", "PYTHON"))
            ]
            passthrough = [name for name in present if name not in reapply]
            sudo_prefix.append("-H")
            sudo_display_prefix.append("-H")
            if passthrough:
                keep = f"--preserve-env={','.join(passthrough)}"
                sudo_prefix.append(keep)
                sudo_display_prefix.append(keep)
            if reapply:
                sudo_prefix.append("/usr/bin/env")
                sudo_display_prefix.append("/usr/bin/env")
                for name in reapply:
                    sudo_prefix.append(f"{name}={env[name]}")
                    sudo_display_prefix.append(f"{name}=<preserved>")

    if isinstance(cmd, str):
        prefix = shlex.join(sudo_prefix)
        exec_cmd: Union[str, List[str]] = f"{prefix} {cmd}" if elevate else cmd
    else:
        argv = [str(x) for x in cmd]
        exec_cmd = [*sudo_prefix, *argv] if elevate else argv

    if isinstance(display_value, str):
        display_prefix = shlex.join(sudo_display_prefix)
        display_cmd = f"{display_prefix} {display_value}" if elevate else display_value
    else:
        display_argv = [str(x) for x in display_value]
        display_argv = [*sudo_display_prefix, *display_argv] if elevate else display_argv
        quoted = [f'"{x}"' if " " in x else x for x in display_argv]
        display_cmd = format_long_command(quoted) if dry_run else " ".join(quoted)

    if elevate:
        print(Color.yellow("[system] elevating with sudo"))
    if dry_run:
        preview = active_preview.get()
        if preview and preview.is_local:
            value = cmd if preview.include_args else display_value
            if isinstance(value, list):
                preview.local([str(x) for x in value], sudo_display_prefix, kwargs.get("env", {}))
        print(format_cmd(display_cmd, is_dryrun=True))
        # Return the same args shape as a real run (the exec argv/command,
        # not the display string), so callers can inspect .args uniformly.
        return subprocess.CompletedProcess(exec_cmd, 0)

    print(format_cmd(display_cmd))
    if replace_process:
        _replace_process(exec_cmd, kwargs["env"])
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        if forward_signals:
            return _run_foreground(exec_cmd, check=check, build_step=build_step, **kwargs)
        return subprocess.run(exec_cmd, check=check, **kwargs)
    except subprocess.CalledProcessError as e:
        print(f"Non-zero exit code running command: {display_cmd}")
        print(f"Exit code: {e.returncode}")
        sys.exit(e.returncode)


def write_system_file(
    path: Union[str, "os.PathLike[str]"],
    content: Union[str, bytes],
    dry_run: bool = False,
) -> None:
    """Write ``content`` to a root-owned ``path`` via ``sudo tee``.

    Do not build ``sudo sh -c 'echo ... > /etc/...'``: that redirection runs in
    the *unprivileged* shell. ``tee`` runs as the elevated process, so the write
    itself is privileged. When already root, ``tee`` runs directly.
    """
    is_bytes = isinstance(content, bytes)
    run_command(
        ["tee", str(path)],
        as_root=True,
        dry_run=dry_run,
        input=content,
        text=not is_bytes,
        stdout=subprocess.DEVNULL,
    )


def run_info_command(cmd: List[str], cwd: Optional[str] = None) -> Optional[str]:
    """Run a command for information gathering and return stripped output or None if failed"""
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, cwd=cwd).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
