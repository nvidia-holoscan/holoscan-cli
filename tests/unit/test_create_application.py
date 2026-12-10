# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Coverage for the packaged application template and application registration."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from holoscan_cli.commands import create
from holoscan_cli.utils.holohub import replace_placeholders

# Quotes and backslashes must survive as JSON string values in metadata.json.
DESCRIPTION = r'Detect "in-body" frames in C:\data'
AUTHOR = 'Ada "Q" Lovelace'
AFFILIATION = "Example Organization"

SOURCE_PROJECT_REGISTRATIONS = """\
# SPDX-FileCopyrightText: Copyright (c) 2026 Example Organization.
# SPDX-License-Identifier: Apache-2.0

# Keep applications in alphabetical order.
add_holoscan_application(alpha)
add_holoscan_application(zulu)
"""

MODULE_REGISTRATIONS = """\
# Add one add_holohub_application() call per application; declare operator
# dependencies via DEPENDS OPERATORS so they auto-enable when the app is built.
add_holohub_application(my_sensor_pipeline
    DEPENDS OPERATORS my_sensor_op
)
"""

# A repository of applications that gates each one on APP_<name>.
SOURCE_PROJECT_CMAKE = (
    "cmake_minimum_required(VERSION 3.24)\n"
    "project(applications LANGUAGES NONE)\n"
    "function(add_holoscan_application NAME)\n"
    '  option(APP_${NAME} "Build ${NAME}" OFF)\n'
    "  if(APP_${NAME})\n"
    "    add_subdirectory(${NAME})\n"
    "  endif()\n"
    "endfunction()\n"
    "include(CTest)\n"
    "add_subdirectory(applications)\n"
)

COMMON_FILES = {"CMakeLists.txt", "README.md", "metadata.json", "tests/CMakeLists.txt"}
CPP_FILES = COMMON_FILES | {"cpp/CMakeLists.txt", "cpp/main.cpp"}
PYTHON_FILES = COMMON_FILES | {"python/CMakeLists.txt", "python/my_app.py"}
BOTH_FILES = (CPP_FILES | PYTHON_FILES | {"cpp/metadata.json", "python/metadata.json"}) - {
    "metadata.json"
}


