"""The runner and backend probe import no QGIS, so they test headless.

The in-process backend uses the dev group's duckdb; the CLI backend tests
only run where a duckdb >= 2.0 binary is on PATH.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import pytest

from iceberg_toolkit.qgis_io import duckdb_env
from iceberg_toolkit.qgis_io.runner import CancelledError, RunError, Runner

if TYPE_CHECKING:
    from iceberg_toolkit.qgis_io.duckdb_env import Backend


@pytest.fixture
def inprocess() -> Backend:
    backend = duckdb_env.probe_inprocess()
    if backend is None:
        pytest.skip("no in-process duckdb >= 2.0")
    return backend


def test_parse_version_reads_the_usual_shapes():
    assert duckdb_env.parse_version("2.0.1") == (2, 0, 1)
    assert duckdb_env.parse_version("v2.0.1 (Andium) b390a") == (2, 0, 1)
    assert duckdb_env.parse_version("1.4") == (1, 4)
    assert duckdb_env.parse_version("nope") == ()


def test_inprocess_runs_statements_and_returns_the_final_query(inprocess):
    runner = Runner(inprocess)
    rows = runner.run(["CREATE TABLE t AS SELECT 41 AS a"], "SELECT a + 1 FROM t")
    assert rows == [(42,)]


def test_inprocess_surfaces_sql_errors(inprocess):
    with pytest.raises(RunError, match=r"SYNTAX_ERROR|Parser"):
        Runner(inprocess).run(["THIS IS NOT SQL"])


def test_cancel_before_run_stops_immediately(inprocess):
    runner = Runner(inprocess)
    runner.cancel()
    with pytest.raises(CancelledError):
        runner.run(["SELECT 1"])


def test_cancel_interrupts_a_long_statement(inprocess):
    runner = Runner(inprocess)

    def cancel_soon() -> None:
        time.sleep(0.3)
        runner.cancel()

    thread = threading.Thread(target=cancel_soon)
    thread.start()
    slow = "SELECT count(*) FROM range(10000000000)"
    try:
        with pytest.raises(CancelledError):
            runner.run([slow])
    finally:
        thread.join()


@pytest.fixture
def cli() -> Backend:
    backend = duckdb_env.probe_cli()
    if backend is None:
        pytest.skip("no duckdb >= 2.0 CLI on PATH")
    return backend


def test_cli_runs_statements_and_returns_the_final_query(cli):
    runner = Runner(cli)
    rows = runner.run(["CREATE TABLE t AS SELECT 41 AS a"], "SELECT a + 1 AS b FROM t")
    assert rows == [(42,)]


def test_cli_surfaces_sql_errors(cli):
    with pytest.raises(RunError):
        Runner(cli).run(["THIS IS NOT SQL"])


def test_probe_cli_names_an_outdated_binary(monkeypatch):
    monkeypatch.setattr(duckdb_env, "cli_version", lambda path: (1, 4, 1))
    monkeypatch.setattr(duckdb_env.shutil, "which", lambda name: "/old/duckdb")
    too_old: list[str] = []
    assert duckdb_env.probe_cli(too_old=too_old) is None
    assert too_old == ["duckdb 1.4.1 at /old/duckdb"]


def test_probe_cli_stays_quiet_about_binaries_that_will_not_run(monkeypatch):
    monkeypatch.setattr(duckdb_env, "cli_version", lambda path: ())
    monkeypatch.setattr(duckdb_env.shutil, "which", lambda name: "/broken/duckdb")
    too_old: list[str] = []
    assert duckdb_env.probe_cli(too_old=too_old) is None
    assert too_old == []
