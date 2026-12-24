"""Тесты закрепления чатов, удаления чатов из списка и закрепления сообщений.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_pins.py -v

Как и остальные тесты, поднимают SQLite в памяти и не требуют PostgreSQL.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import events  # noqa: E402
import media  # noqa: E402
import routers.ws as ws_router  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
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
    monkeypatch.setattr(media, "IMAGES_DIR", str(tmp_path / "images"))
    app.dependency_overrides[get_db] = override_get_db
    events.manager.active.clear()

    try:
        yield TestClient(app)
    finally:
        events.manager.active.clear()
        app.dependency_overrides.clear()


def register_and_login(client: TestClient, username: str) -> dict:
    response = client.post(
        "/api/register",
        json={"username": username, "password": "pw123456"},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        "/api/login",
        json={"username": username, "password": "pw123456"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def auth(token: str) -> dict:
    return {"X-User-ID": str(token)}


def create_chat(client: TestClient, user: dict, peer: dict) -> int:
    response = client.post(
        "/api/chats",
        headers=auth(user["user_id"]),
        json={"username": peer["username"].lstrip("@")},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def send(client: TestClient, user: dict, chat_id: int, text: str) -> dict:
    response = client.post(
        "/api/messages",
        headers=auth(user["user_id"]),
        json={"chat_id": chat_id, "text": text},
    )
    assert response.status_code == 200, response.text
    return response.json()


def chats(client: TestClient, user: dict) -> list[dict]:
    response = client.get("/api/chats", headers=auth(user["user_id"]))
    assert response.status_code == 200, response.text
    return response.json()["chats"]


def chat_row(client: TestClient, user: dict, chat_id: int) -> dict | None:
    return next((chat for chat in chats(client, user) if chat["id"] == chat_id), None)


def history(client: TestClient, user: dict, chat_id: int) -> list[dict]:
    response = client.get(f"/api/messages/{chat_id}", headers=auth(user["user_id"]))
    assert response.status_code == 200, response.text
    return response.json()


def test_pin_unpin_and_delete_chat(client):
    alice = register_and_login(client, "pins_chat_alice")
    bob = register_and_login(client, "pins_chat_bob")
    carol = register_and_login(client, "pins_chat_carol")

    first_chat = create_chat(client, alice, bob)
    send(client, bob, first_chat, "Привет")
    # Второй чат свежее — без закрепления он был бы выше первого.
    second_chat = create_chat(client, alice, carol)
    send(client, bob, first_chat, "Ещё сообщение")

    response = client.post(
        f"/api/chats/{first_chat}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is True

    rows = chats(client, alice)
    assert [chat["id"] for chat in rows[:3]] == [first_chat, second_chat, -1]
    assert rows[0]["is_pinned"] is True
    assert rows[2]["is_favorites"] is True
    assert rows[2]["is_pinned"] is False

    # Закрепление личное: у собеседника порядок не изменился.
    assert chat_row(client, bob, first_chat)["is_pinned"] is False

    response = client.delete(
        f"/api/chats/{first_chat}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is False
    assert chat_row(client, alice, first_chat)["is_pinned"] is False

    # «Избранное» — виртуальный чат, у него нет удаляемой записи.
    assert client.delete("/api/chats/-1", headers=auth(alice["user_id"])).status_code == 404
    assert (
        client.delete(f"/api/chats/{first_chat + second_chat + 1000}", headers=auth(alice["user_id"])).status_code
        == 404
    )

    response = client.delete(
        f"/api/chats/{first_chat}",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 204, response.text
    assert chat_row(client, alice, first_chat) is None

    # Личный диалог удалён у обоих участников вместе с историей.
    assert chat_row(client, bob, first_chat) is None
    assert chat_row(client, alice, first_chat) is None

    # Повторное открытие диалога создаёт новую пустую запись.
    recreated_chat = create_chat(client, alice, bob)
    assert recreated_chat != first_chat
    assert history(client, alice, recreated_chat) == []

    send(client, bob, recreated_chat, "Новый диалог")
    restored = chat_row(client, alice, recreated_chat)
    assert restored is not None
    assert restored["last_message"] == "Новый диалог"


def test_favorites_can_be_pinned_and_unpinned_like_a_chat(client):
    alice = register_and_login(client, "pins_favorites_alice")
    bob = register_and_login(client, "pins_favorites_bob")
    chat_id = create_chat(client, alice, bob)
    send(client, bob, chat_id, "Обычное сообщение")

    rows = chats(client, alice)
    assert rows[-1]["id"] == -1
    assert rows[-1]["is_favorites"] is True
    assert rows[-1]["is_pinned"] is False

    pinned = client.post(
        "/api/chats/-1/pin",
        headers=auth(alice["user_id"]),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["is_pinned"] is True
    assert chats(client, alice)[0]["id"] == -1

    # Закрепление «Избранного» персональное.
    assert chat_row(client, bob, -1)["is_pinned"] is False

    unpinned = client.delete(
        "/api/chats/-1/pin",
        headers=auth(alice["user_id"]),
    )
    assert unpinned.status_code == 200, unpinned.text
    assert unpinned.json()["is_pinned"] is False
    rows = chats(client, alice)
    assert rows[-1]["id"] == -1
    assert rows[-1]["is_pinned"] is False


def test_pin_message_and_replace_pin(client):
    alice = register_and_login(client, "pins_msg_alice")
    bob = register_and_login(client, "pins_msg_bob")
    chat_id = create_chat(client, alice, bob)

    first = send(client, bob, chat_id, "Первое")
    second = send(client, alice, chat_id, "Второе")

    response = client.post(
        f"/api/messages/{second['id']}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is True

    pinned = client.get(
        f"/api/chats/{chat_id}/pinned",
        headers=auth(bob["user_id"]),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["message"]["id"] == second["id"]
    assert pinned.json()["message"]["text"] == "Второе"

    # Новое закрепление автоматически снимает предыдущее.
    response = client.post(
        f"/api/messages/{first['id']}/pin",
        headers=auth(bob["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is True

    pinned = client.get(
        f"/api/chats/{chat_id}/pinned",
        headers=auth(alice["user_id"]),
    ).json()["message"]
    assert pinned["id"] == first["id"]

    history = client.get(
        f"/api/messages/{chat_id}",
        headers=auth(alice["user_id"]),
    ).json()
    by_id = {row["id"]: row for row in history}
    assert by_id[first["id"]]["is_pinned"] is True
    assert by_id[second["id"]]["is_pinned"] is False

    response = client.delete(
        f"/api/messages/{first['id']}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is False
    assert (
        client.get(
            f"/api/chats/{chat_id}/pinned",
            headers=auth(alice["user_id"]),
        ).json()["message"]
        is None
    )


def test_deleted_pinned_message_disappears(client):
    alice = register_and_login(client, "pins_del_alice")
    bob = register_and_login(client, "pins_del_bob")
    chat_id = create_chat(client, alice, bob)

    message = send(client, bob, chat_id, "Скоро удалю")
    assert (
        client.post(
            f"/api/messages/{message['id']}/pin",
            headers=auth(alice["user_id"]),
        ).status_code
        == 200
    )
    assert (
        client.delete(
            f"/api/messages/{message['id']}",
            headers=auth(bob["user_id"]),
        ).status_code
        == 200
    )

    pinned = client.get(
        f"/api/chats/{chat_id}/pinned",
        headers=auth(alice["user_id"]),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["message"] is None

    # Физически удалённое сообщение больше не существует.
    assert (
        client.post(
            f"/api/messages/{message['id']}/pin",
            headers=auth(alice["user_id"]),
        ).status_code
        == 404
    )


def test_channel_pin_only_for_owner(client):
    alice = register_and_login(client, "pins_channel_alice")
    bob = register_and_login(client, "pins_channel_bob")

    created = client.post(
        "/api/chats/channels",
        headers=auth(alice["user_id"]),
        json={"name": "Закрепы"},
    )
    assert created.status_code == 200, created.text
    channel_id = created.json()["id"]

    response = client.post(
        f"/api/chats/{channel_id}/subscribe",
        headers=auth(bob["user_id"]),
    )
    assert response.status_code == 200, response.text

    post = send(client, alice, channel_id, "Пост канала")
    assert (
        client.post(
            f"/api/messages/{post['id']}/pin",
            headers=auth(bob["user_id"]),
        ).status_code
        == 403
    )

    response = client.post(
        f"/api/messages/{post['id']}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is True

    pinned = client.get(
        f"/api/chats/{channel_id}/pinned",
        headers=auth(bob["user_id"]),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["message"]["id"] == post["id"]


def test_pin_message_in_favorites(client):
    alice = register_and_login(client, "pins_fav_alice")
    note = send(client, alice, -1, "Заметка")

    response = client.post(
        f"/api/messages/{note['id']}/pin",
        headers=auth(alice["user_id"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_pinned"] is True

    pinned = client.get(
        "/api/chats/-1/pinned",
        headers=auth(alice["user_id"]),
    )
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["message"]["id"] == note["id"]
    assert pinned.json()["message"]["chat_id"] == -1

    unpinned = client.delete(
        f"/api/messages/{note['id']}/pin",
        headers=auth(alice["user_id"]),
    )
    assert unpinned.status_code == 200, unpinned.text
    assert unpinned.json()["is_pinned"] is False
