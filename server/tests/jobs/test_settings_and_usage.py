"""Scan settings, the daily ceiling, and how long a run takes."""

from datetime import datetime, timedelta

import pytest

from tests.jobs.fakes import (
    NOW,
)
from uyecat.domain.models import (
    TaskSource,
)
from uyemanager.jobs.preview import (
    duration,
    source_of_link,
)
from uyemanager.jobs.settings import (
    InvalidSettingError,
    ScanSettings,
    change_settings,
    read_settings,
)
from uyemanager.jobs.usage import (
    allowance,
    hour_of,
)

HOUR = timedelta(hours=1)
THIS_HOUR = hour_of(NOW)


def test_what_is_stored_wins_over_the_defaults_and_what_does_not_fit_is_dropped() -> None:
    stored = {"spotify_daily_ceiling": None, "slice_requests": 0, "gone": 1, "stale_after_days": 7}

    settings = read_settings(stored)

    assert settings == ScanSettings(spotify_daily_ceiling=None, stale_after_days=7)
    assert settings.daily_ceiling(TaskSource.spotify) is None
    assert ScanSettings().daily_ceiling(TaskSource.spotify) == 3000
    assert ScanSettings().daily_ceiling(TaskSource.discogs) is None


def test_a_change_names_what_is_wrong_with_it() -> None:
    changed = change_settings(ScanSettings(slice_requests=9), {"bandcamp_daily_ceiling": 5})
    assert changed == ScanSettings(slice_requests=9, bandcamp_daily_ceiling=5)
    with pytest.raises(InvalidSettingError, match="no such setting: speed"):
        change_settings(ScanSettings(), {"speed": 1})
    with pytest.raises(InvalidSettingError, match=r"slice_requests: .*greater"):
        change_settings(ScanSettings(), {"slice_requests": 0})


@pytest.mark.parametrize(
    ("spent", "left", "frees_at"),
    [
        ({}, 100, None),
        ({THIS_HOUR: 80}, 20, None),
        ({THIS_HOUR: 81}, 19, THIS_HOUR + 25 * HOUR),
        # The hour that is only partly in the window still counts; the one before does not.
        ({THIS_HOUR - 24 * HOUR: 90, THIS_HOUR - 25 * HOUR: 900}, 10, THIS_HOUR + HOUR),
        # A few requests leaving the window are not worth going on for.
        (
            {THIS_HOUR - 5 * HOUR: 3, THIS_HOUR - 4 * HOUR: 50, THIS_HOUR: 60},
            0,
            THIS_HOUR + 21 * HOUR,
        ),
    ],
)
def test_the_ceiling_counts_the_last_day(
    spent: dict[datetime, int], left: int, frees_at: datetime | None
) -> None:
    result = allowance(100, spent, NOW, needed=20)

    assert (result.left, result.frees_at) == (left, frees_at)
    if frees_at:
        assert allowance(100, spent, frees_at - timedelta(seconds=1), needed=20).frees_at
        assert allowance(100, spent, frees_at, needed=20).frees_at is None


def test_a_ceiling_below_a_slice_still_lets_work_be_done() -> None:
    assert allowance(5, {}, NOW, needed=20).frees_at is None
    assert allowance(5, {THIS_HOUR: 1}, NOW, needed=20).frees_at == THIS_HOUR + 25 * HOUR
    assert allowance(None, {THIS_HOUR: 10**6}, NOW, needed=20).frees_at is None


def test_a_run_waits_for_the_ceiling_day_after_day() -> None:
    day = 86400
    assert duration(0, 2, 100) == 0
    assert duration(100, 2, None) == 50
    assert duration(100, 2, 100) == 50
    assert duration(250, 2, 100) == 2 * day + 25


@pytest.mark.parametrize(
    ("text", "source"),
    [
        ("Burial", None),
        ("spotify:artist:x", TaskSource.spotify),
        ("open.spotify.com/artist/x", TaskSource.spotify),
        ("https://www.discogs.com/artist/42-Burial", TaskSource.discogs),
        ("https://burial.bandcamp.com/", TaskSource.bandcamp),
        ("https://music.example.org/album/x", TaskSource.bandcamp),
    ],
)
def test_a_link_belongs_to_a_source(text: str, source: TaskSource | None) -> None:
    assert source_of_link(text) is source