def _args(**overrides) -> argparse.Namespace:
    values = {
        "project": "my_app",
        "template": "application",
        "language": None,
        "dryrun": False,
        "directory": None,
        "context": [
            f"description={DESCRIPTION}",
            f"full_name={AUTHOR}",
            f"affiliation={AFFILIATION}",
        ],
        "interactive": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture(autouse=True)
def installed_version(monkeypatch):
    # Module creation needs an installed CLI version to pin.
    if create.__version__ == create.LOCAL_SOURCE_VERSION:
        monkeypatch.setattr(create, "__version__", "5.1.0a9")


def _create_pure_python_module(root: Path, monkeypatch) -> Path:
    monkeypatch.setattr(create, "_initialize_module_git", lambda _path: False)
    cli = SimpleNamespace(HOLOHUB_ROOT=root, script_name="holoscan")
    create.handle_create(
        cli,
        argparse.Namespace(
            project="My Mod",
            template=None,
            language="python",
            dryrun=False,
            directory=root,
            context=None,
            interactive=False,
        ),
    )
    return root / "holoscan-my-mod"


@pytest.fixture()
def project(tmp_path) -> Path:
    """A repository of applications that registers them in sorted order."""
    root = tmp_path / "project"
    (root / "applications").mkdir(parents=True)
    (root / "applications/CMakeLists.txt").write_text(
        SOURCE_PROJECT_REGISTRATIONS, encoding="utf-8"
    )
    return root


@pytest.fixture()
def cli(project):
    return SimpleNamespace(HOLOHUB_ROOT=project, script_name="holoscan")


def _generated_files(app: Path) -> set[str]:
    return {path.relative_to(app).as_posix() for path in app.rglob("*") if path.is_file()}


def _application_metadata(app: Path) -> dict:
    return json.loads((app / "metadata.json").read_text(encoding="utf-8"))["application"]


def test_dry_run_previews_the_application_and_its_registration(cli, project, capsys):
    create.handle_create(cli, _args(dryrun=True))

    output = capsys.readouterr().out
    assert "Template: packaged application template" in output
    assert f"Directory: {project / 'applications/my_app'}" in output
    assert "    add_holoscan_application(my_app)\n" in output
    assert not (project / "applications/my_app").exists()
    registrations = (project / "applications/CMakeLists.txt").read_text(encoding="utf-8")
    assert registrations == SOURCE_PROJECT_REGISTRATIONS


def test_dry_run_previews_the_registration_of_the_generated_name(cli, project, capsys):
    create.handle_create(
        cli, _args(dryrun=True, context=[*_args().context, "project_slug=other_app"])
    )

    output = capsys.readouterr().out
    assert f"Directory: {project / 'applications/other_app'}" in output
    assert "    add_holoscan_application(other_app)\n" in output


@pytest.mark.parametrize("directory", [None, "."])
def test_current_applications_folder_is_registered(project, monkeypatch, capsys, directory):
    # Without application metadata yet, the CLI does not detect the project, so
    # the current directory is the applications/ folder itself.
    monkeypatch.chdir(project / "applications")
    cli = SimpleNamespace(HOLOHUB_ROOT=project / "applications", script_name="holoscan")

    create.handle_create(cli, _args(dryrun=True, directory=directory))

    assert "    add_holoscan_application(my_app)\n" in capsys.readouterr().out


def test_cpp_application_is_created_and_registered_in_sorted_order(
    cli, project, monkeypatch, capsys
):
    pytest.importorskip("cookiecutter")
    monkeypatch.chdir(project)

    create.handle_create(cli, _args())

    app = project / "applications/my_app"
    assert _generated_files(app) == CPP_FILES
    for name in CPP_FILES:
        text = (app / name).read_text(encoding="utf-8")
        assert "{{" not in text and "{%" not in text, name
    application = _application_metadata(app)
    assert application["name"] == "my_app"
    assert application["description"] == DESCRIPTION
    assert application["authors"] == [{"name": AUTHOR, "affiliation": AFFILIATION}]
    assert application["language"] == "C++"
    assert application["holoscan_sdk"]["minimum_required_version"] == "5.0.0"
    assert application["modes"]["ci"]["run"]["command"] == "./my_app --count 10 --period-ms 1"
    assert (project / "applications/CMakeLists.txt").read_text(encoding="utf-8") == (
        SOURCE_PROJECT_REGISTRATIONS.replace(
            "add_holoscan_application(zulu)",
            "add_holoscan_application(my_app)\nadd_holoscan_application(zulu)",
        )
    )
    output = capsys.readouterr().out
    assert f"- Implement the application in {app / 'cpp/main.cpp'}\n" in output
    assert "- Review the license headers in the generated source files\n" in output
    assert output.rstrip().endswith("   holoscan run my_app")


def test_next_steps_change_to_a_project_selected_from_elsewhere(
    cli, project, tmp_path, monkeypatch, capsys
):
    """A project selected with --project-root or HOLOSCAN_CLI_ROOT runs from its root."""
    pytest.importorskip("cookiecutter")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    create.handle_create(cli, _args())

    assert (project / "applications/my_app/metadata.json").is_file()
    run_line = capsys.readouterr().out.rstrip().splitlines()[-1]
    assert shlex.split(run_line) == [
        "cd",
        str(project.resolve()),
        "&&",
        "holoscan",
        "run",
        "my_app",
    ]


def test_python_application_is_created_as_a_standalone_project(tmp_path, monkeypatch, capsys):
    pytest.importorskip("cookiecutter")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    cli = SimpleNamespace(HOLOHUB_ROOT=work, script_name="holoscan")

    create.handle_create(cli, _args(language="python"))

    app = work / "my_app"
    assert _generated_files(app) == PYTHON_FILES
    assert not (work / "applications").exists()
    application = _application_metadata(app)
    assert application["language"] == "Python"
    command = application["modes"]["default"]["run"]["command"]
    assert command == "python3 '<holohub_app_source>/python/my_app.py' --count 100"
    # Keep paths with spaces compatible with older CLIs that expand before splitting.
    source = "/home/dev/My Projects/my_app"
    assert shlex.split(replace_placeholders(command, {"holohub_app_source": source})) == [
        "python3",
        f"{source}/python/my_app.py",
        "--count",
        "100",
    ]
    tests = (app / "tests/CMakeLists.txt").read_text(encoding="utf-8")
    assert "COMMAND ${Python3_EXECUTABLE} ${script} --count 10 --period-ms 1" in tests
    assert "option(HOLOHUB_BUILD_PYTHON" in (app / "CMakeLists.txt").read_text(encoding="utf-8")
    output = capsys.readouterr().out
    assert f"- Implement the application in {app / 'python/my_app.py'}\n" in output
    assert f"   cd {app} && holoscan run my_app --local" in output


def test_application_in_a_module_uses_the_module_registration(tmp_path, capsys):
    pytest.importorskip("cookiecutter")
    module = tmp_path / "holoscan-my-sensor"
    (module / "applications").mkdir(parents=True)
    (module / "applications/CMakeLists.txt").write_text(MODULE_REGISTRATIONS, encoding="utf-8")
    cli = SimpleNamespace(HOLOHUB_ROOT=module, script_name="holoscan")

    create.handle_create(cli, _args())

    assert (module / "applications/my_app/metadata.json").is_file()
    registrations = (module / "applications/CMakeLists.txt").read_text(encoding="utf-8")
    assert registrations == MODULE_REGISTRATIONS + "add_holohub_application(my_app)\n"


@pytest.mark.parametrize(
    "registrations,entry",
    [
        (MODULE_REGISTRATIONS, "add_holohub_application(my_app)"),
        (SOURCE_PROJECT_REGISTRATIONS, "add_holoscan_application(my_app)"),
    ],
)
@pytest.mark.parametrize("symlink", [False, True])
def test_explicit_applications_destination_registers_in_its_own_project(
    cli, project, tmp_path, monkeypatch, capsys, registrations, entry, symlink
):
    pytest.importorskip("cookiecutter")
    destination = tmp_path / "destination" / "applications"
    destination.mkdir(parents=True)
    registration_file = destination / "CMakeLists.txt"
    registration_file.write_text(registrations, encoding="utf-8")
    if symlink:
        # Preserve the applications/ convention when its storage has another name.
        storage = tmp_path / "application-storage"
        destination.rename(storage)
        destination.symlink_to(storage, target_is_directory=True)
    monkeypatch.chdir(project)

    create.handle_create(cli, _args(directory=destination, dryrun=True))
    assert f"    {entry}\n" in capsys.readouterr().out
    assert not (destination / "my_app").exists()
    assert registration_file.read_text(encoding="utf-8") == registrations

    create.handle_create(cli, _args(directory=destination))

    assert (destination / "my_app/metadata.json").is_file()
    assert f"{entry}\n" in registration_file.read_text(encoding="utf-8")
    assert (project / "applications/CMakeLists.txt").read_text() == SOURCE_PROJECT_REGISTRATIONS
    assert not (project / "applications/my_app").exists()
    # The next steps run the application from the project that registered it.
    run_line = capsys.readouterr().out.rstrip().splitlines()[-1]
    assert shlex.split(run_line) == [
        "cd",
        str(destination.parent),
        "&&",
        "holoscan",
        "run",
        "my_app",
    ]


def test_other_output_directory_does_not_modify_registrations(cli, project, tmp_path):
    pytest.importorskip("cookiecutter")
    destination = tmp_path / "examples"
    destination.mkdir()
    registration_file = destination / "CMakeLists.txt"
    registration_file.write_text(SOURCE_PROJECT_REGISTRATIONS, encoding="utf-8")

    create.handle_create(cli, _args(directory=destination))

    assert (destination / "my_app/metadata.json").is_file()
    assert registration_file.read_text() == SOURCE_PROJECT_REGISTRATIONS
    assert (project / "applications/CMakeLists.txt").read_text() == SOURCE_PROJECT_REGISTRATIONS


@pytest.mark.parametrize(
    "directory_name", ["space here", "developer's workspace", 'double"quote', r"back\slash"]
)
def test_generated_python_application_run_preview_preserves_directory_name(
    tmp_path, monkeypatch, capsys, directory_name
):
    pytest.importorskip("cookiecutter")
    parent = tmp_path / directory_name
    parent.mkdir()
    monkeypatch.chdir(parent)
    cli = SimpleNamespace(HOLOHUB_ROOT=parent, script_name="holoscan")
    create.handle_create(cli, _args(language="python"))
    # The printed next step can be pasted into a shell as is.
    run_line = capsys.readouterr().out.rstrip().splitlines()[-1]
    assert shlex.split(run_line) == [
        "cd",
        str(parent / "my_app"),
        "&&",
        "holoscan",
        "run",
        "my_app",
        "--local",
    ]
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("HOLOSCAN_CLI_") and key != "HOLOSCAN_SDK_ROOT"
    }
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")

    result = subprocess.run(
        [sys.executable, "-m", "holoscan_cli", "run", "my_app", "ci", "--local", "--dryrun"],
        cwd=parent / "my_app",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_ctest_finds_the_tests_of_an_application_in_a_module(tmp_path, monkeypatch):
    """Configure a pure-Python Module, which needs no SDK, with a Python application."""
    pytest.importorskip("cookiecutter")
    cmake = shutil.which("cmake")
    ctest = shutil.which("ctest")
    python = sys.executable if sys.version_info >= (3, 12) else shutil.which("python3.12")
    if cmake is None or ctest is None or python is None:
        pytest.skip("CMake and Python 3.12 are required to configure the generated Module")
    module = _create_pure_python_module(tmp_path, monkeypatch)
    cli = SimpleNamespace(HOLOHUB_ROOT=module, script_name="holoscan")
    create.handle_create(cli, _args(language="python"))
    build = tmp_path / "build"

    def run(*command):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run(
        cmake,
        "-S",
        str(module),
        "-B",
        str(build),
        f"-DPython_EXECUTABLE={python}",
        f"-DPython3_EXECUTABLE={python}",
    )
    tests = run(ctest, "--test-dir", str(build), "-N")
    assert "python.my_mod" in tests
    assert "my_app_pipeline" in tests
    assert "my_app_rejects_zero_count" in tests


@pytest.mark.parametrize("explicit", [False, True])
def test_applications_folder_without_registrations_is_left_alone(
    tmp_path, monkeypatch, capsys, explicit
):
    pytest.importorskip("cookiecutter")
    root = tmp_path / "project"
    if explicit:
        # A new applications/ folder in a directory that is not a project yet.
        outside = tmp_path / "outside"
        outside.mkdir()
        monkeypatch.chdir(outside)
        cli = SimpleNamespace(HOLOHUB_ROOT=outside, script_name="holoscan")
        directory = root / "applications"
    else:
        (root / "applications").mkdir(parents=True)
        cli = SimpleNamespace(HOLOHUB_ROOT=root, script_name="holoscan")
        directory = None

    create.handle_create(cli, _args(dryrun=True, directory=directory))
    assert "applications/CMakeLists.txt" not in capsys.readouterr().out

    create.handle_create(cli, _args(directory=directory))

    output = capsys.readouterr().out
    assert (root / "applications/my_app/metadata.json").is_file()
    assert not (root / "applications/CMakeLists.txt").exists()
    assert "Failed to add application" not in output
    # CMake configures the project root, so say that the application still
    # has to be added to the project's build.
    assert (
        "- Add the application to the project's CMake build: "
        f"{root / 'applications/CMakeLists.txt'} does not exist\n"
    ) in output


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # No registrations yet: use the packaged CMake support's command.
        ("", "add_holohub_application(my_app)\n"),
        (
            "# add_holoscan_application(other) is only a comment\n",
            "# add_holoscan_application(other) is only a comment\n"
            "add_holohub_application(my_app)\n",
        ),
        # Sorted, one per line: insert in order.
        (
            "add_holoscan_application(alpha)",
            "add_holoscan_application(alpha)\nadd_holoscan_application(my_app)\n",
        ),
        (
            "add_holoscan_application(zulu)\n",
            "add_holoscan_application(my_app)\nadd_holoscan_application(zulu)\n",
        ),
        (
            "add_holoscan_application(alpha)\nadd_holoscan_application(zulu)\n# end\n",
            "add_holoscan_application(alpha)\nadd_holoscan_application(my_app)\n"
            "add_holoscan_application(zulu)\n# end\n",
        ),
        # Unsorted or conditional registrations: append.
        (
            "add_holoscan_application(zulu)\nadd_holoscan_application(alpha)\n",
            "add_holoscan_application(zulu)\nadd_holoscan_application(alpha)\n"
            "add_holoscan_application(my_app)\n",
        ),
        (
            "if(ENABLE_ALPHA)\n  add_holohub_application(alpha)\nendif()\n",
            "if(ENABLE_ALPHA)\n  add_holohub_application(alpha)\nendif()\n"
            "add_holohub_application(my_app)\n",
        ),
        # Sorted but inside a condition: append after the block, never inside it.
        (
            "if(ENABLE_EXAMPLES)\nadd_holoscan_application(alpha)\n"
            "add_holoscan_application(zulu)\nendif()\n",
            "if(ENABLE_EXAMPLES)\nadd_holoscan_application(alpha)\n"
            "add_holoscan_application(zulu)\nendif()\nadd_holoscan_application(my_app)\n",
        ),
        # Calls in bracket comments are not registrations.
        (
            "#[[\nadd_holohub_application(my_app)\n]]\n"
            "add_holoscan_application(alpha)\nadd_holoscan_application(zulu)\n",
            "#[[\nadd_holohub_application(my_app)\n]]\n"
            "add_holoscan_application(alpha)\nadd_holoscan_application(my_app)\n"
            "add_holoscan_application(zulu)\n",
        ),
        # A plain CMake folder adds its applications with add_subdirectory().
        (
            "add_subdirectory(alpha)\nadd_subdirectory(zulu)\n",
            "add_subdirectory(alpha)\nadd_subdirectory(my_app)\nadd_subdirectory(zulu)\n",
        ),
        # Other folders added next to registrations keep the registration command.
        (
            "add_subdirectory(common)\n"
            "add_holoscan_application(alpha)\nadd_holoscan_application(zulu)\n",
            "add_subdirectory(common)\n"
            "add_holoscan_application(alpha)\nadd_holoscan_application(my_app)\n"
            "add_holoscan_application(zulu)\n",
        ),
        # A call that names its folder on a later line still sets the command,
        # and the new line goes after it rather than inside it.
        (
            "add_subdirectory(\n  alpha\n)\n",
            "add_subdirectory(\n  alpha\n)\nadd_subdirectory(my_app)\n",
        ),
        (
            "add_subdirectory(  # The first application\n  alpha)\nadd_subdirectory(zulu)\n",
            "add_subdirectory(  # The first application\n  alpha)\nadd_subdirectory(zulu)\n"
            "add_subdirectory(my_app)\n",
        ),
        # A project's wrapper of the registration command keeps its options.
        (
            "add_subdirectory(common)\n"
            "holoscan_radar_add_application(siso\n    DIRECTORY fmcw/siso\n)\n",
            "add_subdirectory(common)\n"
            "holoscan_radar_add_application(siso\n    DIRECTORY fmcw/siso\n)\n"
            "holoscan_radar_add_application(my_app)\n",
        ),
    ],
)
def test_registration_follows_the_existing_file(text, expected):
    (added,) = [line for line in expected.splitlines() if line not in text.splitlines()]

    assert create._application_registration(text, "my_app") == (expected, added)


