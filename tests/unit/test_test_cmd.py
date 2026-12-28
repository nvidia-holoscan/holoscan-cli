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

"""Unit tests for ``holoscan test`` summary formatting, filtering, and ``--json``."""

from __future__ import annotations

import base64
import gzip
import json
import shlex
import subprocess
import sys
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import pytest

from holoscan_cli import cli as project_cli
from holoscan_cli.commands import test_cmd
from holoscan_cli.utils.json_output import SCHEMA_VERSION


def _write_ctest_results(binary_dir: Path, tests_xml: str, tag: str = "20261209-0600") -> Path:
    testing_dir = binary_dir / "Testing"
    tag_dir = testing_dir / tag
    temp_dir = testing_dir / "Temporary"
    tag_dir.mkdir(parents=True)
    temp_dir.mkdir(parents=True)
    (testing_dir / "TAG").write_text(f"{tag}\nNightly\n", encoding="utf-8")
    (tag_dir / "Test.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Site><Testing>{tests_xml}</Testing></Site>\n',
        encoding="utf-8",
    )
    log_path = temp_dir / f"LastTest_{tag}.log"
    log_path.write_text("ctest log\n", encoding="utf-8")
    return log_path


class _StubContainer:
    def __init__(
        self,
        project_name: str,
        project_type: str = "application",
        exit_code: int = 0,
        on_run=None,
    ):
        self.project_metadata = {"project_name": project_name, "project_type": project_type}
        self.dryrun = False
        self.verbose = False
        self.cuda_version = "13"
        self.exit_code = exit_code
        self.on_run = on_run
        self.build_calls: list[dict] = []
        self.run_calls: list[dict] = []

    def build(self, **kwargs):
        self.build_calls.append(kwargs)
        print("building container")

    def resolve_run_image(self, img=None):
        return img or "holohub:latest"

    def compose_run_args(self, docker_opts="", **_kwargs):
        return docker_opts

    def run(self, **kwargs):
        self.run_calls.append(kwargs)
        if self.on_run is not None:
            self.on_run()
        print("container runner output")
        if self.exit_code:
            raise SystemExit(self.exit_code)


class _StubCLI:
    DEFAULT_CTEST_SCRIPT = "/opt/holoscan/container.ctest"

    def __init__(
        self,
        root: Path,
        project_name: str = "smoke_app",
        project_type: str = "application",
        exit_code: int = 0,
        on_run=None,
    ):
        self.HOLOHUB_ROOT = root
        self.DEFAULT_SDK_DIR = root / "sdk"
        self.DEFAULT_DATA_DIR = root / "data"
        self.container = _StubContainer(
            project_name, project_type=project_type, exit_code=exit_code, on_run=on_run
        )

    def make_project_container(self, project_name=None, language=None):
        return self.container


def _test_args(**overrides) -> Namespace:
    defaults = {
        "project": "smoke_app",
        "local": False,
        "verbose": False,
        "dryrun": False,
        "clear_cache": False,
        "language": None,
        "site_name": None,
        "cdash_url": None,
        "platform_name": None,
        "filter": None,
        "json": False,
        "cmake_options": None,
        "ctest_options": None,
        "no_xvfb": True,
        "ctest_script": None,
        "coverage": False,
        "no_docker_build": True,
        "build_name_suffix": None,
        "docker_file": None,
        "base_img": None,
        "img": None,
        "no_cache": False,
        "build_args": None,
        "cuda": None,
        "extra_scripts": None,
        "docker_opts": None,
        "forward_env": None,
        "local_sdk_root": None,
        "persistent": False,
        "nsys_profile": False,
        "nsys_location": "",
        "as_root": False,
        "add_volume": None,
        "mps": False,
    }
    defaults.update(overrides)
    return Namespace(**defaults)


