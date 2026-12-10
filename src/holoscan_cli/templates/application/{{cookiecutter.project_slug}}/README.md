{%- set slug = cookiecutter.project_slug -%}
{%- set both = ',' in cookiecutter.language -%}
{%- if both -%}
{%- set source = '' -%}
{%- elif cookiecutter.language == 'python' -%}
{%- set source = 'python/' ~ slug ~ '.py' -%}
{%- else -%}
{%- set source = 'cpp/main.cpp' -%}
{%- endif -%}
# {{ cookiecutter.project_name }}

{{ cookiecutter.description }}

The application's graph emits a finite sequence of integers, doubles each value,
and verifies every result at the sink before printing a final verdict.
{%- if both %} The C++
implementation in `cpp/main.cpp` and the Python one in `python/{{ slug }}.py` build
the same graph. Replace their operators with your pipeline and keep a finite
mode that checks its own result.
{%- else %} Replace
the operators in `{{ source }}` with your pipeline and keep a finite mode that
checks its own result.
{%- endif %}

## Requirements

- Linux on x86_64 or aarch64 with an NVIDIA GPU and a compatible driver.
{%- if both %}
- Holoscan SDK {{ cookiecutter.holoscan_version }} or later, with its Python package for the Python
  implementation.
- CMake 4.0 or later and a C++20 compiler for C++, and Python 3.12 or later for
  Python.
{%- elif cookiecutter.language == 'python' %}
- Holoscan SDK {{ cookiecutter.holoscan_version }} or later with its Python package.
- Python 3.12 or later and CMake 3.24 or later.
{%- else %}
- Holoscan SDK {{ cookiecutter.holoscan_version }} or later (C++).
- CMake 4.0 or later and a C++20 compiler.
{%- endif %}
- The Holoscan CLI (`holoscan`).

Add your application's hardware, dependencies, and data preparation here, and
link the license terms of any separately downloaded models or datasets.

## Build and run

The CLI finds the project from the current directory. Run the commands below
from the project that contains this application, or from this directory when
the application is a project of its own.

### In a container

The CLI builds and runs in a container by default. It builds the image from
this application's `Dockerfile` if it has one, and otherwise from the project's,
such as the `Dockerfile` that a Module or a repository of applications provides
at its root. Select the Holoscan SDK image, unless the project already
configures one:

```bash
export HOLOSCAN_CLI_BASE_IMAGE=nvcr.io/nvidia/clara-holoscan/holoscan:v{{ cookiecutter.holoscan_version }}-cuda13
{%- if both %}
holoscan run {{ slug }} --language cpp
holoscan run {{ slug }} ci --language python
{%- else %}
holoscan run {{ slug }}
holoscan run {{ slug }} ci
{%- endif %}
```
{%- if both %}

The C++ and Python implementations run the same graph, and each has its own
`metadata.json` in `cpp/` or `python/`. `--language` selects one; without it,
the CLI runs the Python implementation and says so.
{%- endif %}

