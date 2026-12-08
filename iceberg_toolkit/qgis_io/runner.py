"""Run DuckDB SQL on whichever backend :mod:`duckdb_env` found.

A job is a sequence of statements run in one session, in order. Jobs run
on a worker thread (a QgsTask), so every runner is cancellable from the
main thread: in-process through ``interrupt()``, the CLI through killing
the subprocess.
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec B404 - the sidecar is the point
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.errors import IcebergToolkitError

if TYPE_CHECKING:
    from .duckdb_env import Backend


class CancelledError(IcebergToolkitError):
    """The job stopped because the user cancelled it."""


class RunError(IcebergToolkitError):
    """The job stopped because DuckDB refused a statement."""


class Runner:
    """Runs one job at a time on ``backend``; cancellable between and during statements."""

    def __init__(self, backend: Backend) -> None:
        self.backend = backend
        self._lock = threading.Lock()
        self._cancelled = False
        self._connection: Any = None
        self._process: subprocess.Popen[str] | None = None

    def cancel(self) -> None:
        """Stop the running job as soon as DuckDB notices. Thread-safe."""
        with self._lock:
            self._cancelled = True
            if self._connection is not None:
                self._connection.interrupt()
            if self._process is not None:
                self._process.kill()

    def run(self, statements: list[str], final_query: str | None = None) -> list[Any]:
        """Run ``statements`` in order; return ``final_query`` rows as JSON values.

        Raises:
            CancelledError: :meth:`cancel` was called.
            RunError: DuckDB refused a statement.
        """
        if self.backend.kind == "inprocess":
            return self._run_inprocess(statements, final_query)
        return self._run_cli(statements, final_query)

    def _check_cancel(self) -> None:
        with self._lock:
            if self._cancelled:
                raise CancelledError("cancelled")

    def _run_inprocess(self, statements: list[str], final_query: str | None) -> list[Any]:
        import duckdb

        connection = duckdb.connect()
        with self._lock:
            self._connection = connection
        try:
            for statement in statements:
                self._check_cancel()
                self._execute(connection, statement, duckdb)
            rows: list[Any] = []
            if final_query is not None:
                self._check_cancel()
                rows = self._execute(connection, final_query, duckdb).fetchall()
            return rows
        finally:
            with self._lock:
                self._connection = None
            connection.close()

    def _execute(self, connection: Any, statement: str, duckdb: Any) -> Any:
        try:
            return connection.execute(statement)
        except duckdb.InterruptException:
            raise CancelledError("cancelled") from None
        except duckdb.Error as error:
            raise RunError(str(error)) from error

    def _run_cli(self, statements: list[str], final_query: str | None) -> list[Any]:
        with tempfile.TemporaryDirectory(prefix="iceberg_toolkit_") as folder:
            out_path = Path(folder) / "result.json"
            script = ";\n".join(statements) + ";\n"
            if final_query is not None:
                script += (
                    f"COPY ({final_query}) TO '{_sql_safe_path(out_path)}'"
                    " (FORMAT json, ARRAY true);\n"
                )
            script_path = Path(folder) / "job.sql"
            script_path.write_text(script, encoding="utf-8")
            self._check_cancel()
            process = subprocess.Popen(  # noqa: S603 # nosec B603 - fixed args, no shell
                [self.backend.cli_path, "-batch", "-init", os.devnull],
                stdin=script_path.open("r", encoding="utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            with self._lock:
                self._process = process
            try:
                _, errors = process.communicate()
            finally:
                with self._lock:
                    self._process = None
            self._check_cancel()
            if process.returncode != 0:
                raise RunError(errors.strip() or f"duckdb exited {process.returncode}")
            if final_query is None:
                return []
            with out_path.open(encoding="utf-8") as handle:
                rows = json.load(handle)
            return [tuple(row.values()) for row in rows]


def _sql_safe_path(path: Path) -> str:
    return str(path).replace("'", "''")
