"""Cooperative stopping: who wins, and when a budget bites."""

from dataclasses import dataclass

from spotify_scraper.application.stop import RunLimits, StopController, StopReason


@dataclass
class FakeMeter:
    request_count: int = 0


def test_nothing_to_report_by_default() -> None:
    assert StopController().check() is None


def test_a_request_is_remembered() -> None:
    stop = StopController()

    stop.request(StopReason.interrupted)

    assert stop.check() is StopReason.interrupted


def test_the_first_reason_wins() -> None:
    """The one that actually applies; a later cause is only a consequence of stopping."""
    stop = StopController()

    stop.request(StopReason.quota)
    stop.request(StopReason.interrupted)

    assert stop.check() is StopReason.quota


def test_a_unit_budget_bites_once_it_is_reached() -> None:
    stop = StopController(RunLimits(max_units=2))

    stop.note_unit()
    assert stop.check() is None
    stop.note_unit()

    assert stop.check() is StopReason.budget


def test_a_request_budget_reads_the_meter() -> None:
    meter = FakeMeter()
    stop = StopController(RunLimits(max_requests=10), meter=meter)

    meter.request_count = 9
    assert stop.check() is None
    meter.request_count = 10

    assert stop.check() is StopReason.budget


def test_a_request_budget_without_a_meter_never_bites() -> None:
    stop = StopController(RunLimits(max_requests=1))

    assert stop.check() is None


def test_an_explicit_request_outranks_a_budget() -> None:
    stop = StopController(RunLimits(max_units=1))

    stop.request(StopReason.interrupted)
    stop.note_unit()

    assert stop.check() is StopReason.interrupted


def test_limits_know_when_they_are_empty() -> None:
    assert RunLimits().empty
    assert not RunLimits(max_units=1).empty
    assert not RunLimits(max_requests=1).empty


def test_counters_are_readable() -> None:
    meter = FakeMeter(request_count=7)
    stop = StopController(meter=meter)

    stop.note_unit(3)

    assert stop.units == 3
    assert stop.requests == 7


def test_every_reason_offers_a_way_forward() -> None:
    assert all(reason.hint for reason in StopReason)