@pytest.mark.parametrize(
    "text",
    [
        "add_holoscan_application(my_app)\n",
        "add_holohub_application(my_app\n    DEPENDS OPERATORS my_op\n)\n",
        "if(ENABLE)\n  add_holohub_application(my_app)\nendif()\n",
        "add_subdirectory(my_app)\n",
        "add_subdirectory(\n  my_app\n)\n",
    ],
)
def test_registration_skips_a_registered_application(text):
    assert create._application_registration(text, "my_app") is None


def test_failed_registration_write_keeps_the_existing_file(project, monkeypatch, capsys):
    registration_file = project / "applications/CMakeLists.txt"
    # UTF-8 cannot encode a lone surrogate, so writing this text fails.
    monkeypatch.setattr(
        create, "_application_registration", lambda text, name: (text + "\udc80\n", "")
    )

    create._add_to_cmakelists(registration_file, "my_app")

    assert "Failed to add application" in capsys.readouterr().out
    assert registration_file.read_text(encoding="utf-8") == SOURCE_PROJECT_REGISTRATIONS
    assert sorted(path.name for path in registration_file.parent.iterdir()) == ["CMakeLists.txt"]


def test_symlinked_applications_folder_runs_from_the_project(
    cli, project, tmp_path, monkeypatch, capsys
):
    pytest.importorskip("cookiecutter")
    storage = tmp_path / "storage/apps"
    storage.parent.mkdir()
    (project / "applications").rename(storage)
    (project / "applications").symlink_to(storage, target_is_directory=True)
    monkeypatch.chdir(project)

    create.handle_create(cli, _args())

    assert (storage / "my_app/metadata.json").is_file()
    assert "add_holoscan_application(my_app)\n" in (storage / "CMakeLists.txt").read_text()
    assert capsys.readouterr().out.rstrip().endswith("\n   holoscan run my_app")