def test_parser_accepts_filter_short_long_and_json(monkeypatch, tmp_path):
    monkeypatch.setattr(project_cli.HoloscanCLI, "HOLOHUB_ROOT", tmp_path)
    with patch.object(project_cli.metadata_util, "gather_metadata", return_value=[]):
        cli = project_cli.HoloscanCLI(script_name="holoscan")

    args = cli.parser.parse_args(["test", "my_app", "-k", "unit|smoke", "--json"])
    assert args.filter == "unit|smoke"
    assert args.json is True

    args_long = cli.parser.parse_args(["test", "my_app", "--filter", "app_.*"])
    assert args_long.filter == "app_.*"
    assert args_long.json is False


def test_parse_ctest_results_handles_passed_failed_gzip_and_skipped(tmp_path):
    compressed = base64.b64encode(gzip.compress(b"AssertionError: boom\n")).decode("ascii")
    xml = f"""
    <Test Status="passed">
      <Name>test_fast</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.25</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Completed</Value></NamedMeasurement>
        <Measurement><Value>all ok</Value></Measurement>
      </Results>
    </Test>
    <Test Status="failed">
      <Name>test_broken</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>1.5</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Completed</Value></NamedMeasurement>
        <Measurement><Value encoding="base64" compression="gzip">{compressed}</Value></Measurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_skipped</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Skipped</Value></NamedMeasurement>
      </Results>
    </Test>
    """
    log_path = _write_ctest_results(tmp_path, xml)

    results = test_cmd.parse_ctest_results(tmp_path)
    assert results is not None
    assert results["passed"] == 1
    assert results["failed"] == 1
    assert results["skipped"] == 1
    assert results["total"] == 3
    assert results["duration_s"] == 1.75
    assert results["log_path"] == str(log_path)
    assert results["tests"] == [
        {"name": "test_fast", "status": "passed", "duration_s": 0.25},
        {
            "name": "test_broken",
            "status": "failed",
            "duration_s": 1.5,
            "output": "AssertionError: boom\n",
        },
        {"name": "test_skipped", "status": "skipped", "duration_s": 0.0},
    ]

    summary = test_cmd.format_test_summary(results)
    assert "Test summary (1/3 passed, 1 failed, 1 skipped in 1.75s):" in summary
    assert "PASS  test_fast (0.25s)" in summary
    assert "FAIL  test_broken (1.50s)" in summary
    assert "SKIP  test_skipped (0.00s)" in summary
    assert f"Log: {log_path}" in summary
    assert "--- FAILED: test_broken ---" in summary
    assert "AssertionError: boom" in summary


def test_parse_ctest_results_returns_none_when_missing_or_invalid(tmp_path):
    assert test_cmd.parse_ctest_results(tmp_path) is None
    (tmp_path / "Testing").mkdir()
    (tmp_path / "Testing" / "TAG").write_text("20261209-0600\n", encoding="utf-8")
    assert test_cmd.parse_ctest_results(tmp_path) is None
    (tmp_path / "Testing" / "20261209-0600").mkdir()
    (tmp_path / "Testing" / "20261209-0600" / "Test.xml").write_text("<broken", encoding="utf-8")
    assert test_cmd.parse_ctest_results(tmp_path) is None


def test_handle_test_filter_quotes_regex_and_prints_summary(tmp_path, capsys):
    def write_results():
        _write_ctest_results(
            tmp_path / "build-smoke_app",
            """
            <Test Status="passed">
              <Name>smoke_unit</Name>
              <Results>
                <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.4</Value></NamedMeasurement>
              </Results>
            </Test>
            """,
        )

    cli = _StubCLI(tmp_path, on_run=write_results)
    test_cmd.handle_test(cli, _test_args(filter="unit|smoke"))

    ctest_command = cli.container.run_calls[0]["extra_args"][1]
    assert shlex.quote("-DCTEST_TEST_INCLUDE=unit|smoke") in ctest_command
    out = capsys.readouterr().out
    assert "Test summary (1/1 passed in 0.40s):" in out
    assert "PASS  smoke_unit (0.40s)" in out


