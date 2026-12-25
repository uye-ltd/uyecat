import typer

from uyemanager.core.settings import (
    parse_album_groups,
)


def release_groups_cb(value: str | None) -> str | None:
    """Refuse an unknown release group as a usage error, before anything else is done."""
    if value:
        try:
            parse_album_groups(value)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
    return value
