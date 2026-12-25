"""How a run that stopped early is shown, and how to go on from there."""

from uuid import UUID

from rich.table import Table

from uyecat.app.stop import (
    StopReason,
)

RERUN = "re-run the same command to continue"
STARTS_OVER = "a new run starts from the beginning"
FROM_THE_START = f"what was read is stored, but {STARTS_OVER}"


def resume(task_id: UUID) -> str:
    return f"continue with `uyecat task resume {task_id}`"


def add_stop_row(
    table: Table, reason: StopReason | None, how_to_continue: str, *, hint: str | None = None
) -> None:
    """*hint* replaces the reason's own words where they would not fit the source."""
    if reason is not None:
        table.add_row(
            "stopped",
            f"[warning]{reason.value} — {hint or reason.hint}; {how_to_continue}[/warning]",
        )
