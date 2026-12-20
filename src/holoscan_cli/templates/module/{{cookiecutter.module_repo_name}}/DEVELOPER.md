{% if cookiecutter.__pure_python == 'yes' -%}
# Developer Guide — {{ cookiecutter.project_name }}

{%- set op_class = cookiecutter.operator_slug.split('_')|map('capitalize')|join('') %}

This guide covers the layout, build system, and day-to-day workflow for developing and
distributing this Holoscan Module.

---

## Module layout

```text
{{ cookiecutter.module_repo_name }}/
├── requirements-cli.txt            # Tested holoscan-cli development version
├── Dockerfile                      # Development container image
├── CMakeLists.txt                  # Root CMake — stages the package and runs the tests (no compiler)
├── pyproject.toml                  # Wheel build (scikit-build-core), CLI pin, ruff
├── metadata.json                   # Module-level metadata (schema: urn:holoscan:module:v2)
├── AGENTS.md                       # Guidance for AI coding agents
├── CONTRIBUTING.md                 # Commit sign-off, messages, and deprecation policy
├── cmake/                          # CMake helpers copied from the CLI at create time
├── python/
│   ├── CMakeLists.txt              # Stages holoscan_{{ cookiecutter.module_slug }} in the build tree
│   └── holoscan_{{ cookiecutter.module_slug }}/        # Package root (__init__.py, py.typed)
├── operators/                      # holoscan_{{ cookiecutter.module_slug }}.operators
│   ├── CMakeLists.txt              # add_holohub_operator() per operator (OP_<name>)
│   ├── __init__.py                 # Exports every enabled operator
│   └── {{ cookiecutter.operator_slug }}/
│       ├── CMakeLists.txt          # Stages the operator's Python sources
│       ├── __init__.py
│       ├── {{ cookiecutter.operator_slug }}.py      # Operator implementation (typed ports)
│       └── metadata.json           # Operator-level metadata (not packaged)
├── applications/
│   └── {{ cookiecutter.module_slug }}_pipeline/
│       └── python/                 # Python pipeline (compose → compile → run) + metadata.json
└── tests/
    └── python/                     # pytest suite: OperatorTestHarness + pipeline run
```

The operators are Python classes in the `holoscan_{{ cookiecutter.module_slug }}` package. Import them as
`holoscan.{{ cookiecutter.module_slug }}`:

```python
import holoscan as hs
from holoscan.{{ cookiecutter.module_slug }}.operators import {{ op_class }}
```

- Add each new operator in its own `operators/<name>/` directory with an `__init__.py` that exports
  it, the implementation, a `metadata.json`, and a `CMakeLists.txt` calling
  `holoscan_{{ cookiecutter.module_slug }}_add_python_operator()`. Then add `add_holohub_operator(<name>)` to
  `operators/CMakeLists.txt` and `cmake.define.OP_<name> = "ON"` to `pyproject.toml`.
- Only operators whose `OP_<name>` option is ON (default `${BUILD_ALL}`) are staged in the build tree
  and installed into the wheel as `holoscan_{{ cookiecutter.module_slug }}.operators.<name>`;
  `operators/__init__.py` exports whichever are present at runtime. Also add the operator to its
  `if TYPE_CHECKING:` imports so type checkers and IDEs resolve it.
- The package's `holoscan.modules` entry point makes `import holoscan.{{ cookiecutter.module_slug }}` (the
  `module.namespace.python` value in `metadata.json`) load `holoscan_{{ cookiecutter.module_slug }}`.
  `pyproject.toml` declares it for the wheel, and `python/CMakeLists.txt` writes
  the same `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}` metadata into the build tree's `python/lib`.
- `holoscan build` stages the package in `build/<project>/python/lib`; nothing is compiled.
  `holoscan run` adds that directory to `PYTHONPATH`. To run the example from a CMake build tree,
  use `PYTHONPATH=build/python/lib:$PYTHONPATH python3
  applications/{{ cookiecutter.module_slug }}_pipeline/python/{{ cookiecutter.module_slug }}_pipeline.py`.
