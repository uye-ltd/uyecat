"""The links a Discogs or Bandcamp task records about what it saw."""

from collections.abc import Iterable

from uyecat.domain.bandcamp import (
    BandcampEntityType,
    BandcampItemType,
)
from uyecat.domain.discogs import (
    DiscogsEntityType,
    DiscogsTarget,
)
from uyecat.domain.models import (
    SourceEntityLink,
    TaskEntityRole,
)


def discogs_links(
    entity_type: DiscogsEntityType,
    ids: Iterable[int | None],
    role: TaskEntityRole = TaskEntityRole.discovered,
) -> list[SourceEntityLink]:
    """Discogs writes 0, or nothing, for a credit that points at no entity; those are left out."""
    return [SourceEntityLink(entity_type, entity_id, role) for entity_id in ids if entity_id]


def discogs_target(target_type: DiscogsTarget, target_id: int) -> list[SourceEntityLink]:
    return discogs_links(
        DiscogsEntityType(target_type.value), [target_id], role=TaskEntityRole.target
    )


def bandcamp_release(
    item_type: BandcampItemType, release_id: int, role: TaskEntityRole = TaskEntityRole.discovered
) -> SourceEntityLink:
    """Albums and tracks are separate id spaces, so the type of a release is part of its link."""
    return SourceEntityLink(BandcampEntityType(item_type.value), release_id, role)


def bandcamp_account(
    account_id: int, role: TaskEntityRole = TaskEntityRole.discovered
) -> SourceEntityLink:
    return SourceEntityLink(BandcampEntityType.account, account_id, role)
