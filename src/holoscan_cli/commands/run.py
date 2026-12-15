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

"""``holoscan run`` — build and run a source project locally or in a container."""

import argparse
import os
import shlex
import shutil
from pathlib import Path

from holoscan_cli.command_preview import active_preview, add_json_options
from holoscan_cli.command_result import CommandResult, command_result
from holoscan_cli.commands.build import (
    build_project_locally,
    make_local_build_command,
)
from holoscan_cli.commands.registry import help_for
from holoscan_cli.container.parsers import (
    add_configure_args,
    add_docker_build_args,
    add_local_container_args,
)
from holoscan_cli.metadata.utils import normalize_language
from holoscan_cli.utils.docker import (
    apply_container_cli_overrides,
    get_entrypoint_command_args,
    resolve_cli_docker_opts,
)
from holoscan_cli.utils.holohub import (
    build_holohub_path_mapping,
    check_skip_builds,
    is_env_request_local_build,
    replace_placeholders,
    update_env,
)
from holoscan_cli.utils.io import fatal, format_cmd, run_command
from holoscan_cli.utils.project import (
    append_configure_args,
    report_effective_configuration,
    resolve_effective_build_type,
)
from holoscan_cli.utils.sdk import get_sdk_python_paths, resolve_local_sdk_dir


def _transient_builder_docker_opts(docker_opts):
    """Keep build-relevant options while removing app lifecycle and user options.

    The transient builder always runs as the invoking user so the build tree
    stays user-owned — the reason ``--as-root`` no longer elevates the build
    phase — hence ``--user``/``-u`` are dropped along with lifecycle options
    that only make sense for the app container. To build under a specific UID,
    use the two-step flow, where each phase takes its own options unfiltered:
    ``build --docker-opts '--user ...'`` then ``run --no-local-build``.
    """
    tokens = shlex.split(docker_opts or "")
    filtered = []
    options_with_value = {"--cidfile", "--name", "--restart", "--user", "-u"}
    standalone_options = {"--detach", "--rm", "-d"}
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in options_with_value:
            index += 2
            continue
        if token in standalone_options or any(
            token.startswith(f"{option}=") for option in options_with_value | standalone_options
        ):
            index += 1
            continue
        if token.startswith("-u") and not token.startswith("--"):
            index += 1
            continue
        short_options = token[1:]
        if (
            token.startswith("-")
            and not token.startswith("--")
            and "d" in short_options
            and set(short_options) <= {"d", "i", "t", "P"}
        ):
            short_options = short_options.replace("d", "")
            if short_options:
                filtered.append(f"-{short_options}")
            index += 1
            continue
        filtered.append(token)
        index += 1
    filtered.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
    return shlex.join(filtered)


def register_run_parser(
    cli, subparsers, *, container_build, container_run
) -> argparse.ArgumentParser:
    """Register the ``run`` subcommand."""
    parser = subparsers.add_parser(
        "run",
        help=help_for("run"),
        parents=[container_build, container_run],
        epilog="Arguments after -- are appended to the application command, after --run-args.",
    )
    parser.add_argument(
        "project",
        help="Project to run (executes its metadata.json run command as project code)",
    )
    parser.add_argument("mode", nargs="?", help="Mode to run (optional)")
    add_local_container_args(parser, "Run")
    parser.add_argument("--verbose", action="store_true", help="Print extra output")
    add_json_options(parser)
    parser.add_argument(
        "--dryrun", action="store_true", help="Print commands without executing them"
    )
    parser.add_argument(
        "--language", choices=["cpp", "python"], help="Specify language implementation"
    )
    parser.add_argument(
        "--build-type",
        help=(
            "Build type (debug, release, rel-debug). Precedence: this option, "
            "CMAKE_BUILD_TYPE, selected mode, then release"
        ),
    )
    parser.add_argument(
        "--run-args",
        help="Additional arguments to pass to the application executable, "
        "example: --run-args=--flag or --run-args '-c config/file'",
    )
    parser.add_argument(
        "--nsys-args",
        help="Options for nsys profile, replacing --trace=cuda,vulkan,nvtx,osrt. "
        "Implies --nsys-profile; use --nsys-args='--trace=nvtx --sample=none "
        "--backtrace=none --cpuctxsw=none' for NVTX-only tracing",
    )
    parser.add_argument(
        "--build-with",
        dest="with_operators",
        help=(
            "Complete operator selection, separated by semicolons (;). Replaces the "
            "selected mode's build.depends; use --build-with= to clear it"
        ),
    )
    parser.add_argument(
        "--parallel", help="Number of parallel build jobs (e.g. --parallel $(($(nproc)-1)))"
    )
    parser.add_argument(
        "--pkg-generator", default="DEB", help="Package generator for cpack (default: DEB)"
    )
    parser.add_argument(
        "--no-local-build",
        action="store_true",
        help="Skip building and just run the application",
    )
    add_docker_build_args(parser)
    add_configure_args(parser)
    parser.set_defaults(func=lambda args: handle_run(cli, args))
    return parser