Add `--dryrun --verbose` to preview the image and the build and run commands.
An application that is a project of its own has no `Dockerfile`; build and run
it [on the host](#on-the-host).

### On the host

Install the [requirements](#requirements) on the host and add `--local`:

```bash
holoscan run {{ slug }} --local{{ ' --language cpp' if both else '' }}
```

The CLI finds an SDK installed under `/usr`, such as the Debian packages, by
default. For an SDK installed elsewhere or a source build, set
`HOLOSCAN_SDK_ROOT=/path/to/holoscan/install`.

### Modes and options

| Mode | Behavior |
| --- | --- |
| `default` | Processes 100 messages and verifies every result. |
| `ci` | Processes 10 messages without external data, a display, or devices. |

Each run prints `expected`, `received`, `mismatches`, and a `verdict`, and exits
nonzero on failure. `--run-args` appends options to the mode's command, for
example `--run-args='--period-ms 5'`; `--run-args='--help'` lists them all.

## Tests

`holoscan test` takes no mode. In a container, with the SDK image selected:

```bash
{%- if both %}
holoscan test {{ slug }} --language cpp --no-xvfb
holoscan test {{ slug }} --language python --no-xvfb
{%- else %}
holoscan test {{ slug }} --no-xvfb
{%- endif %}
```

For host tests, add `--local`.

{% if both -%}
`tests/CMakeLists.txt` registers tests that run each implementation, so they
need the SDK.
{%- else -%}
`tests/CMakeLists.txt` registers tests that run the application, so they need
the SDK.
{%- endif %} Register tests that need no SDK, GPU, or external data in the
top-level `CMakeLists.txt`, outside the language switch, so they also run where
the SDK is not installed.

## Grow the application

Most applications add some of the following:

- **Inputs.** Take data, model, and device paths as options. In
  {{ 'each ' if both else '' }}`metadata.json`, pass `<holohub_data_dir>` in the mode commands and describe
  the data under `requirements`. Keep the `ci` mode free of external data,
  devices, and displays, for example with a synthetic source.
- **GPU data.** Carry frames and other large data as Holoscan tensors, as the
  SDK user guide's "Tensors 101" page describes.
{%- if both %} For CUDA code, add `CUDA` to
  the languages in `cpp/CMakeLists.txt` and link `CUDA::cudart`. In Python,
  operators can receive and emit CuPy arrays.
{%- elif cookiecutter.language == 'python' %} In Python, operators can
  receive and emit CuPy arrays.
{%- else %} For CUDA code, add `CUDA` to
  the languages in `cpp/CMakeLists.txt` and link `CUDA::cudart`.
{%- endif %}
{%- if both %}
- **Operators.** Add the SDK components that the application uses, such as
  `inference` and `visualization`, to `find_package(holoscan ...)` in
  `cpp/CMakeLists.txt`, and link their targets, such as `holoscan::op_inference`
  and `holoscan::visualization::op_holoviz`. In a Module, link the Module's
  operators, such as `holoscan::<operator>`, import them in Python from the
  Module's Python package, and list them after `DEPENDS OPERATORS` where
  `applications/CMakeLists.txt` registers the application.
{%- elif cookiecutter.language == 'python' %}
- **Operators.** In a Module, import the Module's operators from its Python
  package. List the C++ operators among them after `DEPENDS OPERATORS` where
  `applications/CMakeLists.txt` registers the application, so that they are
  built with it.
{%- else %}
- **Operators.** Add the SDK components that the application uses, such as
  `inference` and `visualization`, to `find_package(holoscan ...)` in
  `cpp/CMakeLists.txt`, and link their targets, such as `holoscan::op_inference`
  and `holoscan::visualization::op_holoviz`. In a Module, link the Module's
  operators, such as `holoscan::<operator>`, and list them after
  `DEPENDS OPERATORS` where `applications/CMakeLists.txt` registers the
  application.
{%- endif %}
- **Display.** Add an option to run without a display, and use it in the `ci`
  mode. Connect the display with a drop-oldest queue, so that a slow display
  skips frames instead of ending the run.
- **Configuration.** For more settings than a few options, give operators typed
  parameters and load them from a YAML or JSON file, as the SDK user guide's
  "Configuring applications" page describes.
- **Dependencies.** Add a `Dockerfile` to this folder when the application
  needs packages that the project image lacks. Keep the steps of the project's
  `Dockerfile` that install the Holoscan CLI, which runs inside the container.
- **Tests.** A test that needs a GPU, data, or a display can exit with code 77
  when one is missing. Set the test's `SKIP_RETURN_CODE` property to 77 so that
  CTest reports it as skipped. As operators grow, move them to their own files
  so that tests can use them directly.
- **Latency.** Add `--nsys-profile` to `holoscan run` to record an Nsight
  Systems profile, in which the SDK marks each operator's compute calls and
  messages.
