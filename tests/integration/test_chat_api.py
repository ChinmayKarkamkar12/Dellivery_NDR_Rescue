"""The customer chat API end to end: real Postgres and Redis, the fake TMS, rules only."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from app.agent.lock import ConversationLock
from app.api import chat as chat_api
from app.core.settings import Settings
from app.main import create_app
from tests.conftest import ClientFactory
from tests.fake_tms import FakeTms
from tests.integration.test_eval_hooks import NOW, eval_settings

TOKEN = "t" * 40


class Chat:
    def __init__(self, client: httpx.AsyncClient, tms: FakeTms) -> None:
        self.client = client
        self.tms = tms

    async def demo(self, reason: str = "CUSTOMER_NOT_REACHABLE", language: str = "en") -> str:
        response = await self.client.post(
            "/api/chat/demo", json={"reason_code": reason, "language": language}
        )
        assert response.status_code == 200, response.text
        token: str = response.json()["token"]
        return token

    async def view(self, token: str, **params: Any) -> dict[str, Any]:
        response = await self.client.get(f"/api/chat/{token}", params=params)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    async def say(self, token: str, text: str, **params: Any) -> dict[str, Any]:
        response = await self.client.post(
            f"/api/chat/{token}/messages", json={"text": text}, params=params
        )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body


def chat_settings(settings: Settings, db_url: str, demo: bool = True) -> Settings:
    return eval_settings(settings, db_url, enabled=False).model_copy(
        update={
            "demo_chat_enabled": demo,
            "tms_api_key": SecretStr(f"demo-key-{uuid.uuid4().hex}"),
            "admin_token": SecretStr(TOKEN),
        }
    )


@pytest.fixture
async def chat(
    settings: Settings,
    committed_url: str,
    client_for: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Chat]:
    # Each test counts its own demo chats; the counter lives in the shared Redis.
    monkeypatch.setattr(chat_api, "DEMO_COUNTER", f"demo-chats-{uuid.uuid4().hex}")
    tms = FakeTms(0, now=lambda: NOW)
    app = create_app(
        chat_settings(settings, committed_url),
        tms_transport=httpx.ASGITransport(app=tms.app),
        now=lambda: NOW,
    )
    async with client_for(app) as client:
        yield Chat(client, tms)


async def test_a_demo_chat_from_opener_to_a_booked_delivery(chat: Chat) -> None:
    token = await chat.demo()
    opened = await chat.view(token)
    assert opened["state"] == "OPENED" and opened["language"] == "en"
    assert [m["sender"] for m in opened["messages"]] == ["bot"]
    assert opened["messages"][0]["text"].startswith("Hi, this is Dellivery")
    assert opened["typing"] is False and opened["confirm"] is None
    chips = [chip["label"] for chip in opened["quick_replies"]]
    assert chips == ["Tomorrow 9–1", "Tomorrow 5–9", "Return it"]  # noqa: RUF001

    last = opened["messages"][-1]["id"]
    read_back = await chat.say(token, opened["quick_replies"][1]["text"], after=last)
    assert [m["sender"] for m in read_back["messages"]] == ["customer", "bot"]
    assert read_back["state"] == "CONFIRMING"
    card = read_back["confirm"]
    assert card["action"] == "reattempt" and card["slot"].startswith("evening")
    assert card["day"].startswith("tomorrow")
    assert [chip["text"] for chip in read_back["quick_replies"]] == ["yes", "no"]

    done = await chat.say(token, "yes", after=read_back["messages"][-1]["id"])
    assert done["state"] == "RESOLVED"
    assert done["messages"][-1]["text"].startswith("Booked")
    assert done["quick_replies"] == [] and done["confirm"] is None
    assert len(chat.tms.writes) == 1
    everything = await chat.view(token)
    assert len(everything["messages"]) == 5
    ids = [m["id"] for m in everything["messages"]]
    assert ids == sorted(ids)


async def test_chips_follow_the_language_asked_for(chat: Chat) -> None:
    token = await chat.demo("FUTURE_DELIVERY_REQUESTED", "ta")
    tamil = await chat.view(token)
    assert tamil["language"] == "ta"
    assert tamil["quick_replies"][0]["text"] == "நாளை காலை"
    hindi = await chat.view(token, lang="hi")
    assert hindi["quick_replies"][0]["text"] == "कल सुबह"


async def test_after_returns_only_newer_messages(chat: Chat) -> None:
    token = await chat.demo()
    first = (await chat.view(token))["messages"][0]["id"]
    assert (await chat.view(token, after=first))["messages"] == []


async def test_stop_ends_the_chat(chat: Chat) -> None:
    token = await chat.demo()
    ended = await chat.say(token, "STOP")
    assert ended["state"] == "OPTED_OUT" and ended["ended"] is True
    assert ended["quick_replies"] == []


@pytest.mark.parametrize("token", ["AWB0001", "not-a-token", "a.b"])
async def test_awbs_and_forged_tokens_open_nothing(chat: Chat, token: str) -> None:
    for response in (
        await chat.client.get(f"/api/chat/{token}"),
        await chat.client.post(f"/api/chat/{token}/messages", json={"text": "hi"}),
        await chat.client.get(f"/api/chat/{token}/stream"),
    ):
        assert response.status_code == 404


async def test_a_valid_token_for_a_missing_conversation_is_404(chat: Chat) -> None:
    link = await chat.client.get(
        f"/api/conversations/{uuid.uuid4()}/chat-link",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    token = link.json()["path"].removeprefix("/chat/")
    assert (await chat.client.get(f"/api/chat/{token}")).status_code == 404


async def test_the_ops_link_opens_the_same_chat(chat: Chat) -> None:
    token = await chat.demo()
    awb = (await chat.view(token))["awb"]
    admin = {"Authorization": f"Bearer {TOKEN}"}
    timeline = await chat.client.get(f"/api/shipments/{awb}/timeline", headers=admin)
    conversation_id = timeline.json()["events"][-1]["conversation_id"]
    link = await chat.client.get(f"/api/conversations/{conversation_id}/chat-link", headers=admin)
    assert link.json() == {"path": f"/chat/{token}"}


async def test_demo_chats_are_limited_per_address(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_api, "DEMO_LIMIT", 2)  # each demo uses the TMS rate budget
    statuses = []
    for _ in range(3):
        response = await chat.client.post(
            "/api/chat/demo", json={"reason_code": "COD_NOT_READY", "language": "en"}
        )
        statuses.append(response.status_code)
    assert statuses == [200, 200, 429]


async def test_demo_chats_are_off_unless_enabled(
    settings: Settings, committed_url: str, client_for: ClientFactory
) -> None:
    app = create_app(chat_settings(settings, committed_url, demo=False))
    async with client_for(app) as client:
        response = await client.post(
            "/api/chat/demo", json={"reason_code": "COD_NOT_READY", "language": "en"}
        )
    assert response.status_code == 404


def events(body: str) -> list[dict[str, Any]]:
    found = []
    for block in body.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if lines.get("event") == "update":
            found.append({"id": int(lines["id"]), **json.loads(lines["data"])})
    return found


async def test_the_stream_sends_new_messages_as_they_arrive(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_api, "STREAM_POLL_S", 0.1)
    monkeypatch.setattr(chat_api, "STREAM_MAX_S", 2.0)
    token = await chat.demo()

    async def customer() -> None:
        await asyncio.sleep(0.5)
        await chat.say(token, "tomorrow evening")

    stream, _ = await asyncio.gather(chat.client.get(f"/api/chat/{token}/stream"), customer())
    assert stream.headers["content-type"].startswith("text/event-stream")
    updates = events(stream.text)
    senders = [m["sender"] for update in updates for m in update["messages"]]
    assert senders == ["bot", "customer", "bot"]  # each message once, in order
    # An update can also carry only a change of state, such as typing stopping just after the
    # reply was saved, so check the event id on updates that brought messages.
    for update in updates:
        if update["messages"]:
            assert update["id"] == update["messages"][-1]["id"]
    assert updates[-1]["state"] == "CONFIRMING"
    assert updates[-1]["typing"] is False


async def test_typing_can_stop_after_the_reply_arrives(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The race that made the stream test flaky, forced: the reply is saved while the lock
    still looks held, then typing stops in an update of its own, with no messages."""
    monkeypatch.setattr(chat_api, "STREAM_POLL_S", 0.1)
    monkeypatch.setattr(chat_api, "STREAM_MAX_S", 2.0)
    token = await chat.demo()
    typing = False

    async def is_held(self: object, conversation_id: object) -> bool:
        return typing

    monkeypatch.setattr(ConversationLock, "is_held", is_held)

    async def customer() -> None:
        nonlocal typing
        await asyncio.sleep(0.4)
        typing = True
        await chat.say(token, "tomorrow evening")
        await asyncio.sleep(0.4)  # the reply is visible, typing still shows
        typing = False

    stream, _ = await asyncio.gather(chat.client.get(f"/api/chat/{token}/stream"), customer())
    updates = events(stream.text)
    assert [u["typing"] for u in updates if u["messages"]][-1] is True
    assert updates[-1]["messages"] == [] and updates[-1]["typing"] is False
    assert updates[-1]["id"] == [u for u in updates if u["messages"]][-1]["id"]