def handle_run(cli, args: argparse.Namespace) -> None:
    """Handle run command."""
    with command_result("run", args) as result:
        _run(cli, args, result)


def _run(cli, args: argparse.Namespace, result: CommandResult | None) -> None:
    from holoscan_cli.cli import in_container_cli_command

    preview = active_preview.get()
    nsys_args = getattr(args, "nsys_args", None)
    profile_args = ["--trace=cuda,vulkan,nvtx,osrt"]
    if nsys_args is not None:
        args.nsys_profile = True
        try:
            profile_args = shlex.split(nsys_args)
        except ValueError as exc:
            fatal(f"Invalid --nsys-args: {exc}")

    # Handle mode-specific configuration
    project_data = cli.find_project(args.project, language=args.language)
    mode_name, mode_config = cli.resolve_mode(project_data, getattr(args, "mode", None))
    cli.validate_mode(mode_name, mode_config)
    language = normalize_language(
        args.language if args.language else project_data.get("metadata", {}).get("language", None)
    )

    # Ensure mode_config is a dictionary
    mode_config = mode_config if mode_config is not None else {}

    # Print mode name if it was explicitly requested by user (not implicitly resolved)
    if mode_config:
        print(f"Running {args.project} in '{mode_name}' mode")

    # Get run configuration
    run_config = mode_config.get("run", project_data.get("metadata", {}).get("run", {}))

    if not run_config:
        fatal(f"Project '{args.project}' does not have a run configuration")

    # Get mode-specific build environment variables
    build_mode_env = mode_config.get("env", {}).copy()
    update_env(build_mode_env, mode_config.get("build", {}).get("env", {}))
    effective_build_type = resolve_effective_build_type(args.build_type, build_mode_env)

    # Get mode-specific run environment variables
    run_mode_env = mode_config.get("env", {}).copy()
    update_env(run_mode_env, run_config.get("env", {}))

    # Check if builds should be skipped
    skip_docker_build, skip_local_build = check_skip_builds(args)

    # Check if local mode is requested
    is_local_mode = (
        args.local
        if args.local is not None
        else is_env_request_local_build(build_mode_env, run_mode_env)
    )
    location_mode_environment = (
        run_mode_env if "HOLOSCAN_CLI_BUILD_LOCAL" in run_mode_env else build_mode_env
    )
    # Apply mode-specific build configuration for build process
    build_args = cli.get_effective_build_config(args, mode_config)

    # Apply mode-specific run configuration
    run_args = cli.get_effective_run_config(args, mode_config)

    if result is not None:
        result.build_dir = str(cli.DEFAULT_BUILD_PARENT_DIR / args.project)
        result.fields.update(mode=mode_name, language=language)

    if is_local_mode:
        report_effective_configuration(
            args,
            mode_name=mode_name,
            mode_config=mode_config,
            location_mode_environment=location_mode_environment,
            effective_build_type=effective_build_type,
            is_local_mode=True,
            default_sdk_root=cli.DEFAULT_SDK_DIR,
            include_configure=True,
        )
        cli_docker_opts = resolve_cli_docker_opts(args)
        if cli_docker_opts:
            fatal(
                "Container arguments were provided with `--docker-opts` but a non-containerized build was requested."
            )
        if skip_local_build:
            # Skip building; reuse previously resolved project_data and build directory
            build_dir = cli.DEFAULT_BUILD_PARENT_DIR / args.project
            if not build_dir.is_dir() and not args.dryrun:
                fatal(
                    f"The build directory {build_dir} for this application does not exist.\n"
                    f"Did you forget to build the application first? Try running:\n"
                    f"  {cli.script_name} build {args.project}"
                )
        else:
            build_dir, project_data = build_project_locally(
                cli,
                project_name=args.project,
                language=args.language if hasattr(args, "language") else None,
                build_type=args.build_type,
                with_operators=build_args.get("with_operators"),
                dryrun=args.dryrun,
                verbose=args.verbose,
                pkg_generator=getattr(args, "pkg_generator", "DEB"),
                parallel=getattr(args, "parallel", None),
                configure_args=build_args.get("configure_args"),
                extra_env=build_mode_env,
                local_sdk_root=getattr(args, "local_sdk_root", None),
                forward_signals=result is not None,
            )

        if result is not None:
            result.build_dir = str(build_dir)
        # Build path mapping
        path_mapping = build_holohub_path_mapping(
            holohub_root=cli.HOLOHUB_ROOT,
            project_data=project_data,
            build_dir=build_dir,
            data_dir=cli.DEFAULT_DATA_DIR,
            prefix=cli.prefix,
            verbose=args.dryrun,
        )

        # Set up run environment variables
        run_env = os.environ.copy()
        sdk_environment = os.environ.copy()
        update_env(
            sdk_environment,
            build_mode_env,
            overwrite=False,
            project_defaults_are_lower=True,
        )
        sdk_dir = resolve_local_sdk_dir(
            cli.DEFAULT_SDK_DIR,
            getattr(args, "local_sdk_root", None),
            environ=sdk_environment,
        )
        run_env["PYTHONPATH"] = ":".join(
            [
                run_env.get("PYTHONPATH", ""),
                *get_sdk_python_paths(sdk_dir),
                f"{build_dir}/python/lib",
                str(cli.HOLOHUB_ROOT),
            ]
        )
        run_env["HOLOSCAN_CLI_DATA_PATH"] = str(cli.DEFAULT_DATA_DIR)
        run_env["HOLOSCAN_INPUT_PATH"] = run_env.get(
            "HOLOSCAN_INPUT_PATH", str(cli.DEFAULT_DATA_DIR)
        )
        # Apply mode environment variables (mode.run.env takes precedence over run.env)
        update_env(
            run_env,
            run_mode_env,
            path_mapping,
            verbose=(args.verbose or args.dryrun),
            overwrite=False,
            project_defaults_are_lower=True,
        )

        # Parse the template before inserting paths: quotes, backslashes, and
        # whitespace in a resolved path are literal characters in one argument.
        cmd = [
            replace_placeholders(arg, path_mapping) for arg in shlex.split(run_config["command"])
        ]

        # Use effective run args (which may come from mode or CLI)
        effective_run_args = run_args.get("run_args")
        if effective_run_args:
            cmd.extend(shlex.split(effective_run_args))

        if language == "cpp":
            if not build_dir.is_dir() and not args.dryrun:
                fatal(
                    f"The build directory {build_dir} for this application does not exist.\n"
                    f"Did you forget to '{cli.script_name} build {args.project}'?"
                )

        workdir_spec = run_config.get("workdir", f"{cli.prefix}app_bin")
        if not workdir_spec:
            target_dir = Path(path_mapping.get(f"{cli.prefix}root", "."))
        elif workdir_spec in path_mapping:
            target_dir = Path(path_mapping[workdir_spec])
        else:
            target_dir = Path(replace_placeholders(str(workdir_spec), path_mapping, run_env))
        print(format_cmd("cd " + str(target_dir), is_dryrun=args.dryrun))
        if not args.dryrun:
            os.chdir(target_dir)

        # Print environment setup
        if args.verbose or args.dryrun:
            print(format_cmd("export PYTHONPATH=" + run_env["PYTHONPATH"], is_dryrun=args.dryrun))
            print(
                format_cmd(
                    "export HOLOSCAN_CLI_DATA_PATH=" + run_env["HOLOSCAN_CLI_DATA_PATH"],
                    is_dryrun=args.dryrun,
                )
            )
            print(
                format_cmd(
                    "export HOLOSCAN_INPUT_PATH=" + run_env["HOLOSCAN_INPUT_PATH"],
                    is_dryrun=args.dryrun,
                )
            )

        # `run.command` is intentionally executable project configuration. Keep
        # plain strings out of a shell: projects that need shell semantics must
        # request an interpreter explicitly (for example, `bash -c ...`).
        cmd_to_run = cmd
        cmd_to_run.extend(getattr(args, "_trailing_args", []))

        # Handle Nsight Systems profiling. Nsight checks permissions for the
        # requested collectors; NVTX-only tracing does not need CPU perf events.
        if args.nsys_profile:
            if (
                not shutil.which("nsys")
                and not os.path.isdir("/opt/nvidia/nsys-host")
                and not args.dryrun
            ):
                fatal(
                    "Nsight Systems CLI command 'nsys' not found. No Nsight installation from the host is also mounted."
                )
            nsys_cmd = "/opt/nvidia/nsys-host/bin/nsys" if not shutil.which("nsys") else "nsys"

            cmd_to_run = [nsys_cmd, "profile", *profile_args, *cmd_to_run]
        as_root = getattr(args, "as_root", False)
        # sudo resets the environment; list every variable the elevated app
        # needs, including the project-declared run/mode env keys.
        root_env = {
            "PATH",
            "PYTHONPATH",
            "PYTHONHOME",
            "LD_LIBRARY_PATH",
            "LD_PRELOAD",
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "XAUTHORITY",
            "XDG_RUNTIME_DIR",
            "CUDA_VISIBLE_DEVICES",
            "NVIDIA_VISIBLE_DEVICES",
            *(name for name in run_env if name.startswith("HOLOSCAN_")),
            *run_mode_env,
        }
        # Only a JSON invocation must remain alive to report the child's status.
        if preview:
            preview.local_cwd = target_dir
        run_command(
            cmd_to_run,
            env=run_env,
            dry_run=args.dryrun,
            as_root=as_root,
            preserve_env=root_env if as_root else None,
            replace_process=result is None,
            forward_signals=result is not None,
        )
    else:
        container = cli.make_project_container(
            project_name=args.project,
            language=args.language if hasattr(args, "language") else None,
        )
        apply_container_cli_overrides(args, container)
        container.result = result
        container.dryrun = args.dryrun
        container.verbose = args.verbose
        report_effective_configuration(
            args,
            mode_name=mode_name,
            mode_config=mode_config,
            location_mode_environment=location_mode_environment,
            effective_build_type=effective_build_type,
            is_local_mode=False,
            default_sdk_root=cli.DEFAULT_SDK_DIR,
            container=container,
            include_build=not skip_docker_build,
            include_run=True,
            include_configure=True,
        )
        if not skip_docker_build:
            container.build(
                docker_file=args.docker_file,
                base_img=args.base_img,
                img=args.img,
                no_cache=args.no_cache,
                build_args=build_args.get("build_args"),
                mode_build_args=build_args.get("mode_build_args"),
                cuda_version=getattr(args, "cuda", None),
                extra_scripts=getattr(args, "extra_scripts", []),
            )
        run_tokens = [*shlex.split(in_container_cli_command()), "run", str(args.project)]
        # Only add mode name if it was explicitly requested by user (not implicitly resolved)
        if mode_name and getattr(args, "mode", None) is not None:
            run_tokens.append(str(mode_name))
        if language:
            run_tokens.extend(["--language", str(language)])
        run_tokens.append("--local")
        if args.verbose:
            run_tokens.append("--verbose")
        run_tokens.extend(["--build-type", effective_build_type])
        if getattr(args, "pkg_generator", None) and args.pkg_generator != "DEB":
            run_tokens.extend(["--pkg-generator", str(args.pkg_generator)])
        if args.nsys_profile:
            run_tokens.append("--nsys-profile")
        if nsys_args is not None:
            run_tokens.append(f"--nsys-args={nsys_args}")
        if skip_local_build:
            run_tokens.append("--no-local-build")
        if getattr(args, "with_operators", None) is not None:
            run_tokens.append(f"--build-with={args.with_operators}")
        if hasattr(args, "run_args") and args.run_args:
            run_tokens.append(f"--run-args={args.run_args}")
        if getattr(args, "parallel", None) is not None:
            run_tokens.extend(["--parallel", str(args.parallel)])
        append_configure_args(run_tokens, args)

        img = container.resolve_run_image(getattr(args, "img", None))
        if result is not None:
            result.image = img
        docker_opts = run_args.get("docker_opts", build_args.get("docker_opts", ""))
        mode_docker_opts = run_args.get("mode_docker_opts", build_args.get("mode_docker_opts"))
        effective_docker_opts = container.compose_run_args(
            mode_docker_opts=mode_docker_opts,
            docker_opts=docker_opts,
        )
        as_root = getattr(args, "as_root", False)
        if as_root and not skip_local_build:
            build_cmd = make_local_build_command(
                in_container_cli_command(),
                args,
                mode_name,
                language,
                effective_build_type,
            )
            builder_docker_opts = _transient_builder_docker_opts(effective_docker_opts)
            builder_opts_extra, builder_extra_args = get_entrypoint_command_args(
                img, build_cmd, builder_docker_opts, dry_run=args.dryrun
            )
            if builder_opts_extra:
                builder_docker_opts = f"{builder_docker_opts} {builder_opts_extra}".strip()
            container.run(
                limit_build_parallelism=True,
                img=img,
                local_sdk_root=getattr(args, "local_sdk_root", None),
                enable_x11=getattr(args, "enable_x11", True),
                ssh_x11=getattr(args, "ssh_x11", False),
                as_root=False,
                effective_docker_opts=builder_docker_opts,
                forward_env=getattr(args, "forward_env", None),
                add_volumes=getattr(args, "add_volume", None),
                extra_args=builder_extra_args,
            )
            run_tokens.append("--no-local-build")

        trailing_args = getattr(args, "_trailing_args", [])
        if preview and not preview.include_args:
            run_tokens = [
                (
                    token.split("=", 1)[0] + "=<hidden>"
                    if token.startswith(("--run-args=", "--nsys-args="))
                    else token
                )
                for token in run_tokens
            ]
            if trailing_args:
                trailing_args = ["<application arguments hidden>"]
        if trailing_args:
            run_tokens.extend(["--", *trailing_args])
        run_cmd = shlex.join(run_tokens)

        app_docker_opts = effective_docker_opts
        docker_opts_extra, extra_args = get_entrypoint_command_args(
            img, run_cmd, app_docker_opts, dry_run=args.dryrun
        )
        if docker_opts_extra:
            app_docker_opts = f"{app_docker_opts} {docker_opts_extra}".strip()
        container.run(
            img=img,
            local_sdk_root=getattr(args, "local_sdk_root", None),
            enable_x11=getattr(args, "enable_x11", True),
            ssh_x11=getattr(args, "ssh_x11", False),
            # Keep the exec'd application out of the PID-namespace init slot,
            # where default-disposition signals have special semantics.
            use_tini=True,
            persistent=getattr(args, "persistent", False),
            nsys_profile=getattr(args, "nsys_profile", False),
            nsys_location=getattr(args, "nsys_location", ""),
            as_root=as_root,
            effective_docker_opts=app_docker_opts,
            forward_env=getattr(args, "forward_env", None),
            add_volumes=getattr(args, "add_volume", None),
            enable_mps=getattr(args, "mps", False),
            extra_args=extra_args,
        )