def test_packaged_template_name_wins_over_a_directory_with_that_name(cli, project, capsys):
    custom = project / "application"
    custom.mkdir()
    (custom / "cookiecutter.json").write_text(
        json.dumps({"project_name": "x", "project_slug": "x"}), encoding="utf-8"
    )

    create.handle_create(cli, _args(dryrun=True))
    assert "Template: packaged application template" in capsys.readouterr().out

    create.handle_create(cli, _args(dryrun=True, template="./application"))
    assert f"Template: {custom}" in capsys.readouterr().out


def test_application_with_both_languages_has_metadata_for_each(cli, project, monkeypatch, capsys):
    pytest.importorskip("cookiecutter")
    monkeypatch.chdir(project)

    create.handle_create(cli, _args(language=["cpp", "python"]))

    app = project / "applications/my_app"
    assert _generated_files(app) == BOTH_FILES
    commands = {}
    for language, name in (("cpp", "C++"), ("python", "Python")):
        application = json.loads((app / language / "metadata.json").read_text())["application"]
        assert application["language"] == name
        assert application["description"] == DESCRIPTION
        commands[language] = application["modes"]["default"]["run"]["command"]
    # Each metadata.json is in its language folder, which is <holohub_app_source>.
    assert commands == {
        "cpp": "./my_app --count 100",
        "python": "python3 '<holohub_app_source>/my_app.py' --count 100",
    }
    registrations = (project / "applications/CMakeLists.txt").read_text(encoding="utf-8")
    assert registrations.count("add_holoscan_application(my_app)\n") == 1
    output = capsys.readouterr().out
    assert f"- Implement the application in {app / 'cpp/main.cpp'} and " in output
    assert f"- Update project metadata in {app / 'cpp/metadata.json'} and " in output
    assert output.rstrip().splitlines()[-2:] == [
        "   holoscan run my_app --language cpp",
        "   holoscan run my_app --language python",
    ]


