from collections.abc import Iterator
from contextlib import contextmanager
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

from uyecat.app.progress import (
    NullProgressReporter,
)
from uyecat.domain.ports import (
    ProgressReporter,
)
from uyemanager.utils.console import (
    get_error_console,
)
from uyemanager.utils.output import (
    OutputFormat,
)
from uyemanager.utils.progress import (
    generate_progress_bar,
)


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

    @property
    def console(self) -> Console:
        return self._progress.console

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
        self._progress.update(self._task(), total=total)

    def advance(self, step: int = 1) -> None:
        self._progress.advance(self._task(), step)

    def _task(self) -> TaskID:
        # Some walks never learn their size; they still show a count, out of "?".
        if self._task_id is None:
            self._task_id = self._progress.add_task(self._label, total=None)
        return self._task_id


@contextmanager
def progress_for(fmt: OutputFormat, label: str) -> Iterator[ProgressReporter]:
    """Give a human a progress bar and a machine nothing at all.

    The bar is drawn on stderr, on the console that prints the warnings: Rich keeps a message
    above a live bar only when both go through the same console.
    """
    if fmt is OutputFormat.json:
        yield NullProgressReporter()
        return
    with RichProgressReporter(get_error_console(), label) as reporter:
        yield reporter
