"""What `task show` and `task list` print of a stored task."""

import pytest

from uyecat.domain.models import (
    TaskKind,
    TaskSource,
    TaskSummary,
)
from uyecat_tests.factories import (
    make_task,
)
from uyemanager.cli.presentation.show import (
    render_task,
    task_payload,
)


def test_the_stored_search_results_are_shown_as_a_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    hits = [{"id": 20, "name": "Found Release"}, {"id": 30, "name": "Found Track"}]
    task = make_task(
        source=TaskSource.bandcamp, kind=TaskKind.artist, params={"artist_releases": hits}
    )

    assert task_payload(task)["params"] == {"artist_releases": 2}
    render_task(TaskSummary(task=task, entity_counts={}))

    text = capsys.readouterr().out
    assert "param.artist_releases" in text
    assert "Found" not in text
    assert task.params == {"artist_releases": hits}
