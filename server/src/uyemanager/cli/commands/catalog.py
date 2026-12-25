from typing import Annotated

from typer import Argument, Context, Option, Typer

from uyemanager.app.build_catalog import (
    BuildCatalogUseCase,
    CatalogBuildReport,
)
from uyemanager.app.decide import (
    DecideMatchUseCase,
    DecisionReport,
    ReviewMatchesUseCase,
)
from uyemanager.cli.presentation.catalog import (
    render_build,
    render_decision,
    render_review,
)
from uyemanager.cli.runner import (
    resolve_format,
    run_with_catalog,
)
from uyemanager.core.container import (
    CatalogContext,
)
from uyemanager.domain.catalog import (
    CatalogKind,
    Decision,
)
from uyemanager.utils.output import (
    render_output,
)

app = Typer(help="Link the same artists, labels and releases across sources. Works offline.")

KindArgument = Annotated[CatalogKind, Argument(help="What the two keys are.")]
KeyArgument = Annotated[
    str,
    Argument(
        metavar="SOURCE:KEY",
        help="As `catalog review` prints it, e.g. discogs:77. Quote a key with spaces.",
    ),
]


@app.command("build")
def build(
    ctx: Context,
    force: Annotated[
        bool, Option("--force", help="Build even if nothing has changed since the last build.")
    ] = False,
) -> None:
    """Bring the unified catalog in line with what is already stored.

    Safe to repeat: without new data or decisions there is nothing to do, and it says so. The
    catalog can be read meanwhile. If the build fails or is interrupted, it stays as it was.
    """
    fmt = resolve_format(ctx)

    async def handler(context: CatalogContext) -> CatalogBuildReport:
        use_case = BuildCatalogUseCase(context.uow_factory, stop=context.stop)
        return await use_case.execute(force=force)

    report = run_with_catalog(handler)
    render_output(report.as_dict(), fmt, text_render=lambda: render_build(report))


@app.command("review")
def review(
    ctx: Context,
    kind: Annotated[CatalogKind | None, Option("--kind", help="Only pairs of this kind.")] = None,
    limit: Annotated[int, Option("--limit", min=1, help="Show at most this many pairs.")] = 20,
) -> None:
    """List matches the last build suggested but did not make, the most likely first.

    Pairs you have decided on are left out. Of Discogs only the id and a link are shown.
    """
    report = run_with_catalog(
        lambda context: ReviewMatchesUseCase(context.uow_factory).execute(kind, limit)
    )
    render_output(report.as_dict(), resolve_format(ctx), text_render=lambda: render_review(report))


@app.command("link")
def link(ctx: Context, kind: KindArgument, first: KeyArgument, second: KeyArgument) -> None:
    """Say that two source entities are the same. `catalog build` applies it."""
    _decide(ctx, kind, first, second, Decision.confirm)


@app.command("reject")
def reject(ctx: Context, kind: KindArgument, first: KeyArgument, second: KeyArgument) -> None:
    """Say that two source entities are different. `catalog build` applies it."""
    _decide(ctx, kind, first, second, Decision.reject)


@app.command("undecide")
def undecide(ctx: Context, kind: KindArgument, first: KeyArgument, second: KeyArgument) -> None:
    """Forget what `link` or `reject` said about a pair. `catalog build` applies it."""
    _finish(
        ctx,
        run_with_catalog(
            lambda context: DecideMatchUseCase(context.uow_factory).undecide(kind, first, second)
        ),
    )


def _decide(ctx: Context, kind: CatalogKind, first: str, second: str, decision: Decision) -> None:
    _finish(
        ctx,
        run_with_catalog(
            lambda context: DecideMatchUseCase(context.uow_factory).decide(
                kind, first, second, decision
            )
        ),
    )


def _finish(ctx: Context, report: DecisionReport) -> None:
    render_output(
        report.as_dict(), resolve_format(ctx), text_render=lambda: render_decision(report)
    )
