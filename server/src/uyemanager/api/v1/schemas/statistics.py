"""How much is stored."""

from typing import Self

from pydantic import BaseModel, Field

from uyemanager.api.v1.schemas.browse import (
    Read,
)
from uyemanager.api.v1.schemas.common import (
    SourceName,
)
from uyemanager.api.v1.schemas.status import (
    BuildOut,
)
from uyemanager.domain.browse import (
    Statistics,
)
from uyemanager.domain.catalog import (
    CatalogKind,
)
from uyemanager.jobs.build_queue import (
    BuildOverview,
)


class TableOut(Read):
    schema_name: str = Field(validation_alias="schema", serialization_alias="schema")
    name: str
    rows: int | None = Field(description="An estimate of the database; null before it has one")
    bytes: int = Field(description="With indexes")


class SchemaOut(BaseModel):
    name: str
    rows: int = Field(description="Estimated")
    bytes: int


class EntriesOut(Read):
    """What the catalog lists, exact. A release is an album as a work, whatever its editions."""

    artists: int
    labels: int
    releases: int
    tracks: int


class GrowthOut(Read):
    last_7_days: int
    last_30_days: int


class StatisticsOut(BaseModel):
    database_bytes: int
    entries: EntriesOut
    schemas: list[SchemaOut] = Field(description="One per source, the catalog and the queue")
    tables: list[TableOut]
    records: dict[CatalogKind, dict[SourceName, int]] = Field(
        description="Source records in the catalog by kind and source, exact"
    )
    added: dict[CatalogKind, GrowthOut] = Field(
        description="Entries first seen lately; tracks do not keep that"
    )
    build: BuildOut

    @classmethod
    def of(cls, stats: Statistics, build: BuildOverview) -> Self:
        schemas: dict[str, SchemaOut] = {}
        for table in stats.tables:
            schema = schemas.setdefault(table.schema, SchemaOut(name=table.schema, rows=0, bytes=0))
            schema.rows += table.rows or 0
            schema.bytes += table.bytes
        return cls(
            database_bytes=stats.database_bytes,
            entries=EntriesOut.model_validate(stats.entries),
            schemas=list(schemas.values()),
            tables=[TableOut.model_validate(table) for table in stats.tables],
            records={
                kind: {SourceName(source.value): count for source, count in found.items()}
                for kind, found in stats.records.items()
            },
            added={kind: GrowthOut.model_validate(g) for kind, g in stats.added.items()},
            build=BuildOut.of(build),
        )
