"""Тесты реакций на сообщения: личные чаты, группы, каналы, приватность и WebSocket.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_reactions.py -v
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import events  # noqa: E402
import models  # noqa: E402
import push  # noqa: E402
import routers.ws as ws_router  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402

FAVORITES_CHAT_ID = -1


@pytest.fixture()
def test_env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    testing_session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(ws_router, "SessionLocal", testing_session)
    monkeypatch.setattr(push, "SessionLocal", testing_session)
    monkeypatch.setattr(push, "notify_new_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(push, "notify_message_reaction", lambda *args, **kwargs: None)
    app.dependency_overrides[get_db] = override_get_db
    events.manager.active.clear()

    try:
        yield TestClient(app), testing_session
    finally:
        events.manager.active.clear()
        app.dependency_overrides.clear()


def register_and_login(client: TestClient, username: str) -> dict:
    resp = client.post("/api/register", json={"username": username, "password": "pw123456"})
    assert resp.status_code == 200, resp.text
    resp = client.post("/api/login", json={"username": username, "password": "pw123456"})
    assert resp.status_code == 200, resp.text
    return resp.json()


def auth(token: str) -> dict:
    return {"X-User-ID": str(token)}


def send(client: TestClient, user: dict, chat_id: int, text: str) -> dict:
    resp = client.post(
        "/api/messages",
        headers=auth(user["user_id"]),
        json={"chat_id": chat_id, "text": text},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def react(client: TestClient, user: dict, message_id: int, emoji: str):
    return client.post(
        f"/api/messages/{message_id}/reaction",
        headers=auth(user["user_id"]),
        json={"emoji": emoji},
    )


def receive_until_type(ws, event_type: str) -> dict:
    for _ in range(10):
        data = ws.receive_json()
        if data.get("type") == event_type:
            return data
    raise AssertionError(f"Expected event type {event_type}")


def history(client: TestClient, user: dict, chat_id: int) -> list[dict]:
    response = client.get(f"/api/messages/{chat_id}", headers=auth(user["user_id"]))
    assert response.status_code == 200, response.text
    return response.json()


def test_private_chat_toggle_replace_remove_and_authors(test_env):
    client, _ = test_env
    alice = register_and_login(client, "react_alice")
    bob = register_and_login(client, "react_bob")
    outsider = register_and_login(client, "react_charlie")

    chat = client.post(
        "/api/chats",
        headers=auth(alice["user_id"]),
        json={"username": bob["username"].lstrip("@")},
    )
    assert chat.status_code == 200, chat.text
    chat_id = chat.json()["id"]

    msg = send(client, alice, chat_id, "Привет!")
    msg_id = msg["id"]
    assert msg["reactions"] == []

    # Получатель ставит реакцию, автор ставит другую (в т.ч. на своё сообщение).
    r_bob = react(client, bob, msg_id, "👍")
    assert r_bob.status_code == 200, r_bob.text
    assert r_bob.json()["active_emoji"] == "👍"
    assert r_bob.json()["reactions"] == [{"emoji": "👍", "count": 1, "reacted": True}]

    # Сердце без variation selector нормализуется к каноническому ❤️.
    r_alice = react(client, alice, msg_id, "\u2764")
    assert r_alice.status_code == 200, r_alice.text
    assert r_alice.json()["active_emoji"] == "❤️"
    assert {(item["emoji"], item["count"], item["reacted"]) for item in r_alice.json()["reactions"]} == {
        ("👍", 1, False),
        ("❤️", 1, True),
    }

    # Замена реакции: у пользователя максимум одна реакция на сообщение.
    r_alice_swap = react(client, alice, msg_id, "🔥")
    assert r_alice_swap.status_code == 200
    assert r_alice_swap.json()["active_emoji"] == "🔥"
    emojis_after_swap = {item["emoji"]: item for item in r_alice_swap.json()["reactions"]}
    assert "❤️" not in emojis_after_swap
    assert emojis_after_swap["🔥"]["reacted"] is True
    assert emojis_after_swap["👍"]["reacted"] is False

    # История сообщений отдаёт корректные reacted для каждого участника.
    bob_history = client.get(f"/api/messages/{chat_id}", headers=auth(bob["user_id"])).json()
    bob_reactions = {item["emoji"]: item for item in bob_history[0]["reactions"]}
    assert bob_reactions["👍"]["reacted"] is True
    assert bob_reactions["🔥"]["reacted"] is False

    # Повторный выбор того же эмодзи снимает реакцию.
    r_alice_off = react(client, alice, msg_id, "🔥")
    assert r_alice_off.status_code == 200
    assert r_alice_off.json()["active_emoji"] is None
    assert r_alice_off.json()["reactions"] == [{"emoji": "👍", "count": 1, "reacted": False}]

    # Недопустимое эмодзи и доступ постороннего запрещены.
    assert react(client, alice, msg_id, "🚀").status_code == 400
    assert react(client, outsider, msg_id, "👍").status_code == 403
    assert client.get(f"/api/messages/{msg_id}/reactions", headers=auth(outsider["user_id"])).status_code == 403

    # Просмотр списка авторов доступен обоим участникам личного чата.
    authors_resp = client.get(f"/api/messages/{msg_id}/reactions", headers=auth(alice["user_id"]))
    assert authors_resp.status_code == 200, authors_resp.text
    body = authors_resp.json()
    assert body["total_count"] == 1
    assert body["authors"][0]["id"] == bob["user_id"]
    assert body["authors"][0]["emoji"] == "👍"


def test_group_chat_reactions_multiple_users_and_last_message_unchanged(test_env):
    client, _ = test_env
    alice = register_and_login(client, "grp_alice")
    bob = register_and_login(client, "grp_bob")
    charlie = register_and_login(client, "grp_charlie")

    grp = client.post(
        "/api/chats/group",
        headers=auth(alice["user_id"]),
        json={"name": "Команда", "user_ids": [bob["user_id"], charlie["user_id"]]},
    )
    assert grp.status_code == 200, grp.text
    chat_id = grp.json()["id"]

    m1 = send(client, alice, chat_id, "Первое")
    m2 = send(client, bob, chat_id, "Второе")

    before_list = client.get("/api/chats", headers=auth(alice["user_id"])).json()["chats"]
    before_chat = next(item for item in before_list if item["id"] == chat_id)

    assert react(client, alice, m1["id"], "👍").status_code == 200
    assert react(client, bob, m1["id"], "👍").status_code == 200
    assert react(client, charlie, m1["id"], "😂").status_code == 200

    history = client.get(f"/api/messages/{chat_id}", headers=auth(alice["user_id"])).json()
    m1_loaded = next(item for item in history if item["id"] == m1["id"])
    assert m1_loaded["reactions"] == [
        {"emoji": "👍", "count": 2, "reacted": True},
        {"emoji": "😂", "count": 1, "reacted": False},
    ]

    details = client.get(f"/api/messages/{m1['id']}/reactions", headers=auth(charlie["user_id"]))
    assert details.status_code == 200
    assert details.json()["total_count"] == 3
    assert {a["id"] for a in details.json()["authors"]} == {
        alice["user_id"],
        bob["user_id"],
        charlie["user_id"],
    }

    # Реакция не меняет последнее сообщение в списке чатов.
    after_list = client.get("/api/chats", headers=auth(alice["user_id"])).json()["chats"]
    after_chat = next(item for item in after_list if item["id"] == chat_id)
    assert after_chat["last_message"] == m2["text"]
    assert after_chat["last_message"] == before_chat["last_message"]
    assert after_chat["last_message_at"] == before_chat["last_message_at"]


def test_reaction_push_notifies_author_only_for_new_reaction(test_env, monkeypatch):
    client, _ = test_env
    calls: list[tuple] = []
    monkeypatch.setattr(push, "notify_message_reaction", lambda *args: calls.append(args))

    alice = register_and_login(client, "push_alice")
    bob = register_and_login(client, "push_bob")
    chat_id = client.post(
        "/api/chats",
        headers=auth(alice["user_id"]),
        json={"username": bob["username"].lstrip("@")},
    ).json()["id"]
    msg = send(client, alice, chat_id, "Привет!")

    # Реакция собеседника уведомляет автора сообщения.
    assert react(client, bob, msg["id"], "👍").status_code == 200
    assert calls == [([alice["user_id"]], chat_id, msg["id"], "push_bob", "👍", "Привет!")]

    # Своя реакция на своё сообщение push не порождает.
    assert react(client, alice, msg["id"], "🔥").status_code == 200
    assert len(calls) == 1

    # Снятие реакции тоже не уведомляет.
    assert react(client, bob, msg["id"], "👍").status_code == 200
    assert len(calls) == 1

    # Повторная реакция и смена эмодзи — снова уведомление для автора.
    assert react(client, bob, msg["id"], "❤️").status_code == 200
    assert react(client, bob, msg["id"], "😂").status_code == 200
    assert [call[4] for call in calls] == ["👍", "❤️", "😂"]
    assert all(call[0] == [alice["user_id"]] for call in calls)


def test_reaction_push_preview_for_media_message(test_env, monkeypatch):
    client, _ = test_env
    calls: list[tuple] = []
    monkeypatch.setattr(push, "notify_message_reaction", lambda *args: calls.append(args))

    alice = register_and_login(client, "media_alice")
    bob = register_and_login(client, "media_bob")
    chat_id = client.post(
        "/api/chats",
        headers=auth(alice["user_id"]),
        json={"username": bob["username"].lstrip("@")},
    ).json()["id"]

    # Картинка без подписи: в уведомлении будет понятное описание.
    upload = client.post(
        "/api/messages/upload",
        headers=auth(alice["user_id"]),
        data={"chat_id": str(chat_id), "caption": ""},
        files={"file": ("photo.png", b"\x89PNG\r\n\x1a\n", "image/png")},
    )
    assert upload.status_code == 200, upload.text
    msg_id = upload.json()["id"]
    assert react(client, bob, msg_id, "🔥").status_code == 200
    assert calls[-1][5] == "📷 Изображение"


def test_channel_reactions_require_subscription_and_hide_authors(test_env):
    client, _ = test_env
    owner = register_and_login(client, "chn_owner")
    reader = register_and_login(client, "chn_reader")

    channel = client.post(
        "/api/chats/channels",
        headers=auth(owner["user_id"]),
        json={"name": "Новости"},
    )
    assert channel.status_code == 200, channel.text
    channel_id = channel.json()["id"]

    post = send(client, owner, channel_id, "Релиз вышел!")

    # Неподписанный пользователь читать может, но ставить реакции — нет.
    assert react(client, reader, post["id"], "🔥").status_code == 403

    # Подписываемся и ставим реакцию.
    sub = client.post(f"/api/chats/{channel_id}/subscribe", headers=auth(reader["user_id"]))
    assert sub.status_code == 200, sub.text

    res = react(client, reader, post["id"], "❤️")
    assert res.status_code == 200, res.text
    assert res.json()["reactions"] == [{"emoji": "❤️", "count": 1, "reacted": True}]

    # Счётчики видны владельцу, но список пользователей в канале скрыт для всех.
    owner_posts = client.get(f"/api/messages/{channel_id}", headers=auth(owner["user_id"])).json()
    assert owner_posts[0]["reactions"] == [{"emoji": "❤️", "count": 1, "reacted": False}]
    assert client.get(f"/api/messages/{post['id']}/reactions", headers=auth(owner["user_id"])).status_code == 403
    assert client.get(f"/api/messages/{post['id']}/reactions", headers=auth(reader["user_id"])).status_code == 403

    # Отписавшийся снова теряет право ставить реакции.
    unsub = client.delete(f"/api/chats/{channel_id}/subscribe", headers=auth(reader["user_id"]))
    assert unsub.status_code == 200
    assert react(client, reader, post["id"], "❤️").status_code == 403


def test_favorites_deleted_message_edit_and_deleted_account(test_env):
    client, testing_session = test_env
    alice = register_and_login(client, "edge_alice")
    bob = register_and_login(client, "edge_bob")

    # В «Избранном» реакции недоступны.
    fav = send(client, alice, FAVORITES_CHAT_ID, "Личная заметка")
    assert react(client, alice, fav["id"], "👍").status_code == 400
    assert client.get(f"/api/messages/{fav['id']}/reactions", headers=auth(alice["user_id"])).status_code == 400

    chat_id = client.post(
        "/api/chats",
        headers=auth(alice["user_id"]),
        json={"username": bob["username"].lstrip("@")},
    ).json()["id"]
    msg = send(client, alice, chat_id, "Черновик")
    assert react(client, bob, msg["id"], "😮").status_code == 200
    assert react(client, alice, msg["id"], "👍").status_code == 200

    # Правка сообщения не стирает реакции.
    edited = client.patch(
        f"/api/messages/{msg['id']}",
        headers=auth(alice["user_id"]),
        json={"text": "Отредактировано"},
    )
    assert edited.status_code == 200, edited.text
    assert {(r["emoji"], r["count"], r["reacted"]) for r in edited.json()["reactions"]} == {
        ("👍", 1, True),
        ("😮", 1, False),
    }

    # Удалённый аккаунт не учитывается в счётчиках и списке авторов.
    db = testing_session()
    try:
        bob_row = db.query(models.User).filter(models.User.id == bob["user_id"]).one()
        bob_row.deleted_at = datetime.utcnow()
        db.commit()
    finally:
        db.close()

    history_after_user_del = client.get(f"/api/messages/{chat_id}", headers=auth(alice["user_id"])).json()
    assert history_after_user_del[0]["reactions"] == [{"emoji": "👍", "count": 1, "reacted": True}]
    authors_after_user_del = client.get(
        f"/api/messages/{msg['id']}/reactions",
        headers=auth(alice["user_id"]),
    ).json()
    assert authors_after_user_del["total_count"] == 1
    assert [a["id"] for a in authors_after_user_del["authors"]] == [alice["user_id"]]

    # Физическое удаление очищает реакции вместе с сообщением.
    deleted = client.delete(f"/api/messages/{msg['id']}", headers=auth(alice["user_id"]))
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["removed"] is True
    assert deleted.json()["message"] is None
    assert react(client, alice, msg["id"], "👍").status_code == 404
    assert client.get(f"/api/messages/{msg['id']}/reactions", headers=auth(alice["user_id"])).status_code == 404
    assert history(client, alice, chat_id) == []


def test_websocket_message_reactions_privacy(test_env):
    client, _ = test_env
    alice = register_and_login(client, "ws_alice")
    bob = register_and_login(client, "ws_bob")

    # Личный чат: автор получает reacted, собеседник — только агрегаты без actor_user_id и reacted.
    chat_id = client.post(
        "/api/chats",
        headers=auth(alice["user_id"]),
        json={"username": bob["username"].lstrip("@")},
    ).json()["id"]
    msg = send(client, alice, chat_id, "Тест WS")

    with (
        client.websocket_connect(f"/ws/{alice['user_id']}") as ws_alice,
        client.websocket_connect(f"/ws/{bob['user_id']}") as ws_bob,
    ):
        assert react(client, alice, msg["id"], "🔥").status_code == 200
        ev_alice = receive_until_type(ws_alice, "message_reactions")
        ev_bob = receive_until_type(ws_bob, "message_reactions")

        assert ev_alice == {
            "type": "message_reactions",
            "chat_id": chat_id,
            "message_id": msg["id"],
            "reactions": [{"emoji": "🔥", "count": 1, "reacted": True}],
        }
        assert ev_bob == {
            "type": "message_reactions",
            "chat_id": chat_id,
            "message_id": msg["id"],
            "reactions": [{"emoji": "🔥", "count": 1}],
        }
        assert "actor_user_id" not in ev_bob
        assert "reacted" not in ev_bob["reactions"][0]

    # Канал: другие подписчики (включая владельца) получают только счётчики без утечки автора.
    channel_id = client.post(
        "/api/chats/channels",
        headers=auth(alice["user_id"]),
        json={"name": "WS Канал"},
    ).json()["id"]
    assert client.post(f"/api/chats/{channel_id}/subscribe", headers=auth(bob["user_id"])).status_code == 200
    post = send(client, alice, channel_id, "Пост в канале")

    with (
        client.websocket_connect(f"/ws/{alice['user_id']}") as ws_alice,
        client.websocket_connect(f"/ws/{bob['user_id']}") as ws_bob,
    ):
        assert react(client, bob, post["id"], "👍").status_code == 200
        ev_bob_ch = receive_until_type(ws_bob, "message_reactions")
        ev_alice_ch = receive_until_type(ws_alice, "message_reactions")

        assert ev_bob_ch["reactions"] == [{"emoji": "👍", "count": 1, "reacted": True}]
        assert ev_alice_ch == {
            "type": "message_reactions",
            "chat_id": channel_id,
            "message_id": post["id"],
            "reactions": [{"emoji": "👍", "count": 1}],
        }
        assert "actor_user_id" not in ev_alice_ch
        assert "reacted" not in ev_alice_ch["reactions"][0]
