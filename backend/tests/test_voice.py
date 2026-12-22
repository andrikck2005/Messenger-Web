"""Тесты голосовых сообщений: загрузка, ограничения и пересылка.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_voice.py -v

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

# Начало OGG-файла: сервер распознаёт формат по сигнатуре, содержимое
# для проверки маршрута и хранения не важно.
OGG_BYTES = b"OggS" + b"voice-message" * 20
WEBM_BYTES = b"\x1a\x45\xdf\xa3" + b"voice-message" * 20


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

    # WS-обработчик создаёт сессию сам, минуя Depends(get_db)
    monkeypatch.setattr(ws_router, "SessionLocal", testing_session)
    # Не пишем тестовые записи в настоящую папку uploads/
    monkeypatch.setattr(media, "AUDIO_DIR", str(tmp_path / "audio"))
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


def upload_voice(
    client: TestClient,
    user: dict,
    chat_id: int,
    *,
    duration: int = 12,
    reply_to_id: int | None = None,
    payload: bytes = OGG_BYTES,
    content_type: str = "audio/ogg",
):
    data = {"chat_id": str(chat_id), "duration": str(duration)}
    if reply_to_id is not None:
        data["reply_to_id"] = str(reply_to_id)
    return client.post(
        "/api/messages/voice",
        headers=auth(user["user_id"]),
        data=data,
        files={"file": ("voice.ogg", payload, content_type)},
    )


def test_upload_voice_creates_message_and_saves_file(client, tmp_path):
    alice = register_and_login(client, "voice_alice")
    bob = register_and_login(client, "voice_bob")
    chat_id = create_chat(client, alice, bob)

    response = upload_voice(client, alice, chat_id, duration=12)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["text"] is None
    assert body["audio_url"].startswith("/uploads/audio/")
    assert body["audio_duration"] == 12
    assert body["media_url"] is None
    assert body["media_urls"] == []

    saved = tmp_path / "audio" / body["audio_url"].rsplit("/", 1)[-1]
    assert saved.is_file()
    assert saved.read_bytes() == OGG_BYTES

    history = client.get(
        f"/api/messages/{chat_id}",
        headers=auth(bob["user_id"]),
    )
    assert history.status_code == 200, history.text
    rows = history.json()
    assert len(rows) == 1
    assert rows[0]["audio_url"] == body["audio_url"]
    assert rows[0]["audio_duration"] == 12

    # Превью списка чатов показывает тип вложения, а не пустую строку
    chats = client.get("/api/chats", headers=auth(bob["user_id"]))
    assert chats.status_code == 200, chats.text
    chat = next(row for row in chats.json()["chats"] if row["id"] == chat_id)
    assert chat["last_message"] == "🎤 Голосовое сообщение"


def test_upload_voice_accepts_webm_and_rejects_bad_input(client):
    alice = register_and_login(client, "voice_webm_alice")
    bob = register_and_login(client, "voice_webm_bob")
    chat_id = create_chat(client, alice, bob)

    webm = upload_voice(
        client,
        alice,
        chat_id,
        payload=WEBM_BYTES,
        content_type="video/webm",
    )
    assert webm.status_code == 200, webm.text
    assert webm.json()["audio_url"].endswith(".webm")

    too_long = upload_voice(client, alice, chat_id, duration=301)
    assert too_long.status_code == 400

    empty = upload_voice(client, alice, chat_id, duration=0)
    assert empty.status_code == 400

    not_audio = upload_voice(
        client,
        alice,
        chat_id,
        payload=b"\x89PNG\r\n\x1a\nnot-audio",
        content_type="audio/ogg",
    )
    assert not_audio.status_code == 400

    wrong_type = upload_voice(
        client,
        alice,
        chat_id,
        payload=OGG_BYTES,
        content_type="image/png",
    )
    assert wrong_type.status_code == 400


def test_voice_reply_forward_and_delete(client):
    alice = register_and_login(client, "voice_forward_alice")
    bob = register_and_login(client, "voice_forward_bob")
    carol = register_and_login(client, "voice_forward_carol")
    chat_id = create_chat(client, alice, bob)

    voice = upload_voice(client, bob, chat_id, duration=40)
    assert voice.status_code == 200, voice.text
    original = voice.json()

    reply = upload_voice(
        client,
        alice,
        chat_id,
        duration=7,
        reply_to_id=original["id"],
        payload=WEBM_BYTES,
        content_type="audio/webm",
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["reply_to_text"] == "🎤 Голосовое сообщение"

    other_chat = create_chat(client, alice, carol)
    forwarded = client.post(
        "/api/messages/forward",
        headers=auth(alice["user_id"]),
        json={"message_ids": [original["id"]], "chat_ids": [other_chat]},
    )
    assert forwarded.status_code == 200, forwarded.text
    copy = forwarded.json()[0]
    assert copy["audio_url"] == original["audio_url"]
    assert copy["audio_duration"] == 40
    assert copy["forwarded_from_nickname"] == bob["nickname"]

    removed = client.delete(
        f"/api/messages/{original['id']}",
        headers=auth(bob["user_id"]),
    )
    assert removed.status_code == 200, removed.text

    history = client.get(
        f"/api/messages/{chat_id}",
        headers=auth(alice["user_id"]),
    )
    assert history.status_code == 200, history.text
    tombstone = next(row for row in history.json() if row["id"] == original["id"])
    assert tombstone["is_deleted"] is True
    assert tombstone["audio_url"] is None
    assert tombstone["audio_duration"] is None
