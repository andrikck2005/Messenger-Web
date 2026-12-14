"""Тесты режима «без звука»: настройка личная, push не приходит, бейдж остаётся.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_mute.py -v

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
import push  # noqa: E402
import routers.ws as ws_router  # noqa: E402
from database import Base, get_db  # noqa: E402
from main import app  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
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
    return {"Authorization": f"Bearer {token}"}


def create_chat(client: TestClient, user: dict, peer: dict) -> int:
    response = client.post(
        "/api/chats",
        headers=auth(user["access_token"]),
        json={"username": peer["username"].lstrip("@")},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def create_group(client: TestClient, user: dict, name: str, user_ids: list[int]) -> int:
    response = client.post(
        "/api/chats/group",
        headers=auth(user["access_token"]),
        json={"name": name, "user_ids": user_ids},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def send(client: TestClient, user: dict, chat_id: int, text: str) -> dict:
    response = client.post(
        "/api/messages",
        headers=auth(user["access_token"]),
        json={"chat_id": chat_id, "text": text},
    )
    assert response.status_code == 200, response.text
    return response.json()


def chats(client: TestClient, user: dict) -> list[dict]:
    response = client.get("/api/chats", headers=auth(user["access_token"]))
    assert response.status_code == 200, response.text
    return response.json()["chats"]


def chat_row(client: TestClient, user: dict, chat_id: int) -> dict | None:
    return next((chat for chat in chats(client, user) if chat["id"] == chat_id), None)


def test_mute_is_personal_and_unread_still_counts(client):
    alice = register_and_login(client, "mute_alice")
    bob = register_and_login(client, "mute_bob")
    chat_id = create_chat(client, alice, bob)

    response = client.post(
        f"/api/chats/{chat_id}/mute",
        headers=auth(bob["access_token"]),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"chat_id": chat_id, "is_muted": True}

    # Настройка личная: у собеседника уведомления остаются включены.
    assert chat_row(client, bob, chat_id)["is_muted"] is True
    assert chat_row(client, alice, chat_id)["is_muted"] is False

    send(client, alice, chat_id, "Привет")
    muted_row = chat_row(client, bob, chat_id)
    assert muted_row is not None
    # «Без звука» не отключает счётчик: бейдж непрочитанных должен работать.
    assert muted_row["unread_count"] == 1
    assert muted_row["is_muted"] is True

    response = client.delete(
        f"/api/chats/{chat_id}/mute",
        headers=auth(bob["access_token"]),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_muted"] is False
    assert chat_row(client, bob, chat_id)["is_muted"] is False

    # «Избранное» настраивать нельзя, несуществующий чат — 404.
    assert client.post("/api/chats/-1/mute", headers=auth(bob["access_token"])).status_code == 400
    assert (
        client.post(
            f"/api/chats/{chat_id + 1000}/mute",
            headers=auth(bob["access_token"]),
        ).status_code
        == 404
    )


def test_muted_recipient_skips_push_but_others_still_get_it(client, monkeypatch):
    alice = register_and_login(client, "mute_push_alice")
    bob = register_and_login(client, "mute_push_bob")
    carol = register_and_login(client, "mute_push_carol")

    group_id = create_group(
        client,
        alice,
        "Тихая группа",
        [bob["user_id"], carol["user_id"]],
    )
    response = client.post(
        f"/api/chats/{group_id}/mute",
        headers=auth(bob["access_token"]),
    )
    assert response.status_code == 200, response.text

    calls: list[tuple] = []
    monkeypatch.setattr(push, "_dispatch_push", lambda *args: calls.append(args))

    send(client, alice, group_id, "Только для тех, кто не выключил звук")

    assert calls, "push должен уйти хотя бы одному участнику"
    recipient_ids = calls[0][0]
    assert bob["user_id"] not in recipient_ids
    assert carol["user_id"] in recipient_ids

    # Бейдж у замолчавшего участника всё равно вырос.
    assert chat_row(client, bob, group_id)["unread_count"] == 1