- `tests/python` runs through CTest (label `python`), or directly with pytest after
  an editable install (see [Working without the Holoscan CLI](#working-without-the-holoscan-cli)).
- `holoscan package {{ cookiecutter.module_repo_name }} --pkg-generator WHEEL` builds a `py3-none-any`
  `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}` wheel that depends on `holoscan-core-cu13`. There is no Debian package.

---

## Holoscan SDK 5 Python API cheat sheet

| 4.x | 5 |
| --- | --- |
| `class Op(holoscan.core.Operator)` | `class Op(holoscan.Operator)` |
| `spec.input("in")` in `setup()` | `inp = holoscan.Input("in", holoscan.payload.uint32)` class attribute |
| `spec.param("factor", 2)` | `factor = holoscan.Param(2)` class attribute |
| `compute(self, op_input, op_output, context)` | `compute(self, context)` |
| `op_input.receive("in")` | `self.inp.receive_data()` |
| `op_output.emit(v, "out")` | `self.out.emit(v)` |
| `Application.compose()` + `self.add_flow(a, b, {("out", "in")})` | `holoscan.Graph` + `graph.op(Op, "name")` + `graph.add_flow(a["out"], b["in"])` |
| `app.run()` | `holoscan.compile(graph)` → `plan.require_no_errors()` → `holoscan.run(plan)` / `holoscan.run_async(plan)` |
| Conditions (`PeriodicCondition`, ...) | `contract()` returning a `holoscan.Contract` (`OnClock`, `OnEach`, ...) |

Sources must opt into time: give the graph a default clock (`holoscan.Graph(...,
default_clock=holoscan.RealtimeClock)`) before compiling a graph that uses `OnClock`.

---

## Holoscan CLI environment and commands

Create the development environment with the exact CLI version committed by this Module:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install \
  --extra-index-url https://pypi.nvidia.com \
  -r requirements-cli.txt
```

The exact pin makes fresh host environments and development images reproducible. The global
`holoscan` command discovers this Module from its metadata. Target architecture and CUDA default
to host detection, and lifecycle commands use containers unless you pass `--local`. Run a
lifecycle command with `--verbose` to see what was selected.

| Command | What it does |
| --- | --- |
| `holoscan run-container` | Build and start the development container |
| `holoscan build {{ cookiecutter.module_slug }}_pipeline` | Stage the package inside the container |
| `holoscan run {{ cookiecutter.module_slug }}_pipeline` | Run the example pipeline |
| `holoscan test` | Run CTest (the `tests/python` pytest suite) |
| `holoscan package {{ cookiecutter.module_repo_name }} --pkg-generator WHEEL` | Build the wheel |

If you use [uv](https://docs.astral.sh/uv/), the project config selects NVIDIA's package index for
`holoscan-cli` while leaving other dependencies on PyPI. Pass `--only-group dev` so UV installs
only the development tools, not this Module or its `holoscan-core-cu13` dependency:

```bash
uv run --only-group dev holoscan test
```

To upgrade the tested development environment, update the CLI pin in
`requirements-cli.txt`, `pyproject.toml`, and `.pre-commit-config.yaml`, reinstall the
requirements (or rerun `uv sync --only-group dev`), and rebuild the image. Upgrading the CLI does
not update the helpers in `cmake/`; they belong to this Module, so update them by hand if needed.

---

## Working without the Holoscan CLI

With Python 3.12+ and glibc 2.39 or newer (for example Ubuntu 24.04), pip installs the Module and
the Holoscan SDK wheels it depends on:

```bash
python -m pip install "scikit-build-core~=1.0.3" cmake ninja pytest
python -m pip install --no-build-isolation -Ceditable.rebuild=true -e .
python -m pytest tests/python
python -m pip wheel --no-deps -w dist .
```

The editable install keeps its CMake build in `build/editable` and re-stages the enabled operators
when the package is imported, so source edits take effect without reinstalling.
`--no-build-isolation` lets that rebuild find CMake and Ninja. A plain `pip install -e .` also
works, but it copies the operators, so rerun it after editing them.

The CMake project needs only CMake 3.24 or newer and Python; it enables no compiled languages:

```bash
cmake -S . -B build -D{{ cookiecutter.module_slug | upper }}_BUILD_TESTING=ON
cmake --build build
ctest --test-dir build --output-on-failure -L unit
```

`{{ cookiecutter.module_slug | upper }}_BUILD_TESTING` defaults to `ON` for a standalone build
and `OFF` when this module is included by a parent project. The standard
`-DBUILD_TESTING=OFF` does not control this module's tests.

---

## `pyproject.toml`

| Field | Purpose |
| --- | --- |
| `[build-system]` | scikit-build-core builds the wheel; CMake stages the package and compiles nothing |
| `[project].version` | Sync with `metadata.json:module.version` |
| `[project].dependencies` | Runtime dependencies; `holoscan-core-cu13` installs the Holoscan SDK core; add `holoscan-vision-cu13`, `holoscan-visualization-cu13` or `holoscan-inference-cu13` if the Module imports them |
| `[project.entry-points."holoscan.modules"]` | Exposes `holoscan_{{ cookiecutter.module_slug }}` as `holoscan.{{ cookiecutter.module_slug }}` |
| `[tool.scikit-build]` | Installs the `holoscan-{{ cookiecutter.module_slug }}-python_libs` component, with the operators enabled by `cmake.define.OP_<name>`, into a pure-Python wheel |
| `[dependency-groups].dev` | Exact CLI convenience pin, ruff, and pytest; keep the CLI pin synchronized with `requirements-cli.txt` |
| `[tool.uv]` | NVIDIA index selection for the pinned `holoscan-cli` development dependency |
| `[tool.holoscan]` | Optional Module-wide CUDA, CTest, Docker, environment, and base-image defaults consumed by the CLI |
| `[tool.ruff]` | Lint configuration used by `.pre-commit-config.yaml` and CI |

The supported `[tool.holoscan]` keys are `cuda`, `ctest-script`, `docker-build-args`,
`docker-run-args`, `forward-env`, `search-paths`, and `base-images.{x86_64,aarch64}`.
Docker argument arrays contain one command token per element. Do not store credentials or
machine paths here.

---

## Module identity and support level

`metadata.json:module` records the Module's public identity:

| Field | Purpose |
| --- | --- |
| `name` | Repository name: `holoscan-` followed by the lowercase, hyphen-separated Module slug (`holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}`) |
| `support_level` | Self-declared support level shown on the HoloHub ecosystem page: `community`, `supported_external`, or `supported_core` |
| `binary_packages.wheel` | Normalized Python wheel distribution name that installs the Module |
| `binary_packages.install_commands` | Recommended shell commands to install the binary packages |

Declare Python dependencies, including other Modules' wheels, in `[project].dependencies`.

---

## Naming conventions

| Context | Convention | Example |
| --- | --- | --- |
| Python import (`namespace.python`) | `holoscan.<slug>` | `holoscan.{{ cookiecutter.module_slug }}` |
| Python package (implementation) | `holoscan_<slug>` | `holoscan_{{ cookiecutter.module_slug }}` |
| Repository folder | `holoscan-<slug>` (kebab) | `{{ cookiecutter.module_repo_name }}` |
| Wheel distribution | `holoscan-<slug>` (kebab) | `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}` |
| CMake option prefix | `UPPER_SNAKE` | `{{ cookiecutter.module_slug | upper }}_BUILD_TESTING` |

---

## Bumping versions

Change these together, then run `holoscan lint`. Its metadata hook fails when
`metadata.json:module.version` differs from `project(VERSION)` in `CMakeLists.txt` or
`[project].version` in `pyproject.toml`.

| Bump | Files |
| --- | --- |
| Module version | `project(VERSION)` in `CMakeLists.txt`, `[project].version` in `pyproject.toml`, `module.version` and the wheel name in `binary_packages.install_commands` in `metadata.json`, and `version` and `changelog` in operator and application `metadata.json` files that follow the Module version |
| SDK version | `BASE_IMAGE` in `Dockerfile`; `[project].dependencies` and `[tool.holoscan.base-images]` in `pyproject.toml`; the container images in `.github/workflows/ci.yml`; `holoscan_sdk` in the Module, operator, and application `metadata.json` files; and the SDK requirement in `README.md` and `AGENTS.md` |

---

## Further reading

- [HoloHub documentation](https://github.com/nvidia-holoscan/holohub)
- [Holoscan SDK documentation](https://docs.nvidia.com/holoscan/sdk-user-guide/introduction/getting-started)
- [Holoscan Module ecosystem](https://nvidia-holoscan.github.io/)
{%- else -%}
# Developer Guide — {{ cookiecutter.project_name }}

{%- set op_class = cookiecutter.operator_slug.split('_')|map('capitalize')|join('') %}

This guide covers the layout, build system, and day-to-day workflow for developing and
distributing this Holoscan Module.

---

## Module layout

```text
{{ cookiecutter.module_repo_name }}/
├── requirements-cli.txt            # Tested holoscan-cli development version
├── Dockerfile                      # Development container image
├── CMakeLists.txt                  # Root CMake — orchestrates operators/applications/tests
{%- if cookiecutter.__python_bindings == 'yes' %}
├── pyproject.toml                  # Development tooling (CLI pin, ruff) and the wheel build
{%- else %}
├── pyproject.toml                  # Development tooling (CLI pin, ruff); no wheel build
{%- endif %}
├── metadata.json                   # Module-level metadata (schema: urn:holoscan:module:v2)
├── AGENTS.md                       # Guidance for AI coding agents
├── CONTRIBUTING.md                 # Commit sign-off, messages, and deprecation policy
├── cmake/                          # CMake helpers copied from the CLI at create time
├── operators/
│   └── {{ cookiecutter.operator_slug }}/
│       ├── {{ cookiecutter.operator_slug }}.cpp / .hpp  # Operator implementation (typed ports)
│       └── metadata.json           # Operator-level metadata
├── applications/
│   └── {{ cookiecutter.module_slug }}_pipeline/
│       {% if cookiecutter.__python_bindings == 'yes' %}├{% else %}└{% endif %}── cpp/                    # C++ pipeline (compose → compile → run) + metadata.json
{%- if cookiecutter.__python_bindings == 'yes' %}
│       └── python/                 # Python pipeline using the C++ operator + metadata.json
{%- endif %}
├── pkg/{{ cookiecutter.module_repo_name }}/  # Debian package (CPack) configuration
{%- if cookiecutter.__python_bindings == 'yes' %}
├── python/                         # nanobind extension + holoscan_{{ cookiecutter.module_slug }} package
{%- endif %}
└── tests/
    {% if cookiecutter.__python_bindings == 'yes' %}├{% else %}└{% endif %}── cpp/                        # GTest suite: compile-plan + SyntheticClock graph tests
{%- if cookiecutter.__python_bindings == 'yes' %}
    └── python/                     # pytest suite: registry, proxy ports, Python pipeline
{%- endif %}
```

{% if cookiecutter.__python_bindings == 'yes' -%}
Holoscan SDK 5.0 is C++-first. The C++ operators are the implementation; `python/` adds a
nanobind extension that registers them with the SDK operator registry when
`holoscan.{{ cookiecutter.module_slug }}` is imported. Python code then uses the typed registry proxies:

```python
import holoscan as hs
from holoscan.{{ cookiecutter.module_slug }}.operators import {{ cookiecutter.operator_slug.split('_')|map('capitalize')|join('') }}
```

- Register each new operator with `HOLOSCAN_REGISTER_OPERATOR` in
  `python/_{{ cookiecutter.module_slug }}.cpp` under a `holoscan.{{ cookiecutter.module_slug }}.` name, and link the operator's target to
  the extension in `python/CMakeLists.txt`.
- `HOLOSCAN_{{ cookiecutter.module_slug | upper }}_BUILD_PYTHON` (default `ON` when this is the top-level project and `PKG_{{ cookiecutter.module_repo_name.replace('-', '_') }}` is off) builds the extension. It needs Python 3.12+, the SDK's
  Python package on `PYTHONPATH`, and nanobind 3.0.1, which CMake fetches when it is not
  installed.
- `tests/python` runs through CTest (label `python`).
- The example has a `metadata.json` in both `cpp/` and `python/`, so `holoscan run
  {{ cookiecutter.module_slug }}_pipeline` takes `--language cpp` or `--language python`. Without `--language`, the CLI picks
  Python. From a CMake build tree, run `PYTHONPATH=build/python/lib:$PYTHONPATH python3
  applications/{{ cookiecutter.module_slug }}_pipeline/python/{{ cookiecutter.module_slug }}_pipeline.py`.
- The Debian package retains libraries and C++ development files only, while Python support can be packaged and shared as a standalone wheel.
  `holoscan package {{ cookiecutter.module_repo_name }} --pkg-generator WHEEL` builds the Python library into a
  `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}` wheel in `build/dist/` with scikit-build-core, configured in `pyproject.toml`. The wheel
  declares its own `holoscan.modules` entry point, so wheel builds skip `holoscan_install_python_module_metadata()`.
- Install the wheel with `python -m pip install build/dist/holoscan_{{ cookiecutter.module_slug }}-*.whl`. The development
  container already has the SDK but not the `holoscan-core-cu13` distribution, so add `--user --no-deps` there
  to keep pip from installing a second copy of the SDK.
- As an alternative to wheel packaging, you may install the Python module directly to a writable prefix, then
  put that prefix's `site-packages` in front of `PYTHONPATH`:
  `cmake --install build --component holoscan-{{ cookiecutter.module_slug }}-python_libs --prefix "$PWD/build/install"`,
  then `export PYTHONPATH="$PWD/build/install/lib/python3.12/site-packages${PYTHONPATH:+:$PYTHONPATH}"`
  (use your Python version). The default `/usr/local` prefix isn't writable in the development container.
- The build tree and native installs carry the `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}-cu13` metadata written by
  the SDK's `holoscan_install_python_module_metadata()`, so `import holoscan.{{ cookiecutter.module_slug }}` loads the
  `holoscan_{{ cookiecutter.module_slug }}` package there too.
{%- else -%}
Holoscan SDK 5.0 is C++-first, so this scaffold contains no Python operator, pipeline, or
binding layer. Python support returns in a later release; until then the `pyproject.toml` only
provisions development tooling.
{%- endif %}

---

## Holoscan SDK 5.0 API cheat sheet

| 4.x | 5.0 |
| --- | --- |
| `class Op : public holoscan::Operator` | `class Op final : public holoscan::Operator<>` (or `Operator<ParamsStruct>`) |
| `spec.input<T>("in")` in `setup()` | `holoscan::Input<T> in;` member + `spec.input(in, "in")` |
| `compute(InputContext&, OutputContext&, ExecutionContext&)` | `expected<void, Error> compute(ExecutionContext&)` |
| `op_input.receive<T>("in").value()` | `HOLOSCAN_TRY(auto v, in.receive_data());` |
| `op_output.emit(v, "out")` | `return out.emit(v);` |
| `Application::compose()` + `make_operator` | `holoscan::Graph` + `graph.op<Op>("name")` |
| `add_flow(a, b, {{ '{{' }}"out", "in"{{ '}}' }})` | `graph.add_flow(a->out, b->in)` (typed) |
| `app->run()` | `compile(graph)` → check `plan.ok()` → `run(plan)` / `run_async(plan)` |
| Conditions (`PeriodicCondition`, ...) | `contract()` returning a `holoscan::Contract` (`OnClock`, `OnEach`, ...) |

Sources must opt into time: add a clock (`graph.add_clock<RealtimeClock>`) and make it the default
(`graph.set_default_clock`) before compiling a graph that uses `OnClock`.

---

## Holoscan CLI environment and commands

Create the development environment with the exact CLI version committed by this Module:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install \
  --extra-index-url https://pypi.nvidia.com \
  -r requirements-cli.txt
```

