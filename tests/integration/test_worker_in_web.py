"""WORKER_IN_WEB runs the background jobs inside the web process, for hosts with no worker."""

import asyncio

import httpx
from pydantic import SecretStr

from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import eval_settings


async def test_jobs_run_with_the_app_and_stop_with_it(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(
        eval_settings(settings, committed_url, enabled=False).model_copy(
            update={"worker_in_web": True, "tms_api_key": SecretStr("in-web-key")}
        ),
        # The NDR poller really calls the TMS: keep it on the fake one.
        tms_transport=httpx.ASGITransport(app=FakeTms(0).app),
    )
    async with client_for(app) as client:
        await asyncio.sleep(0.2)
        jobs: list[asyncio.Task[None]] = app.state.background_jobs
        # The outbox, reminders and NDR polling, all still running.
        assert len(jobs) == 3
        assert sorted(job.get_name() for job in jobs) == ["ndr_poller", "outbox", "reminders"]
        assert not any(job.done() for job in jobs)
        assert (await client.get("/healthz")).status_code == 200
    assert all(job.cancelled() for job in jobs)


async def test_without_a_tms_key_there_is_no_polling(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(
        eval_settings(settings, committed_url, enabled=False).model_copy(
            update={"worker_in_web": True, "tms_api_key": None}
        )
    )
    async with client_for(app):
        assert len(app.state.background_jobs) == 2


async def test_off_by_default(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(eval_settings(settings, committed_url, enabled=False))
    async with client_for(app):
        assert app.state.background_jobs == []
