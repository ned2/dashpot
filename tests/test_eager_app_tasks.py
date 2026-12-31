"""Check that every app the suite runs starts its tasks eagerly, as ``dashpot`` does."""

from __future__ import annotations

import asyncio

import pytest
from textual.app import App


class LoadingApp(App[None]):
    """An app that notes how the event loop starts tasks while it loads."""

    task_factory: object = None

    def on_load(self) -> None:
        self.task_factory = asyncio.get_running_loop().get_task_factory()


@pytest.mark.asyncio
async def test_run_test_starts_tasks_eagerly_and_then_restores_the_loop() -> None:
    loop = asyncio.get_running_loop()
    before = loop.get_task_factory()
    app = LoadingApp()

    async with app.run_test():
        pass

    assert app.task_factory is asyncio.eager_task_factory
    assert loop.get_task_factory() is before