The exact pin makes fresh host environments and development images reproducible. Lifecycle
commands remain usable with another installed CLI version when its behavior is compatible.
The global `holoscan` command discovers this Module from its metadata. Target architecture and
CUDA default to host detection, and lifecycle commands use containers unless you pass `--local`.
Run a lifecycle command with `--verbose` to see what was selected.

| Command | What it does |
| --- | --- |
| `holoscan run-container` | Build and start the development container |
| `holoscan build {{ cookiecutter.module_slug }}_pipeline{% if cookiecutter.__python_bindings == 'yes' %} --language cpp{% endif %}` | CMake configure + build inside the container |
| `holoscan run {{ cookiecutter.module_slug }}_pipeline{% if cookiecutter.__python_bindings == 'yes' %} --language cpp{% endif %}` | Run the example pipeline |
{%- if cookiecutter.__python_bindings == 'yes' %}
| `holoscan run {{ cookiecutter.module_slug }}_pipeline --language python` | Run the Python example pipeline |
{%- endif %}
| `holoscan test` | Run CTest (C++ unit tests{% if cookiecutter.__python_bindings == 'yes' %} and the `tests/python` pytest suite{% endif %}) |
| `holoscan package {{ cookiecutter.module_repo_name }} --pkg-generator DEB` | Build the Debian package |