@pytest.mark.parametrize("dryrun", [False, True])
def test_standalone_application_takes_one_language(tmp_path, monkeypatch, capsys, dryrun):
    monkeypatch.chdir(tmp_path)
    cli = SimpleNamespace(HOLOHUB_ROOT=tmp_path, script_name="holoscan")

    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(language=["cpp", "python"], dryrun=dryrun))

    assert "A standalone application takes one language." in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_both_languages_from_the_context_still_need_a_project(tmp_path, monkeypatch, capfd):
    """Template answers, such as interactive ones, can select both languages too."""
    pytest.importorskip("cookiecutter")
    monkeypatch.chdir(tmp_path)
    cli = SimpleNamespace(HOLOHUB_ROOT=tmp_path, script_name="holoscan")

    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(context=[*_args().context, "language=cpp,python"]))

    assert "A standalone application takes one language." in capfd.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_custom_template_takes_one_language(cli, project, capsys):
    custom = project / "custom"
    custom.mkdir()
    (custom / "cookiecutter.json").write_text(
        json.dumps({"project_name": "x", "project_slug": "x"}), encoding="utf-8"
    )

    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(template=str(custom), language=["cpp", "python"]))

    assert "custom templates take one language" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"context": ["holoscan_version=4.6.0"]}, "older than 5.0.0"),
        ({"context": ["holoscan_version=5.0"]}, "holoscan_version '5.0' must be"),
        ({"context": ["version=1.0"]}, "version '1.0' must be"),
        ({"context": ["language=rust"]}, "language 'rust' must be"),
        ({"context": ["language=cpp,cpp"]}, "language 'cpp,cpp' must be"),
        ({"context": ["description=first line\nsecond line"]}, "description must be a single"),
        ({"context": ["copyright_holder=Example\u2028Org"]}, "copyright_holder must be a single"),
        ({"project": "9lives"}, "project_slug '9lives' must be snake_case"),
        # CMake reserves "test" and "codegen", and "tests" is the tests' build folder.
        ({"project": "test"}, "project_slug 'test' cannot name a C++ executable"),
        ({"project": "codegen"}, "project_slug 'codegen' cannot name a C++ executable"),
        ({"project": "tests"}, "project_slug 'tests' cannot name a C++ executable"),
        ({"project": "test", "language": ["cpp", "python"]}, "project_slug 'test' cannot name"),
        # The script would be imported in place of these modules.
        ({"project": "signal", "language": "python"}, "project_slug 'signal' is the name of"),
        (
            {"project": "signal", "language": ["cpp", "python"]},
            "project_slug 'signal' is the name of",
        ),
        ({"project": "holoscan", "language": "python"}, "project_slug 'holoscan' is the name of"),
    ],
)
def test_application_template_rejects_invalid_context(cli, project, capfd, overrides, message):
    pytest.importorskip("cookiecutter")

    with pytest.raises(SystemExit):
        create.handle_create(cli, _args(**overrides))

    assert message in capfd.readouterr().err
    assert sorted(path.name for path in (project / "applications").iterdir()) == ["CMakeLists.txt"]
    registrations = (project / "applications/CMakeLists.txt").read_text(encoding="utf-8")
    assert registrations == SOURCE_PROJECT_REGISTRATIONS


