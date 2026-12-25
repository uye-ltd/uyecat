"""Construct repositories sharing one session and identity map."""

from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from uyecat.infra.db.identity import IdentityResolver
from uyecat.infra.db.payloads_repository import SqlAlchemyRawPayloadRepository
from uyecat.infra.db.provenance_repository import SqlAlchemyProvenanceRepository
from uyecat.infra.db.queries_repository import SqlAlchemyCatalogQueries
from uyecat.infra.db.quotas_repository import SqlAlchemyQuotaRepository
from uyecat.infra.db.repositories import SqlAlchemyCatalogRepository
from uyecat.infra.db.tasks_repository import SqlAlchemyTaskRepository


class SqlAlchemyRepositories:
    def __init__(
        self, session: AsyncSession, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        identity = IdentityResolver(session)
        self.catalog = SqlAlchemyCatalogRepository(session, clock=clock, identity=identity)
        self.tasks = SqlAlchemyTaskRepository(session, clock=clock)
        self.provenance = SqlAlchemyProvenanceRepository(session, clock=clock, identity=identity)
        self.payloads = SqlAlchemyRawPayloadRepository(session, clock=clock, identity=identity)
        self.quotas = SqlAlchemyQuotaRepository(session, clock=clock, identity=identity)
        self.queries = SqlAlchemyCatalogQueries(session, clock=clock, identity=identity)
