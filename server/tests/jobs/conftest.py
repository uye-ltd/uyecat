import pytest

from tests.jobs.fakes import (
    DEFAULTS,
    Clock,
    FakeCatalogState,
    FakeJobDatabase,
)
from uyemanager.jobs.manage import (
    ManageJobsUseCase,
)
from uyemanager.jobs.work_queue import (
    WorkQueue,
)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def database() -> FakeJobDatabase:
    return FakeJobDatabase()


@pytest.fixture
def manage(database: FakeJobDatabase, clock: Clock) -> ManageJobsUseCase:
    return ManageJobsUseCase(database, defaults=DEFAULTS, clock=clock)


@pytest.fixture
def queue(database: FakeJobDatabase, clock: Clock) -> WorkQueue:
    return WorkQueue(database, "worker", defaults=DEFAULTS, clock=clock)


@pytest.fixture
def catalog() -> FakeCatalogState:
    return FakeCatalogState()
