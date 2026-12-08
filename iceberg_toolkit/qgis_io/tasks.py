"""Run work on QGIS's task manager without the classic crashes.

The pattern follows qgis_plugin_gpq_downloader's manager.py, rewritten
from its description: hold a Python reference to every running task (the
task manager does not), and connect anything that touches widgets with a
queued connection.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable


def make_task(description: str, work: Callable[[], Any]) -> Any:
    """A QgsTask that runs ``work()`` and reports through its signals.

    The returned task has ``result`` (the return value of ``work``) and
    ``error`` (the exception it raised, or None) once finished.
    """
    from qgis.core import QgsTask

    class _Task(QgsTask):
        def __init__(self) -> None:
            super().__init__(description, QgsTask.Flag.CanCancel)
            self.result: Any = None
            self.error: BaseException | None = None
            self.on_cancel: Callable[[], None] | None = None

        def run(self) -> bool:
            try:
                self.result = work()
            except BaseException as error:  # noqa: BLE001 - carried to finished()
                self.error = error
                return False
            return True

        def cancel(self) -> None:
            if self.on_cancel is not None:
                self.on_cancel()
            super().cancel()

    return _Task()


_RUNNING: set[Any] = set()


def submit(task: Any, done: Callable[[Any], None]) -> None:
    """Start ``task`` and call ``done(task)`` on the main thread when it ends.

    Holds a reference to the task until then; losing that reference
    mid-run is the classic QgsTask crash.
    """
    from qgis.core import QgsApplication

    _RUNNING.add(task)

    def _finished() -> None:
        _RUNNING.discard(task)
        done(task)

    task.taskCompleted.connect(_finished)
    task.taskTerminated.connect(_finished)
    QgsApplication.taskManager().addTask(task)