def test_handle_test_prints_failure_output_and_preserves_exit_code(tmp_path, capsys):
    def write_results():
        _write_ctest_results(
            tmp_path / "build-smoke_app",
            """
            <Test Status="failed">
              <Name>smoke_fail</Name>
              <Results>
                <NamedMeasurement type="numeric/double" name="Execution Time"><Value>1.2</Value></NamedMeasurement>
                <Measurement><Value>traceback line 1\nAssertionError: bad</Value></Measurement>
              </Results>
            </Test>
            """,
        )

    cli = _StubCLI(tmp_path, exit_code=8, on_run=write_results)
    with pytest.raises(SystemExit) as exc:
        test_cmd.handle_test(cli, _test_args())

    assert exc.value.code == 8
    out = capsys.readouterr().out
    assert "FAIL  smoke_fail (1.20s)" in out
    assert "--- FAILED: smoke_fail ---" in out
    assert "AssertionError: bad" in out


def test_handle_test_json_emits_only_json_on_stdout_and_disables_tty(tmp_path, monkeypatch, capsys):
    log_holder: list[Path] = []
    seen_isatty: list[bool] = []

    def write_results():
        seen_isatty.append(sys.stdout.isatty())
        log_holder.append(
            _write_ctest_results(
                tmp_path / "build-smoke_app",
                """
                <Test Status="passed">
                  <Name>smoke_data</Name>
                  <Results>
                    <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.12</Value></NamedMeasurement>
                  </Results>
                </Test>
                """,
            )
        )

    # Simulate `holoscan test my_app --json > report.json` while stderr is a TTY.
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    cli = _StubCLI(tmp_path, exit_code=0, on_run=write_results)
    test_cmd.handle_test(cli, _test_args(no_docker_build=False, json=True))

    captured = capsys.readouterr()
    assert seen_isatty == [False]
    payload = json.loads(captured.out)
    assert payload == {
        "schema_version": SCHEMA_VERSION,
        "project": "smoke_app",
        "exit_code": 0,
        "passed": 1,
        "failed": 0,
        "skipped": 0,
        "total": 1,
        "duration_s": 0.12,
        "log_path": str(log_holder[0]),
        "tests": [{"name": "smoke_data", "status": "passed", "duration_s": 0.12}],
    }
    assert "building container" in captured.err
    assert "container runner output" in captured.err
    ctest_command = cli.container.run_calls[0]["extra_args"][1]
    assert ctest_command.endswith("} >&2")


def test_handle_test_module_reads_results_from_default_build_dir(tmp_path, capsys):
    def write_results():
        _write_ctest_results(
            tmp_path / "build-",
            """
            <Test Status="passed">
              <Name>module_unit</Name>
              <Results>
                <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.3</Value></NamedMeasurement>
              </Results>
            </Test>
            """,
        )

    cli = _StubCLI(
        tmp_path, project_name="holoscan-my-sensor", project_type="module", on_run=write_results
    )
    test_cmd.handle_test(cli, _test_args(project="holoscan-my-sensor", json=True))

    payload = json.loads(capsys.readouterr().out)
    assert payload["project"] == "holoscan-my-sensor"
    assert payload["passed"] == 1
    assert payload["tests"][0]["name"] == "module_unit"


def test_handle_test_ignores_stale_results_when_run_fails_before_writing(tmp_path, capsys):
    # Pre-existing report from an earlier successful run.
    _write_ctest_results(
        tmp_path / "build-smoke_app",
        """
        <Test Status="passed">
          <Name>stale_test</Name>
          <Results>
            <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.1</Value></NamedMeasurement>
          </Results>
        </Test>
        """,
    )
    cli = _StubCLI(tmp_path, exit_code=2, on_run=None)

    with pytest.raises(SystemExit) as exc:
        test_cmd.handle_test(cli, _test_args(json=True))

    assert exc.value.code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == 2
    assert payload["total"] == 0
    assert payload["tests"] == []


def test_handle_test_local_json_preserves_nonzero_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cli = _StubCLI(tmp_path)

    def fake_run_command(cmd, **kwargs):
        _write_ctest_results(
            tmp_path / "build-smoke_app",
            """
            <Test Status="failed">
              <Name>local_fail</Name>
              <Results>
                <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.5</Value></NamedMeasurement>
                <Measurement><Value>failed locally</Value></Measurement>
              </Results>
            </Test>
            """,
        )
        return subprocess.CompletedProcess(cmd, 2)

    monkeypatch.setattr(test_cmd, "run_command", fake_run_command)

    with pytest.raises(SystemExit) as exc:
        test_cmd.handle_test(cli, _test_args(local=True, json=True))

    assert exc.value.code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["exit_code"] == 2
    assert payload["failed"] == 1
    assert payload["tests"][0]["output"] == "failed locally"


