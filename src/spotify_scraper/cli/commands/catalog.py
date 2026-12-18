from typer import Context, Typer

from spotify_scraper.app.build_catalog import BuildCatalogUseCase, CatalogBuildReport
from spotify_scraper.cli.presentation.catalog import render_build
from spotify_scraper.cli.runner import resolve_format, run_with_catalog
from spotify_scraper.core.container import CatalogContext
from spotify_scraper.utils.output import render_output

app = Typer(help="Link the same artists, labels and releases across sources. Works offline.")


@app.command("build")
def build(ctx: Context) -> None:
    """Rebuild the unified catalog from what is already stored.

    Safe to repeat: unchanged data gives the same catalog with the same ids. If it fails or is
    interrupted, the previous catalog stays as it was.
    """
    fmt = resolve_format(ctx)

    async def handler(context: CatalogContext) -> CatalogBuildReport:
        return await BuildCatalogUseCase(context.uow_factory, stop=context.stop).execute()

    report = run_with_catalog(handler)
    render_output(report.as_dict(), fmt, text_render=lambda: render_build(report))