async def test_a_reconnecting_stream_resumes_after_the_last_event(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_api, "STREAM_POLL_S", 0.1)
    monkeypatch.setattr(chat_api, "STREAM_MAX_S", 0.5)
    token = await chat.demo()
    last = (await chat.view(token))["messages"][-1]["id"]
    stream = await chat.client.get(
        f"/api/chat/{token}/stream", headers={"Last-Event-ID": str(last)}
    )
    updates = events(stream.text)
    assert len(updates) == 1 and updates[0]["messages"] == []  # the state, nothing repeated


async def test_visitors_behind_one_proxy_are_counted_apart(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_api, "DEMO_LIMIT", 1)

    async def start(visitor: str) -> int:
        response = await chat.client.post(
            "/api/chat/demo",
            json={"reason_code": "COD_NOT_READY", "language": "en"},
            headers={"X-Forwarded-For": f"{visitor}, 10.0.0.1"},
        )
        return response.status_code

    assert [await start("1.1.1.1"), await start("1.1.1.1"), await start("2.2.2.2")] == [
        200, 429, 200,
    ]  # fmt: skip


async def test_made_up_addresses_cannot_pass_the_overall_limit(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chat_api, "DEMO_TOTAL_LIMIT", 2)
    statuses = [
        (
            await chat.client.post(
                "/api/chat/demo",
                json={"reason_code": "COD_NOT_READY", "language": "en"},
                headers={"X-Forwarded-For": f"9.9.9.{number}"},
            )
        ).status_code
        for number in range(3)
    ]

    assert statuses == [200, 200, 429]


async def test_one_chat_cannot_be_flooded(chat: Chat, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_api, "MESSAGES_PER_MINUTE", 2)
    token = await chat.demo()
    await chat.say(token, "hello")
    await chat.say(token, "hello again")

    refused = await chat.client.post(f"/api/chat/{token}/messages", json={"text": "and again"})

    assert refused.status_code == 429
