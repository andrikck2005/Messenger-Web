"""Тесты поиска по всей истории чатов.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_chat_search.py -v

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

    # WS-обработчик создаёт сессию сам, минуя Depends(get_db)
    monkeypatch.setattr(ws_router, "SessionLocal", testing_session)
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


def send(client: TestClient, user: dict, chat_id: int, text: str) -> dict:
    response = client.post(
        "/api/messages",
        headers=auth(user["access_token"]),
        json={"chat_id": chat_id, "text": text},
    )
    assert response.status_code == 200, response.text
    return response.json()


def search(client: TestClient, user: dict, query: str) -> dict:
    response = client.get(
        "/api/chats/search",
        headers=auth(user["access_token"]),
        params={"q": query},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_finds_message_deep_in_history(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)

    send(client, alice, chat_id, "первое сообщение")
    found = send(client, alice, chat_id, "здесь спрятан secret код")
    send(client, bob, chat_id, "последнее сообщение")

    data = search(client, alice, "secret")
    assert data["query"] == "secret"
    assert len(data["results"]) == 1

    result = data["results"][0]
    assert result["chat"]["id"] == chat_id
    assert result["match_type"] == "message"
    assert result["message_id"] == found["id"]
    assert result["matches_count"] == 1
    assert "secret" in result["snippet"]


def test_counts_all_matches_and_returns_latest(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)

    send(client, alice, chat_id, "слово в начале")
    latest = send(client, bob, chat_id, "и ещё слово в конце")

    data = search(client, alice, "слово")
    result = data["results"][0]
    assert result["matches_count"] == 2
    assert result["message_id"] == latest["id"]


def test_does_not_leak_foreign_chats(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    carol = register_and_login(client, "carol")

    create_chat(client, alice, bob)
    foreign_chat = create_chat(client, bob, carol)
    send(client, bob, foreign_chat, "unique foreign needle")

    data = search(client, alice, "needle")
    assert data["results"] == []


def test_deleted_message_is_not_found(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)

    message = send(client, alice, chat_id, "исчезнувший tombstone")
    response = client.delete(
        f"/api/messages/{message['id']}",
        headers=auth(alice["access_token"]),
    )
    assert response.status_code == 200, response.text

    data = search(client, alice, "tombstone")
    assert data["results"] == []


def test_matches_chat_title_and_username(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)

    data = search(client, alice, "bob")
    assert len(data["results"]) == 1
    result = data["results"][0]
    assert result["chat"]["id"] == chat_id
    assert result["match_type"] == "title"
    assert result["message_id"] is None


def test_wildcards_are_literal(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)

    send(client, alice, chat_id, "готово на 100%")
    send(client, alice, chat_id, "просто обычный текст")

    data = search(client, alice, "100%")
    assert len(data["results"]) == 1
    assert data["results"][0]["matches_count"] == 1

    # Знак процента не должен превращаться в «найти всё».
    data = search(client, alice, "%")
    assert len(data["results"]) == 1
    assert data["results"][0]["matches_count"] == 1


def test_searches_favorites(client: TestClient):
    alice = register_and_login(client, "alice")

    send(client, alice, -1, "заметка про любимый проект")

    data = search(client, alice, "проект")
    assert len(data["results"]) == 1
    result = data["results"][0]
    assert result["chat"]["id"] == -1
    assert result["chat"]["is_favorites"] is True
    assert result["matches_count"] == 1


def test_empty_query_returns_nothing(client: TestClient):
    alice = register_and_login(client, "alice")
    bob = register_and_login(client, "bob")
    chat_id = create_chat(client, alice, bob)
    send(client, alice, chat_id, "любое сообщение")

    data = search(client, alice, "   ")
    assert data["query"] == ""
    assert data["results"] == []


def test_requires_auth(client: TestClient):
    response = client.get("/api/chats/search", params={"q": "test"})
    assert response.status_code == 401
