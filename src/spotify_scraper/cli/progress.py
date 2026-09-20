from types import TracebackType
from typing import Self

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)

from spotify_scraper.utils.progress import generate_progress_bar


class RichProgressReporter:
    """Adapts a Rich progress bar to the application's ``ProgressReporter`` port."""

    def __init__(self, console: Console, label: str) -> None:
        self._label = label
        self._progress: Progress = generate_progress_bar(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
            transient=True,
        )
        self._task_id: TaskID | None = None

    def __enter__(self) -> Self:
        self._progress.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._progress.stop()

    def set_total(self, total: int) -> None:
        if self._task_id is None:
            self._task_id = self._progress.add_task(self._label, total=total)
        else:
            self._progress.update(self._task_id, total=total)

    def advance(self, step: int = 1) -> None:
        if self._task_id is not None:
            self._progress.advance(self._task_id, step)
