import asyncio
import os
import signal
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import pytest
import typer

from tests.app.fakes import (
    FakeResetStash,
)
from uyecat.app.stop import (
    NO_LIMITS,
    RunLimits,
    StopController,
    StopReason,
)
from uyecat.domain.errors import (
    ArtistNotFoundError,
)
from uyecat_tests.fakes import (
    FakeTokenStore,
)
from uyemanager.cli import (
    runner as runner_module,
)
from uyemanager.core.container import (
    AppContext,
    AuthMode,
)
from uyemanager.core.settings import (
    Settings,
)
from uyemanager.utils.output import (
    OutputFormat,
)


class FakeContext:
    def __init__(self, obj: dict[str, object] | None) -> None:
        self.obj = obj


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        (None, OutputFormat.text),
        ({}, OutputFormat.text),
        ({"output_format": OutputFormat.json}, OutputFormat.json),
        ({"output_format": "json"}, OutputFormat.json),
    ],
)
def test_output_format_resolution(obj: dict[str, object] | None, expected: OutputFormat) -> None:
    assert runner_module.resolve_format(FakeContext(obj)) == expected  # type: ignore[arg-type]


@pytest.fixture
def patched_context(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    @asynccontextmanager
    async def fake(
        _: Settings,
        *,
        auth: AuthMode = AuthMode.app,  # noqa: ARG001
        scopes: Sequence[str] = (),  # noqa: ARG001
        limits: RunLimits = NO_LIMITS,
    ) -> AsyncIterator[AppContext]:
        yield AppContext(
            settings=settings,
            gateway=None,  # type: ignore[arg-type]
            library=None,  # type: ignore[arg-type]
            uow_factory=None,  # type: ignore[arg-type]
            token_store=FakeTokenStore(),
            user_tokens=None,  # type: ignore[arg-type]
            reset_stash=FakeResetStash(),
            stop=StopController(limits),
        )

    monkeypatch.setattr(runner_module, "app_context", fake)


@pytest.mark.usefixtures("patched_context")
def test_the_handler_result_is_returned(settings: Settings) -> None:
    async def handler(context: AppContext) -> str:
        return context.settings.api.base_url

    assert runner_module.run_with_context(handler, settings=settings) == settings.api.base_url


@pytest.mark.usefixtures("patched_context")
def test_domain_errors_become_exit_code_one(settings: Settings) -> None:
    async def handler(_: AppContext) -> None:
        raise ArtistNotFoundError("nope")

    with pytest.raises(typer.Exit) as excinfo:
        runner_module.run_with_context(handler, settings=settings)

    assert excinfo.value.exit_code == 1


@pytest.mark.usefixtures("patched_context")
def test_unexpected_errors_are_not_swallowed(settings: Settings) -> None:
    async def handler(_: AppContext) -> None:
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        runner_module.run_with_context(handler, settings=settings)


@pytest.mark.usefixtures("patched_context")
def test_an_interrupt_asks_the_run_to_stop_rather_than_killing_it(settings: Settings) -> None:
    """Ctrl-C has to become a request, or the task row is left saying `running` forever."""
    seen: list[StopReason | None] = []

    async def handler(context: AppContext) -> None:
        os.kill(os.getpid(), signal.SIGINT)
        # The loop delivers signals through its self-pipe, so give it a few turns.
        for _ in range(100):
            if context.stop.check() is not None:
                break
            await asyncio.sleep(0.01)
        seen.append(context.stop.check())

    runner_module.run_with_context(handler, settings=settings)

    assert seen == [StopReason.interrupted]


@pytest.mark.usefixtures("patched_context")
def test_the_handlers_are_removed_afterwards(settings: Settings) -> None:
    async def handler(_: AppContext) -> None:
        return

    runner_module.run_with_context(handler, settings=settings)

    # A second signal after the run must behave normally rather than hit a dead callback.
    with pytest.raises(KeyboardInterrupt):
        signal.raise_signal(signal.SIGINT)


@pytest.mark.usefixtures("patched_context")
def test_a_budget_reaches_the_controller(settings: Settings) -> None:
    async def handler(context: AppContext) -> StopReason | None:
        context.stop.note_unit()
        return context.stop.check()

    result = runner_module.run_with_context(
        handler, settings=settings, limits=RunLimits(max_units=1)
    )

    assert result is StopReason.budget
