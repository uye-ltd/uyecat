"""Tags, notes, favourites and hiding: what the user says about entries of the catalog."""

from uyemanager.domain.browse import (
    EntryNotFoundError,
)
from uyemanager.domain.curation import (
    CurationKind,
    OwnChange,
    OwnData,
    OwnSummary,
    tag_text,
)
from uyemanager.domain.curation_ports import (
    CurationUnitOfWorkFactory,
)


class CurationUseCase:
    def __init__(self, uow_factory: CurationUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def show(self, kind: CurationKind, entry_id: int) -> OwnData:
        async with self._uow_factory() as uow:
            return _found(await uow.curation.show(kind, entry_id), kind, entry_id)

    async def change(self, kind: CurationKind, entry_id: int, change: OwnChange) -> OwnData:
        async with self._uow_factory() as uow:
            data = _found(await uow.curation.change(kind, entry_id, change), kind, entry_id)
            await uow.commit()
        return data

    async def add_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData:
        """Tag an entry.

        Raises:
            InvalidTagError: the text cannot be a tag.
        """
        tag = tag_text(tag)
        async with self._uow_factory() as uow:
            data = _found(await uow.curation.add_tag(kind, entry_id, tag), kind, entry_id)
            await uow.commit()
        return data

    async def remove_tag(self, kind: CurationKind, entry_id: int, tag: str) -> OwnData:
        async with self._uow_factory() as uow:
            data = _found(await uow.curation.remove_tag(kind, entry_id, tag), kind, entry_id)
            await uow.commit()
        return data

    async def summary(self) -> OwnSummary:
        async with self._uow_factory() as uow:
            return await uow.curation.summary()


def _found(data: OwnData | None, kind: CurationKind, entry_id: int) -> OwnData:
    if data is None:
        name = "release" if kind is CurationKind.group else kind.value
        raise EntryNotFoundError(f"the catalog has no {name} {entry_id}")
    return data