The scaffold intentionally ships no launcher wrapper. Projects that need custom environment or
bootstrap policy can add a thin wrapper as an advanced customization, keep it outside the Module's
build and package contract, and delegate to the installed `holoscan` command. HoloHub's
[`holohub` wrapper](https://github.com/nvidia-holoscan/holohub/blob/main/holohub) is one reference.

If you use [uv](https://docs.astral.sh/uv/), the project config selects NVIDIA's package index for
`holoscan-cli` while leaving other dependencies on PyPI. It also avoids installing the Module
during normal UV commands, so no separate setup or activation is needed{% if cookiecutter.__python_bindings == 'yes' %}. Pass
`--only-group dev` so UV installs only the development tools, not the wheel's
`holoscan-core-cu13` runtime dependency{% endif %}:

```bash
uv run{% if cookiecutter.__python_bindings == 'yes' %} --only-group dev{% endif %} holoscan test
```

To upgrade the tested development environment, update the CLI pin in
`requirements-cli.txt`, `pyproject.toml`, and `.pre-commit-config.yaml`, reinstall the
requirements (or rerun `uv sync{% if cookiecutter.__python_bindings == 'yes' %} --only-group dev{% endif %}`), and rebuild the image. Upgrading the CLI does not update
the helpers in `cmake/`; they belong to this Module, so update them by hand if needed.

---

## Building without the Holoscan CLI

```bash
cmake -S . -B build -DBUILD_ALL=ON -D{{ cookiecutter.module_slug | upper }}_BUILD_TESTING=ON
cmake --build build -j"$(nproc)"
```

Requirements on the host: Holoscan SDK ≥ {{ cookiecutter.holoscan_version }} (`apt install holoscan`,
the `holoscan-cuda-13` alias), CMake ≥ 4.0, a C++20 compiler and GoogleTest. The development
container (`Dockerfile`) provides all of these.

`{{ cookiecutter.module_slug | upper }}_BUILD_TESTING` defaults to `ON` for a standalone build
and `OFF` when this module is included by a parent project. To build without
tests, configure with `-D{{ cookiecutter.module_slug | upper }}_BUILD_TESTING:BOOL=OFF`.
The standard `-DBUILD_TESTING=OFF` does not control this module's tests.
Operators build as shared libraries by default; configure with `-DBUILD_SHARED_LIBS=OFF` for
static archives. Each library is named `libholoscan_{{ cookiecutter.module_slug }}_<operator_slug>` and takes its `VERSION`
from the `project()` version in `CMakeLists.txt`, with the major version as its `SOVERSION`.
The C++ tests use an installed GoogleTest CMake package (1.14 or newer) when CMake
finds one; otherwise CMake downloads GoogleTest while configuring, which needs network access.

Run C++ tests:

```bash
ctest --test-dir build --output-on-failure -L unit
```

---

## `pyproject.toml`

`pyproject.toml` records a PEP 735 development dependency group and the ruff configuration for the
repository's helper scripts.{% if cookiecutter.__python_bindings == 'yes' %} It also configures the scikit-build-core wheel build; UV never
installs the Module itself (`[tool.uv].package = false`).{% else %} It does not build a Python package (`[tool.uv].package = false`).{% endif %}

| Field | Purpose |
| --- | --- |
| `[project].version` | Sync with `metadata.json:module.version` |
| `[dependency-groups].dev` | Exact CLI convenience pin; keep synchronized with `requirements-cli.txt` |
| `[tool.uv]` | NVIDIA index selection for the pinned `holoscan-cli` development dependency |
| `[tool.holoscan]` | Optional Module-wide CUDA, CTest, Docker, environment, and base-image defaults consumed by the CLI |
| `[tool.ruff]` | Lint configuration used by `.pre-commit-config.yaml` and CI |

The supported `[tool.holoscan]` keys are `cuda`, `ctest-script`, `docker-build-args`,
`docker-run-args`, `forward-env`, `search-paths`, and `base-images.{x86_64,aarch64}`.
Docker argument arrays contain one command token per element. `search-paths` lists the folders
searched for projects, replacing the defaults (`applications`, `operators`, `pkg`, and other
conventional folders); for example, `search-paths = ["operators", "examples"]`.
Do not store credentials or machine paths here; use `HOLOSCAN_SDK_ROOT` or `--local-sdk-root`
for a machine-specific SDK.

---

## Module identity and support level

`metadata.json:module` records the Module's public identity:

| Field | Purpose |
| --- | --- |
| `name` | Repository name: `holoscan-` followed by the lowercase, hyphen-separated Module slug (`holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}`) |
| `support_level` | Self-declared support level shown on the HoloHub ecosystem page: `community`, `supported_external`, or `supported_core` |
| `binary_packages.debian` | Debian package name that installs the Module |
| `binary_packages.wheel` | Normalized Python wheel distribution name, once the Module publishes a wheel |
| `binary_packages.install_commands` | Recommended shell commands to install the binary packages |

`binary_packages.pypi` is a deprecated alias for `binary_packages.wheel`: validation warns when it
is present and fails when it disagrees with `wheel`.

---

## Depending on operators from other Modules

`metadata.json:module.dependencies` declares other Holoscan Modules whose operators this Module
uses. Its `source` block is consumed by `holoscan build`, which emits a `FetchContent_Declare`
for each dependency and lets the consuming project's root `CMakeLists.txt` call
`FetchContent_MakeAvailable` only when one of the advertised operators is enabled. Example — an
imaginary `holoscan-example-utils` Module that supplies a `FrameCounterOp`:

```json
"dependencies": [
  {
    "name": "holoscan-example-utils",
    "version": "1.2.0",
    "source": {
      "git_url": "https://github.com/example/holoscan-example-utils.git",
      "ref": "0123456789abcdef0123456789abcdef01234567"
    },
    "provides_operators": ["FrameCounterOp"]
  }
]
```

| Field | Purpose |
| --- | --- |
| `name` | Module name as declared in the dependency's `metadata.json:module.name` |
| `source.git_url` / `source.ref` | Where to fetch the Module; `ref` must be an immutable full 40-character commit SHA (tags and branches are not accepted) |
| `provides_operators` | Operators the dependency supplies; the Module is fetched only when one of them is being built |

Then link the dependency's operator target (Modules alias each operator as
`holoscan::<operator_slug>`) from the consuming operator or application, e.g.
`target_link_libraries({{ cookiecutter.operator_slug }} PUBLIC holoscan::frame_counter)`.
While iterating on both Modules locally, set `HOLOSCAN_CLI_LOCAL_HOLOSCAN_EXAMPLE_UTILS=/path/to/checkout`
to use a working tree instead of fetching `source`. Binary, Python and system dependencies are not
declared here — install them from the `Dockerfile` or the Debian package's `DEPENDS` list.

---

## Naming conventions

| Context | Convention | Example |
| --- | --- | --- |
| C++ namespace | `snake_case` | `holoscan::{{ cookiecutter.module_slug }}` |
| Repository folder | `holoscan-<slug>` (kebab) | `{{ cookiecutter.module_repo_name }}` |
| Debian package | `holoscan-<slug>` (kebab) | `holoscan-{{ cookiecutter.module_slug.replace('_', '-') }}` |
| CMake option prefix | `UPPER_SNAKE` | `{{ cookiecutter.module_slug | upper }}_BUILD_TESTING` |
| CMake module target | `holoscan::<slug>` | `holoscan::{{ cookiecutter.module_slug }}` |
| CMake operator target | `holoscan::<operator_slug>` | `holoscan::{{ cookiecutter.operator_slug }}` |
| Operator library file | `libholoscan_<slug>_<operator_slug>` | `libholoscan_{{ cookiecutter.module_slug }}_{{ cookiecutter.operator_slug }}.so` |

## Installed CMake package

Link the module aggregate to use all enabled operators:

```cmake
find_package({{ cookiecutter.module_repo_name }} CONFIG REQUIRED)
target_link_libraries(my_pipeline PRIVATE holoscan::{{ cookiecutter.module_slug }})
```

The individual `holoscan::{{ cookiecutter.operator_slug }}` target remains available.
When adding an operator, install it in `holoscan_{{ cookiecutter.module_slug }}_targets`
and register it with the aggregate inside its gated operator directory:

```cmake
target_link_libraries(holoscan_{{ cookiecutter.module_slug }} INTERFACE holoscan::my_new_op)
```

---

## Bumping versions

Change these together, then run `holoscan lint`. Its metadata hook fails when
`metadata.json:module.version` differs from `project(VERSION)` in `CMakeLists.txt` or
`[project].version` in `pyproject.toml`.

| Bump | Files |
| --- | --- |
| Module version | `project(VERSION)` in `CMakeLists.txt`, which also versions the Debian package; `[project].version` in `pyproject.toml`; `module.version` and the package names in `binary_packages.install_commands` in `metadata.json`; and `version` and `changelog` in operator and application `metadata.json` files that follow the Module version |
| SDK version | `find_package(holoscan ...)` in `CMakeLists.txt`; `BASE_IMAGE` in `Dockerfile`; `[tool.holoscan.base-images]`{% if cookiecutter.__python_bindings == 'yes' %} and `[project].dependencies`{% endif %} in `pyproject.toml`; the container images in `.github/workflows/ci.yml`; `holoscan_sdk` in the Module, operator, and application `metadata.json` files; `DEPENDS` in `pkg/{{ cookiecutter.module_repo_name }}/CMakeLists.txt`;{% if cookiecutter.__python_bindings == 'yes' %} `REQUIRES` in `python/CMakeLists.txt`;{% endif %} and the SDK requirement in `README.md`, `DEVELOPER.md`, `AGENTS.md`, and `pkg/{{ cookiecutter.module_repo_name }}/README.md` |

---

## Further reading

- [HoloHub documentation](https://github.com/nvidia-holoscan/holohub)
- [Holoscan SDK documentation](https://docs.nvidia.com/holoscan/sdk-user-guide/introduction/getting-started)
- [Holoscan Module ecosystem](https://nvidia-holoscan.github.io/)
{%- endif %}
