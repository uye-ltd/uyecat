"""How a run that stopped early is shown, and how to go on from there."""

from uuid import UUID

from rich.table import Table

from uyecat.app.stop import StopReason

RERUN = "re-run the same command to continue"
FROM_THE_START = "what was read is stored, but a new run starts from the beginning"


def resume(task_id: UUID) -> str:
    return f"continue with `uyecat task resume {task_id}`"


def add_stop_row(table: Table, reason: StopReason | None, how_to_continue: str) -> None:
    if reason is not None:
        table.add_row(
            "stopped", f"[warning]{reason.value} — {reason.hint}; {how_to_continue}[/warning]"
        )