@pytest.mark.parametrize("language", ["cpp", "python"])
@pytest.mark.parametrize("outside", [False, True])
def test_registered_application_configures_without_the_sdk(
    cli, project, tmp_path, language, outside
):
    """Configure the source project with the application's language scope disabled."""
    pytest.importorskip("cookiecutter")
    cmake = shutil.which("cmake")
    if cmake is None:
        pytest.skip("CMake is required to configure the generated application")
    (project / "CMakeLists.txt").write_text(SOURCE_PROJECT_CMAKE, encoding="utf-8")
    if outside:
        cli.HOLOHUB_ROOT = tmp_path / "elsewhere"
        cli.HOLOHUB_ROOT.mkdir()
    create.handle_create(
        cli, _args(language=language, directory=project / "applications" if outside else None)
    )
    build = tmp_path / "build"

    result = subprocess.run(
        [
            cmake,
            "-S",
            str(project),
            "-B",
            str(build),
            "-DAPP_my_app=ON",
            "-DHOLOHUB_BUILD_CPP=OFF",
            "-DHOLOHUB_BUILD_PYTHON=OFF",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (build / "applications/my_app").is_dir()


def test_standalone_python_application_registers_its_tests_without_the_sdk(tmp_path, monkeypatch):
    pytest.importorskip("cookiecutter")
    cmake = shutil.which("cmake")
    ctest = shutil.which("ctest")
    python = sys.executable if sys.version_info >= (3, 12) else shutil.which("python3.12")
    if cmake is None or ctest is None or python is None:
        pytest.skip("CMake and Python 3.12 are required to configure the generated application")
    monkeypatch.chdir(tmp_path)
    cli = SimpleNamespace(HOLOHUB_ROOT=tmp_path, script_name="holoscan")
    create.handle_create(cli, _args(language="python"))
    build = tmp_path / "build"

    def run(*command):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run(cmake, "-S", str(tmp_path / "my_app"), "-B", str(build), f"-DPython3_EXECUTABLE={python}")
    tests = run(ctest, "--test-dir", str(build), "-N", "-L", "my_app")
    assert "my_app_pipeline" in tests
    assert "my_app_rejects_zero_count" in tests


def _cmake_for_cpp() -> str:
    """Return CMake if it can configure the generated C++ application, else skip."""
    cmake = shutil.which("cmake")
    if cmake is None or shutil.which("c++") is None:
        pytest.skip("CMake and a C++ compiler are required to configure the application")
    version = subprocess.run([cmake, "--version"], capture_output=True, text=True).stdout.split()
    if tuple(int(part) for part in version[2].split(".")[:2]) < (4, 0):
        pytest.skip("The generated C++ application requires CMake 4.0 or later")
    return cmake


def _fake_sdk(root: Path) -> Path:
    """Create a package that find_package(holoscan 5.0.0 COMPONENTS core) accepts."""
    package = root / "lib/cmake/holoscan"
    package.mkdir(parents=True)
    (package / "holoscan-config.cmake").write_text(
        "add_library(holoscan::core INTERFACE IMPORTED)\n", encoding="utf-8"
    )
    (package / "holoscan-config-version.cmake").write_text(
        'set(PACKAGE_VERSION "5.0.0")\nset(PACKAGE_VERSION_COMPATIBLE TRUE)\n',
        encoding="utf-8",
    )
    return root


def test_sdk_selected_by_the_cli_wins_over_the_environment(tmp_path, monkeypatch):
    """--local-sdk-root reaches CMake as CMAKE_PREFIX_PATH, ahead of HOLOSCAN_SDK_ROOT."""
    pytest.importorskip("cookiecutter")
    cmake = _cmake_for_cpp()
    monkeypatch.chdir(tmp_path)
    create.handle_create(SimpleNamespace(HOLOHUB_ROOT=tmp_path, script_name="holoscan"), _args())
    for sdk in ("selected", "environment"):
        _fake_sdk(tmp_path / sdk)
    build = tmp_path / "build"

    result = subprocess.run(
        [
            cmake,
            "-S",
            str(tmp_path / "my_app/cpp"),
            "-B",
            str(build),
            f"-DCMAKE_PREFIX_PATH={tmp_path / 'selected'}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "HOLOSCAN_SDK_ROOT": str(tmp_path / "environment")},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    cache = (build / "CMakeCache.txt").read_text(encoding="utf-8")
    assert f"holoscan_DIR:PATH={tmp_path / 'selected/lib/cmake/holoscan'}\n" in cache


def test_each_language_registers_its_own_tests(cli, project, tmp_path):
    """The CLI's --language switch configures one implementation and its tests."""
    pytest.importorskip("cookiecutter")
    cmake = _cmake_for_cpp()
    ctest = shutil.which("ctest")
    python = sys.executable if sys.version_info >= (3, 12) else shutil.which("python3.12")
    if ctest is None or python is None:
        pytest.skip("CTest and Python 3.12 are required to list the generated tests")
    (project / "CMakeLists.txt").write_text(SOURCE_PROJECT_CMAKE, encoding="utf-8")
    create.handle_create(cli, _args(language=["cpp", "python"]))
    build = tmp_path / "build"
    configure = [
        cmake,
        "-S",
        str(project),
        "-B",
        str(build),
        "-DAPP_my_app=ON",
        f"-DCMAKE_PREFIX_PATH={_fake_sdk(tmp_path / 'sdk')}",
        f"-DPython3_EXECUTABLE={python}",
    ]

    def tests(*options):
        for command in ([*configure, *options], [ctest, "--test-dir", str(build), "-N"]):
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            assert result.returncode == 0, result.stdout + result.stderr
        return {line.split(":")[-1].strip() for line in result.stdout.splitlines() if "#" in line}

    cpp = {"my_app_cpp_pipeline", "my_app_cpp_rejects_zero_count"}
    python_tests = {"my_app_python_pipeline", "my_app_python_rejects_zero_count"}
    assert tests() == cpp | python_tests
    assert tests("-DHOLOHUB_BUILD_CPP=OFF", "-DHOLOHUB_BUILD_PYTHON=ON") == python_tests
    assert tests("-DHOLOHUB_BUILD_CPP=ON", "-DHOLOHUB_BUILD_PYTHON=OFF") == cpp
