import pytest

from spotify_scraper.infrastructure.spotify.ratelimit import AsyncTokenBucket


class FakeClock:
    """Virtual time: sleeping advances the clock instead of blocking the test."""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def test_initial_capacity_is_served_without_waiting(clock: FakeClock) -> None:
    bucket = AsyncTokenBucket(4, time_source=clock.time, sleep=clock.sleep)
    for _ in range(4):
        await bucket.acquire()
    assert clock.slept == []


async def test_exhausted_bucket_waits_for_the_refill(clock: FakeClock) -> None:
    bucket = AsyncTokenBucket(2, capacity=1, time_source=clock.time, sleep=clock.sleep)
    await bucket.acquire()
    await bucket.acquire()
    assert clock.slept == [pytest.approx(0.5)]


async def test_elapsed_time_refills_the_bucket(clock: FakeClock) -> None:
    bucket = AsyncTokenBucket(10, capacity=1, time_source=clock.time, sleep=clock.sleep)
    await bucket.acquire()
    clock.now += 1.0
    await bucket.acquire()
    assert clock.slept == []


async def test_capacity_is_never_exceeded_by_idling(clock: FakeClock) -> None:
    bucket = AsyncTokenBucket(5, capacity=2, time_source=clock.time, sleep=clock.sleep)
    clock.now += 100.0
    await bucket.acquire()
    await bucket.acquire()
    await bucket.acquire()
    assert clock.slept == [pytest.approx(0.2)]


def test_non_positive_rate_is_rejected() -> None:
    with pytest.raises(ValueError, match="rate must be positive"):
        AsyncTokenBucket(0)


async def test_request_larger_than_capacity_is_rejected(clock: FakeClock) -> None:
    bucket = AsyncTokenBucket(1, capacity=1, time_source=clock.time, sleep=clock.sleep)
    with pytest.raises(ValueError, match="capacity"):
        await bucket.acquire(2)
