"""The Rich adapter behind the progress port."""

from rich.console import Console

from uyemanager.cli.progress import (
    RichProgressReporter,
)


def shown(reporter: RichProgressReporter, console: Console) -> str:
    with console.capture() as captured:
        console.print(reporter._progress.get_renderable())
    return captured.get()


def test_progress_is_shown_without_a_known_total() -> None:
    """A library sweep cannot say how much there is, but it can say how far it got."""
    console = Console(width=80)
    reporter = RichProgressReporter(console, "Items")

    reporter.advance(3)
    reporter.advance(2)

    assert "5/?" in shown(reporter, console)


def test_a_total_given_later_is_taken() -> None:
    console = Console(width=80)
    reporter = RichProgressReporter(console, "Items")

    reporter.advance(3)
    reporter.set_total(10)

    assert "3/10" in shown(reporter, console)
