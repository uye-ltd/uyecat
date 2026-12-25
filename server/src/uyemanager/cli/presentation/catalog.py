"""Presentation of the catalog: counters, keys and links.

Stored Discogs data is not for display. What a report says about a Discogs entity is its id and
the address of its page, and nothing here may look further.
"""

import shlex

from rich.table import Table

from uyemanager.app.build_catalog import (
    CatalogBuildReport,
)
from uyemanager.app.decide import (
    DecisionReport,
    ReviewReport,
    ReviewSide,
)
from uyemanager.domain.catalog import (
    Decision,
    DecisionChange,
)
from uyemanager.domain.source_keys import (
    format_source_key,
)
from uyemanager.utils.console import (
    get_console,
)

console = get_console()

_BUILD_HINT = "Run `catalog build` to apply it."


def render_build(report: CatalogBuildReport) -> None:
    if report.skipped:
        since = f" of {report.built_at:%Y-%m-%d %H:%M %Z}" if report.built_at else ""
        _line(f"Nothing has changed since the build{since}. Use --force to build anyway.")
        return
    table = Table(title="catalog build", show_header=False)
    if report.task_id:
        table.add_row("task", str(report.task_id))
    for key, value in report.counters.items():
        table.add_row(key, str(value))
    console.print(table)


def _line(text: str) -> None:
    """Print as is: names may hold brackets, and commands and links must not be wrapped."""
    console.print(text, markup=False, emoji=False, highlight=False, soft_wrap=True)


def render_review(report: ReviewReport) -> None:
    if not report.items:
        _line("Nothing to review. `catalog build` looks for new matches.")
        return
    for item in report.items:
        pair = item.pair
        keys = " ".join(shlex.quote(format_source_key(key)) for key in (pair.first, pair.second))
        _line(f"{pair.kind.value}: matched by {pair.method.value}, confidence {pair.confidence}")
        _line(f"  {_describe(item.first)}")
        _line(f"  {_describe(item.second)}")
        _line(f"  same:      uyecat catalog link {pair.kind.value} {keys}")
        _line(f"  different: uyecat catalog reject {pair.kind.value} {keys}")
        _line("")
    _line(f"{len(report.items)} of {report.total} undecided pairs shown.")


def _describe(side: ReviewSide) -> str:
    parts = [format_source_key(side.key)]
    if side.info:
        by = f" by {side.info.artists}" if side.info.artists else ""
        year = f" ({side.info.year})" if side.info.year else ""
        parts.append(f"{side.info.name}{by}{year}")
    if side.url:
        parts.append(side.url)
    return "  ".join(parts)


def render_decision(report: DecisionReport) -> None:
    pair = f"{format_source_key(report.first)} and {format_source_key(report.second)}"
    if report.change is DecisionChange.absent:
        _line(f"There is no decision on {report.kind.value} {pair}.")
        return
    if report.change is DecisionChange.removed:
        _line(f"Forgot the decision on {report.kind.value} {pair}. {_BUILD_HINT}")
        return
    verdict = "the same" if report.decision is Decision.confirm else "different"
    done = {
        DecisionChange.recorded: "Recorded",
        DecisionChange.changed: "Changed the decision",
        DecisionChange.unchanged: "Already recorded",
    }[report.change]
    _line(f"{done}: {report.kind.value} {pair} are {verdict}. {_BUILD_HINT}")
