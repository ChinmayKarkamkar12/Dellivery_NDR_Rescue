"""Background jobs in the web process restart after a crash instead of dying quietly."""

import asyncio

import pytest

from app import main


async def test_a_crashed_job_is_restarted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "RESTART_AFTER_S", 0)
    starts = 0
    running = asyncio.Event()

    async def job() -> None:
        nonlocal starts
        starts += 1
        if starts < 3:
            raise ValueError("boom")
        running.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(main.keep_running("job", job))
    await asyncio.wait_for(running.wait(), timeout=2)
    assert starts == 3
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_job_that_returns_is_started_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "RESTART_AFTER_S", 0)
    starts = 0
    again = asyncio.Event()

    async def job() -> None:
        nonlocal starts
        starts += 1
        if starts == 2:
            again.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(main.keep_running("job", job))
    await asyncio.wait_for(again.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
