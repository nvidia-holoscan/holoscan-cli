# Holoscan CLI reference

Use `holoscan` directly in a standalone Holoscan Module repository. Other
repositories may provide wrappers that add their own defaults; follow that
repository's guidance when using a wrapper.

This reference describes the CLI 5.x command surface. Check
`holoscan version --json` and `holoscan <command> --help` for the installed
version. CLI versions do not select or guarantee a matching SDK version.

## Select a project and environment

Follow the [installation and standalone quick start](README.md#installation).
Inside a generated module, `uv run --only-group dev holoscan` uses its committed
development dependencies without the module's runtime dependencies. With an
activated pip environment, use `holoscan` directly.

The CLI discovers the project root from the current directory and its
ancestors. To select a different root, place the global option before the
command:

```bash
holoscan --project-root /path/to/holoscan-my-sensor list --json
```

See [configuration](CONFIGURATION.md) for root selection, project settings,
SDK discovery, environment variables, and option precedence.

### Standalone applications

An application can keep its Holoscan `metadata.json` directly in its project
directory, without an `applications/` parent or a Module descriptor. Outside a
project, [`holoscan create my_app --template application`](#create-an-application)
creates one:

```text
my_app/
├── metadata.json
├── CMakeLists.txt
└── ...
```

From `my_app/` or one of its child directories:

```bash
holoscan list --json
holoscan build my_app --local --dryrun --verbose
holoscan run my_app --local --dryrun --verbose
```

The project selector is the directory name (`my_app`), while `application.name`
remains its display name. The CLI preserves the selector when entering a
container whose workspace directory has a different name. Builds and runs
still require the application's build files, run configuration, and SDK.

Standalone discovery includes only the root `metadata.json`. Nested applications
retain their enclosing Module's context; use `--project-root` to select the
application explicitly.
See [metadata discovery](CONFIGURATION.md#metadata-discovery) for recognition
rules, file-size limits, and search-path overrides.

## Commands

| Command | Purpose |
| --- | --- |
| `create <name>` | Scaffold a Holoscan Module, an application, or a selected project template. |
| `list` | Discover projects and their types. |
| `modes <project>` | Inspect a project's supported modes. |
| `build [project] [mode]` | Configure and build a project. |
| `run <project> [mode]` | Build and run an application. |
| `build-container [project] [mode]` | Build its development image. |
| `run-container [project] [mode]` | Launch its development container. |
| `test [project]` | Run the selected CTest driver. |
| `install [project] [mode]` | Build and install through the project's install rules. |
| `package [project]` | Build Holoscan Module DEB and/or wheel artifacts. |
| `lint [path]` | Run the project's pre-commit hooks. |
| `setup` | Install development dependencies or selected setup scripts. |
| `clear-cache` | Remove selected build, data, or install caches. |
| `version`, `env-info`, `env-check`, `status` | Inspect CLI version, environment, capabilities, and project state. |
| `autocompletion_list` | Print targets for shell completion. |

Read command help for accepted options and required project inputs. Metadata
and the selected mode determine available applications and their behavior.

`lint --install-dependencies` uses the project's `requirements-lint.txt` or
`utilities/requirements.lint.txt` when present. Otherwise, it installs
pre-commit and nodeenv 1.11.1 or newer.
Node runtime selection belongs to the project's `.pre-commit-config.yaml`.
Run this option explicitly to update existing lint tooling; ordinary lint
runs reuse an available pre-commit installation.

## Preview and execution

| Commands | Preview flags |
| --- | --- |
| `build-container` | `--dryrun --verbose` for text, `--dryrun --json` or `--dryrun --shell` for a host-resolved plan. |
| `build`, `run`, `run-container`, `test`, `install`, `package` | `--dryrun --verbose` |
| `create`, `lint`, `setup`, `clear-cache` | `--dryrun` |
| `list`, `modes`, `version`, `env-info`, `env-check`, `status` | Read-only; no preview needed. |

Keep the same project, mode, language, image, and effect-bearing options
between preview and execution. A dry run is not a sandbox; see the
[project trust model](README.md#project-trust-model).

```bash
uv run --only-group dev holoscan build my_sensor_pipeline --dryrun --verbose
uv run --only-group dev holoscan build my_sensor_pipeline --verbose
```

Build and run use containers by default. `--local` selects native execution;
`--no-docker-build` reuses an existing image. `run --no-local-build` also skips
building the application, so use it only when the required artifacts exist.
Standard container runs print a concise `docker run ... <image>` summary; pass
`--verbose` or `--dryrun` to print the full Docker launch command and display
forwarding diagnostics.

For dash-leading values, use `=`, for example `--configure-args=-DFEATURE=ON`.
`--build-with` replaces the mode's operator selection; `--configure-args`
appends to its CMake options. Docker argument layers are described in
[configuration](CONFIGURATION.md).

`build --target <name>` configures the project normally, then builds only that
CMake target and its dependencies. Repeat `--target` to select multiple targets;
omit it to build the default target. For example:

```bash
holoscan build my_app --target my_target
```

`build` and `test` pass the selected language to CMake: `build` uses
`--language` or the project's metadata, and `test` uses `--language`. In a
Module, or for a Module selected in a HoloHub checkout, these options start
with `module.name` in upper case, with each character other than a letter or
digit replaced by `_`. For `holoscan-my-sensor`, `--language python` passes
`-DHOLOSCAN_MY_SENSOR_BUILD_PYTHON=ON -DHOLOSCAN_MY_SENSOR_BUILD_CPP=OFF`.
HoloHub projects read `HOLOHUB_BUILD_PYTHON` and `HOLOHUB_BUILD_CPP`. Modules
still receive these too, but should read their own names; a later release will
stop passing the HoloHub names to Modules. Other CMake variables keep their
HoloHub names: the bundled CMake helpers read `HOLOHUB_BUILD_OPERATORS` (from
`--build-with`), `HOLOHUB_PYTHON_MODULE_OUT_DIR`, and
`HOLOHUB_EXT_OP_<op>_PROVIDER`, and HoloHub applications read the data folder
from `HOLOHUB_DATA_DIR`.

Arguments after the first `--` are forwarded according to the subcommand:

| Subcommand | Destination |
| --- | --- |
| `build` | `cmake --build` options, after the CLI's build options. |
| `build-container` | Docker build options, after `--build-args`. |
| `run` | Application arguments, after `--run-args`. |
| `run-container` | A command inside the container. |

Put Holoscan options before `--`; `--help` after it belongs to the destination.
For `build`, a second `--` forwards options to the underlying build tool:

```bash
holoscan build my_app -- --clean-first --verbose
holoscan build my_app -- --target my_target
holoscan build my_app -- -- -v  # Ninja options for a Ninja build directory
holoscan build-container my_app -- --progress plain --label "description=My app"
holoscan run my_app -- --input "data/my input.json"
```

`build` still configures normally. Forwarded options do not change the configure
step or automatic packaging. Use the CLI's `--target` before `--` to skip
automatic CPack for a package project. Existing named options remain supported.

For `build`, `build-container`, and `run`, argument boundaries are preserved,
including empty arguments. The CLI does not expand shell variables in forwarded
arguments; your shell processes quoting and expansions before invoking the CLI.
`run` splits a mode's `run.command` into arguments before it expands path
placeholders, so an expanded path with spaces, quotes, or backslashes stays one
argument. Quote multiword arguments in the command as in a shell.

`run-container` supports two forms after `--` without host-side variable
expansion:

- **Multiple arguments** preserve exact argument boundaries (including spaces,
  quotes, and empty strings) via shell quoting:

  ```bash
  holoscan run-container my_app -- python3 -c "print('hello world')"
  holoscan run-container my_app -- python3 -m unittest -k "test one" -v
  ```

- **A single argument** is passed as a shell command with the container's normal
  shell entrypoint, so shell operators (`&&`, `;`, redirects) and single-quoted
  container variables are evaluated inside the container (an explicit non-shell
  `--entrypoint` receives shell-split arguments instead):

  ```bash
  uv run --only-group dev holoscan run-container -- "holoscan list --json"
  uv run --only-group dev holoscan run-container -- 'echo "$HOME"'
  ```

### Structured build-container previews

```bash
holoscan build-container my_app --dryrun --json > build-plan.json
holoscan build-container my_app --dryrun --shell > build-plan.sh
```

Both formats resolve the Docker build for the current host. They run read-only
probes, including `docker buildx version` and, when CPU limits apply,
`docker build --help`. The CLI sets `DOCKER_BUILDKIT=1` for the help probe
and the builds so both use the same builder. Structured previews require
a working Buildx client. Plain `--dryrun` also works without Docker.

The JSON `steps` list records the probes executed during command resolution
and each planned Docker build, including extra script layers, in order.
Each step gives its argument list, working directory, and overrides to the
inherited environment. The plan records project defaults set by the CLI,
including the resolved project root when it differs from the host setting.
When Git probes clear inherited checkout settings, their arguments include
`env -u` with the variable names. The plan omits their values.
Host detection can reuse cached results. Wrapper bootstrap commands are
outside the plan. The CLI writes diagnostics to stderr.
The installed package includes the [version 1 JSON schema](src/holoscan_cli/command_plan.schema.json).

The Bash script runs the resolved build actions using those paths and the
current shell environment. Review it on the host where you generated it.
When a project, mode, environment variable, `--build-args`, or the arguments
after `--` supply raw Docker options, their values are hidden by default. JSON
marks the affected step with `redacted: true` and sets `replay.script` to `null`.
`--shell` then exits with an error and leaves stdout empty.

To include the exact options in either format, spell out `--include-build-args`
before the Docker `--` separator. The CLI rejects abbreviations of this flag.
The resulting JSON or script contains the literal arguments from **all**
those sources, which can include credentials.
For `--build-arg NAME`, Docker looks up `NAME` at build time. The script
exports CLI overrides and inherits other variables from the shell running it.

```bash
holoscan build-container my_app --dryrun --shell --include-build-args -- --progress plain
```

## CPU limits

For local Docker daemons (neither `DOCKER_HOST` nor `DOCKER_CONTEXT` is set),
`run` and `run-container` forward the caller's cgroup CPU set and CPU-time quota
separately. They do not restrict containers to the launcher's thread affinity
or shrink the permitted CPU set to match the quota.
Applications can pin threads to isolated cores when the cgroup permits those cores.
Unrestricted hosts receive no automatic CPU options.

Image builds and compile containers (`build`, `install`, `package`, `test`) keep
the affinity/quota-based smaller CPU set for tools that size parallel work from
affinity, such as `nproc`; image builds skip it when `BUILDX_BUILDER` is set.
Builds inside `run` and `run-container` use runtime limits, except that
`run --as-root` builds in a separate compile container with the smaller CPU set.
The CLI's default CMake job count uses `os.cpu_count()`, which ignores affinity.
Use `--parallel` or `CMAKE_BUILD_PARALLEL_LEVEL` to set that job count explicitly.

To choose runtime cores explicitly, use `--docker-opts='--cpuset-cpus=0,11-13'`,
not `taskset`. Supplying `--cpuset-cpus`, `--cpus`, `--cpu-quota`, or `--cpu-period`
in the configured Docker run options disables all automatic run CPU limits.

## Profile an application

Add `--nsys-profile` to `run` to launch the application under Nsight Systems
after its build completes. This works in a container or with `--local`:

```bash
holoscan run my_app --nsys-profile --dryrun --verbose
holoscan run my_app --nsys-profile
```

By default, the CLI invokes `nsys profile --trace=cuda,vulkan,nvtx,osrt`.
Use `--nsys-args` to replace that option list. For NVTX-only tracing without
CPU sampling, backtraces, or context-switch collection:

```bash
holoscan run my_app \
  --nsys-args='--trace=nvtx --sample=none --backtrace=none --cpuctxsw=none -o profile' \
  --dryrun --verbose
```

Remove `--dryrun` to capture. `--nsys-args` implies `--nsys-profile`; its
value is split using shell-style quoting, without shell expansion. An empty
value (`--nsys-args=''`) supplies no profile options, using Nsight's defaults.
Use `--run-args` separately for application arguments.

The same options work with downstream wrappers once their host and container
CLI versions include this feature.
The application's mode, environment, arguments, and working directory are
preserved. Relative output paths resolve from that working directory; for
container runs, use a writable mounted path to keep reports on the host.
Wait for Nsight to finish writing the `.nsys-rep` file after stopping the app.
Add `--force-overwrite=true` to `--nsys-args` only when replacing an existing
capture is intended.

Nsight Systems must be installed in the execution environment. Alternatively,
`--nsys-location /path/to/nsight-systems` mounts a host installation into the
container at `/opt/nvidia/nsys-host`; an `nsys` already on the container's
`PATH` takes precedence. Nsight reports permission limitations for the
requested collectors; the CLI does not change host perf settings.

`run-container --nsys-profile` only adds profiling permissions
(`--cap-add=SYS_ADMIN`). It does not start profiling or accept `--nsys-args`;
launch `nsys profile` yourself for commands run directly in that container.

## Create a module

`holoscan create my-sensor` uses the packaged module template and creates
`holoscan-my-sensor` under the current directory. `--directory` changes the
output parent. A selected application template can have different defaults.

Choose the SDK minimum explicitly with `--context holoscan_version=<version>`.
The packaged template defaults to `5.0.0` and rejects older versions; a
configured base SDK version overrides the default, and explicit context values
take precedence. `--language cpp python` (or `cpp,python`) also generates a
nanobind extension that registers the module's C++ operators with the SDK
operator registry, a Python example, and CTest-run pytest suites; the default
`--language cpp` stays C++ only. `--language python` alone creates a module whose
operators and example application are implemented in Python, with no C++ code: a
pure-Python wheel built by `package --pkg-generator WHEEL`, and a CMake project
that only stages the package and runs its pytest suite. The project name may come before or
after `--language`; a project named after a language, such as `python`, must
come first. See
[template defaults](src/holoscan_cli/templates/module/cookiecutter.json) and
[creation](src/holoscan_cli/commands/create.py). The generated module's
`README.md` and `DEVELOPER.md` document its implementation and consumer flow,
and its `AGENTS.md` gives AI coding agents its commands and boundaries.

## Create an application

`holoscan create my_app --template application` uses the packaged application
template. In a project with an `applications/` folder, such as a module or a
repository of applications, it creates `applications/my_app` and adds it to
`applications/CMakeLists.txt` with the registration command that file already
uses. The line goes in sorted order when the existing entries are sorted, one
per line, and the file has no blocks such as `if()`; otherwise it is appended.
Elsewhere, it creates `my_app` in the current directory as a
[standalone application](#standalone-applications), which has no `Dockerfile`
for container builds, so build and run it with `--local`. `--directory`
changes the output parent.

When `--directory` selects an `applications/` folder, creation registers the
application in that destination's existing `CMakeLists.txt`, even when invoked
from outside its project, and the next steps run it from that project. Other
output folders are not registered. If the `applications/` folder has no
`CMakeLists.txt`, nothing is registered, and the next steps say to add the
application to the project's CMake build. Preview with `--dryrun` to see the
destination and registration line before creating it.

In a module created by an earlier CLI release, move `enable_testing()` before
`add_subdirectory(applications)` in the module's root `CMakeLists.txt` so that
`holoscan test` finds the application's tests.

`--language cpp`, the default, generates a C++ application, and
`--language python` a Python one. Each has a `default` mode, a finite `ci` mode
that checks its own result, CTest tests, and a README with build, run, and test
commands and the usual next steps, such as data inputs, GPU data, and
operators. `--language cpp python` (or `cpp,python`) generates both
implementations of the same graph, each in its language folder with its own
`metadata.json`, and `--language` then selects one when you build, run, or test
the application. Such an application goes in a project's `applications/`
folder, because a standalone application has one `metadata.json`, at its root.
Choose the SDK minimum with `--context holoscan_version=<version>`; it defaults
to `5.0.0` or the configured base SDK version, and older versions are rejected.
Set the description and author with `--context description=...`,
`--context full_name=...`, and `--context affiliation=...`. See
[template defaults](src/holoscan_cli/templates/application/cookiecutter.json).

`--template module` and `--template application` select the packaged templates;
any other value is a template directory. To use a directory named after a
packaged template, pass a path such as `./application`.

## Test, install, and package

`test` runs the selected CTest script and prints a concise per-test summary
(status, duration, log path, and captured output for failed tests) on standard
non-verbose runs. Use `-k` / `--filter <regex>` to run only matching CTest
targets (sets `CTEST_TEST_INCLUDE`), or `--json` for a machine-readable summary
on stdout (runner output is redirected to stderr):

```bash
holoscan test my_app -k "unit|smoke"
holoscan test my_app --json
```

In a standalone module, use its documented repository-wide tests and focused
CTest/pytest targets. A module name in a multi-project repository does not
imply module-scoped test coverage. Inspect the driver's build-directory cleanup
before testing an existing workspace.

`install <module> --dev` registers a live Python build in the CLI's Python
environment, building a standalone Module first when needed. Container Python
is the default; add `--local` for the current interpreter. Inspect
`env-info --json` and use `--build-dir <directory>` to select an existing build
without rebuilding it. Otherwise the newest provider metadata or legacy hook
under the build parent selects the build for each module.
Implicit discovery warns about invalid Python metadata and skips it; invalid
metadata in an explicit `--build-dir` is an error.

For metadata-enabled SDK 5.x Modules, registration adds the build's
`python/lib` directory through a `.pth` file. The SDK discovers its
`holoscan.modules` entry point, making both `holoscan_<slug>` and
`holoscan.<slug>` available in a new Python process without setting the module's
`PYTHONPATH`. Python bindings must be built (a module created with `--language python`
has none; its build stages pure-Python package metadata instead), and older 5.x Modules must adopt
`holoscan_install_python_module_metadata()` and rebuild. Existing staged
legacy hook pairs remain supported. Each metadata-enabled Python root must
contain one Holoscan provider so registrations can be removed independently.
An installed copy of the same package in the destination site directory or
elsewhere on the effective Python import path is rejected because it would
take precedence over the build path. Remove that copy or use a clean Python
environment before registering the build. Replacing an existing development
registration remains supported; remove any `PYTHONPATH` entry pointing to the
old build first. If the old build's `python/lib` is the current working directory,
change to another directory before replacing it. A failed hook replacement
preserves the previous registration.
If an obsolete legacy helper cannot be removed after metadata registration,
installation succeeds with a warning; remove that helper manually.

Use `install <module> --dev --uninstall` in the same environment to remove its
registration without deleting build output. Start a new Python process to
verify removal. Omitting the module can affect multiple registrations.

`package <module> --pkg-generator DEB,WHEEL` builds distribution artifacts.
Inspect their metadata and payload, then test installation in a clean consumer.
A DEB needs its declared SDK dependency in the package database; a Python import
or unpacked archive does not prove that dependency is satisfied.

Every package generator gets the same extra CMake options: `CMAKE_ARGS` first,
then each `--configure-args`, after the CLI's own options, so the last value
wins. For example, `--configure-args=-DCMAKE_CUDA_ARCHITECTURES=80` applies to
DEB, TGZ, and wheel builds. Container packaging forwards `--configure-args`;
add `--forward-env CMAKE_ARGS` to use the host variable there.

## Diagnostics and cleanup

Command errors are written to stderr as concise `Error: ...` messages without a
Python traceback; for errors raised during command execution (after top-level
argument dispatch and project discovery), pass `--log-level DEBUG` before the
subcommand to include a short backtrace when diagnosing CLI issues.

`version`, `list`, `modes`, `env-info`, `env-check`, `status`, `test`, and
`build-container --dryrun` accept `--json`.
Parse stdout separately from stderr, tolerate additive JSON fields, and retain
`env-check` output even when it exits nonzero. Check whether the failed
capability is required for the intended operation.

Every JSON payload starts with a `schema_version` field, currently `1`. Within a
version the payloads change additively: new keys may appear, existing keys are
not removed or renamed. Consumers should ignore keys they do not recognize; a
removal or rename bumps `schema_version`. `env-info --json` reports host state,
so the values vary by machine; the `docker`, `cuda_gpu`, and `git` sections are
`null` when unavailable.

`status`, `env-info`, and default image tags use the Git checkout at the
selected project root. A project copy without its own `.git` entry reports
no Git state even inside another repository.

`clear-cache` without a scope selects all supported caches. Preview a narrow
scope, such as `clear-cache --build --dryrun`, and inspect the resolved paths
before deleting data. Lint hooks can also modify source files; review their
changes before committing.

## Metadata discovery declarations

Project discovery recognizes `metadata.json` entries by `$schema` when present.
A bundled project schema ID, such as `urn:holoscan:application:v1`, or its
legacy `urn:holohub:` alias selects the project type and must match a single
project object. Entries without `$schema` are recognized by a single project
object such as `application` or `module`. Entries that declare a foreign
schema, and undeclared entries without a project object, are skipped silently.
Entries with an unsupported Holoscan `$schema`, or a supported `$schema`
without its matching project object, are skipped with a diagnostic when
discovery reads them. Discovery does not replace explicit schema validation.