def test_parse_ctest_results_ignores_text_and_non_finite_execution_time(tmp_path):
    xml = """
    <Test Status="passed">
      <Name>test_metric_collision</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.75</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Execution Time"><Value>nan</Value></NamedMeasurement>
      </Results>
    </Test>
    <Test Status="passed">
      <Name>test_nonfinite</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>nan</Value></NamedMeasurement>
      </Results>
    </Test>
    """
    _write_ctest_results(tmp_path, xml)

    results = test_cmd.parse_ctest_results(tmp_path)
    assert results is not None
    assert results["tests"] == [
        {"name": "test_metric_collision", "status": "passed", "duration_s": 0.75},
        {"name": "test_nonfinite", "status": "passed", "duration_s": 0.0},
    ]
    assert results["duration_s"] == 0.75
    json.dumps(results, allow_nan=False)


def test_container_ctest_filter_guard_preserves_cmake_falsy_regexes():
    ctest_script = (
        Path(__file__).resolve().parents[2] / "src" / "holoscan_cli" / "testing" / "container.ctest"
    ).read_text(encoding="utf-8")
    assert (
        'if(DEFINED CTEST_TEST_INCLUDE AND NOT "${CTEST_TEST_INCLUDE}" STREQUAL "")' in ctest_script
    )


def test_parse_ctest_results_distinguishes_notrun_failures_from_skips(tmp_path):
    xml = """
    <Test Status="notrun">
      <Name>test_missing_exe</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Unable to find executable</Value></NamedMeasurement>
        <Measurement><Value>Unable to find executable: /build/missing_bin</Value></Measurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_missing_req_file</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Required Files Missing</Value></NamedMeasurement>
        <Measurement><Value>Required files were not found</Value></Measurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_fixture_failed</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Fixture dependency failed</Value></NamedMeasurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_empty_completion</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_disabled</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>Disabled</Value></NamedMeasurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_skip_rc</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>SKIP_RETURN_CODE=1</Value></NamedMeasurement>
      </Results>
    </Test>
    <Test Status="notrun">
      <Name>test_skip_regex</Name>
      <Results>
        <NamedMeasurement type="numeric/double" name="Execution Time"><Value>0.0</Value></NamedMeasurement>
        <NamedMeasurement type="text/string" name="Completion Status"><Value>SKIP_REGULAR_EXPRESSION_MATCHED</Value></NamedMeasurement>
      </Results>
    </Test>
    """
    _write_ctest_results(tmp_path, xml)

    results = test_cmd.parse_ctest_results(tmp_path)
    assert results is not None
    assert results["passed"] == 0
    assert results["failed"] == 4
    assert results["skipped"] == 3
    assert results["total"] == 7

    by_name = {item["name"]: item for item in results["tests"]}
    assert by_name["test_missing_exe"]["status"] == "failed"
    assert by_name["test_missing_exe"]["output"] == "Unable to find executable: /build/missing_bin"
    assert by_name["test_missing_req_file"]["status"] == "failed"
    assert by_name["test_fixture_failed"]["status"] == "failed"
    assert by_name["test_empty_completion"]["status"] == "failed"
    assert by_name["test_disabled"]["status"] == "skipped"
    assert by_name["test_skip_rc"]["status"] == "skipped"
    assert by_name["test_skip_regex"]["status"] == "skipped"

    summary = test_cmd.format_test_summary(results)
    assert "Test summary (0/7 passed, 4 failed, 3 skipped in 0.00s):" in summary
    assert "FAIL  test_missing_exe (0.00s)" in summary
    assert "--- FAILED: test_missing_exe ---" in summary
    assert "Unable to find executable: /build/missing_bin" in summary
    assert "SKIP  test_disabled (0.00s)" in summary
