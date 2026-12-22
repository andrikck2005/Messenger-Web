"""Тесты статусов доставки/прочтения и списка прочитавших сообщение.

Запуск из корня репозитория:
    python -m pytest backend/tests/test_read_receipts.py -v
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
    reg = client.post("/api/register", json={"username": username, "password": "pw123456"})
    assert reg.status_code == 200, reg.text
    login = client.post("/api/login", json={"username": username, "password": "pw123456"})
    assert login.status_code == 200, login.text
    return login.json()


def auth(token: str) -> dict[str, str]:
    return {"X-User-ID": str(token)}


def create_private_chat(client: TestClient, user: dict, peer: dict) -> int:
    res = client.post(
        "/api/chats",
        headers=auth(user["user_id"]),
        json={"username": peer["username"].lstrip("@")},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def create_group(client: TestClient, user: dict, name: str, user_ids: list[int]) -> int:
    res = client.post(
        "/api/chats/group",
        headers=auth(user["user_id"]),
        json={"name": name, "user_ids": user_ids},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def send(client: TestClient, user: dict, chat_id: int, text: str) -> dict:
    res = client.post(
        "/api/messages",
        headers=auth(user["user_id"]),
        json={"chat_id": chat_id, "text": text},
    )
    assert res.status_code == 200, res.text
    return res.json()


def history(client: TestClient, user: dict, chat_id: int) -> list[dict]:
    res = client.get(f"/api/messages/{chat_id}", headers=auth(user["user_id"]))
    assert res.status_code == 200, res.text
    return res.json()


def mark_delivered(client: TestClient, user: dict, chat_id: int, message_id: int) -> None:
    res = client.post(
        f"/api/chats/{chat_id}/delivered",
        headers=auth(user["user_id"]),
        json={"message_id": message_id},
    )
    assert res.status_code == 200, res.text


def mark_read(client: TestClient, user: dict, chat_id: int, message_id: int) -> None:
    res = client.post(
        f"/api/chats/{chat_id}/read",
        headers=auth(user["user_id"]),
        json={"message_id": message_id},
    )
    assert res.status_code == 200, res.text


def get_readers(client: TestClient, user: dict, message_id: int):
    return client.get(f"/api/messages/{message_id}/readers", headers=auth(user["user_id"]))


def test_private_chat_readers_and_sender_only_access(client: TestClient):
    alice = register_and_login(client, "rcpt_priv_alice")
    bob = register_and_login(client, "rcpt_priv_bob")
    outsider = register_and_login(client, "rcpt_priv_outsider")
    chat_id = create_private_chat(client, alice, bob)

    msg = send(client, alice, chat_id, "Привет, Боб")
    assert msg["status"] == "sent"
    assert msg["read_by_count"] == 0

    before = get_readers(client, alice, msg["id"])
    assert before.status_code == 200, before.text
    assert before.json() == {
        "message_id": msg["id"],
        "chat_id": chat_id,
        "total_eligible": 1,
        "readers": [],
    }

    mark_delivered(client, bob, chat_id, msg["id"])
    delivered_row = history(client, alice, chat_id)[0]
    assert delivered_row["status"] == "delivered"
    assert delivered_row["read_by_count"] == 0

    mark_read(client, bob, chat_id, msg["id"])
    read_row = history(client, alice, chat_id)[0]
    assert read_row["status"] == "read"
    assert read_row["read_by_count"] == 1

    # Получатель и посторонний не могут смотреть список прочитавших чужого сообщения
    assert get_readers(client, bob, msg["id"]).status_code == 403
    assert get_readers(client, outsider, msg["id"]).status_code == 403

    after = get_readers(client, alice, msg["id"])
    assert after.status_code == 200, after.text
    assert after.json() == {
        "message_id": msg["id"],
        "chat_id": chat_id,
        "total_eligible": 1,
        "readers": [
            {
                "id": bob["user_id"],
                "nickname": bob["nickname"],
                "username": bob["username"],
                "avatar_url": None,
            }
        ],
    }

    # Правка сохраняет актуальный статус и число прочитавших
    edited = client.patch(
        f"/api/messages/{msg['id']}",
        headers=auth(alice["user_id"]),
        json={"text": "Привет, Боб!"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "read"
    assert edited.json()["read_by_count"] == 1


def test_group_partial_read_updates_status_and_readers(client: TestClient):
    alice = register_and_login(client, "rcpt_grp_alice")
    bob = register_and_login(client, "rcpt_grp_bob")
    carol = register_and_login(client, "rcpt_grp_carol")
    chat_id = create_group(client, alice, "Команда", [bob["user_id"], carol["user_id"]])

    msg = send(client, alice, chat_id, "Всем привет")

    # Доставлено одному участнику — уже delivered
    mark_delivered(client, bob, chat_id, msg["id"])
    row = history(client, alice, chat_id)[0]
    assert row["status"] == "delivered"
    assert row["read_by_count"] == 0

    # Прочитал один участник — уже read, в списке только Боб
    mark_read(client, bob, chat_id, msg["id"])
    row = history(client, alice, chat_id)[0]
    assert row["status"] == "read"
    assert row["read_by_count"] == 1
    readers_one = get_readers(client, alice, msg["id"]).json()
    assert readers_one["total_eligible"] == 2
    assert [r["id"] for r in readers_one["readers"]] == [bob["user_id"]]

    # Прочитал второй — оба в списке, отправитель исключён
    mark_read(client, carol, chat_id, msg["id"])
    row = history(client, alice, chat_id)[0]
    assert row["status"] == "read"
    assert row["read_by_count"] == 2
    readers_two = get_readers(client, alice, msg["id"]).json()
    assert readers_two["total_eligible"] == 2
    assert {r["id"] for r in readers_two["readers"]} == {bob["user_id"], carol["user_id"]}

    # Для других участников в группе просмотр списка запрещён
    assert get_readers(client, bob, msg["id"]).status_code == 403


def test_new_member_counts_for_older_messages_after_read(client: TestClient):
    alice = register_and_login(client, "rcpt_join_alice")
    bob = register_and_login(client, "rcpt_join_bob")
    dave = register_and_login(client, "rcpt_join_dave")
    chat_id = create_group(client, alice, "Проект", [bob["user_id"]])

    before_join = send(client, alice, chat_id, "До вступления")

    added = client.post(
        f"/api/chats/{chat_id}/members",
        headers=auth(alice["user_id"]),
        json={"user_id": dave["user_id"]},
    )
    assert added.status_code == 200, added.text

    after_join = send(client, alice, chat_id, "После вступления")

    # Дэйв открывает чат и отмечает прочитанным последнее сообщение —
    # прежние сообщения группы тоже считаются им прочитанными
    mark_read(client, dave, chat_id, after_join["id"])

    rows = history(client, alice, chat_id)
    assert rows[0]["id"] == before_join["id"]
    assert rows[0]["status"] == "read"
    assert rows[0]["read_by_count"] == 1

    assert rows[1]["id"] == after_join["id"]
    assert rows[1]["status"] == "read"
    assert rows[1]["read_by_count"] == 1

    old_readers = get_readers(client, alice, before_join["id"]).json()
    assert old_readers["total_eligible"] == 2
    assert [r["id"] for r in old_readers["readers"]] == [dave["user_id"]]

    new_readers = get_readers(client, alice, after_join["id"]).json()
    assert new_readers["total_eligible"] == 2
    assert [r["id"] for r in new_readers["readers"]] == [dave["user_id"]]


def test_websocket_receipt_event_contains_member_receipts(client: TestClient):
    alice = register_and_login(client, "rcpt_ws_alice")
    bob = register_and_login(client, "rcpt_ws_bob")
    dave = register_and_login(client, "rcpt_ws_dave")
    chat_id = create_group(client, alice, "Сокет", [bob["user_id"]])

    send(client, alice, chat_id, "Старое")
    added = client.post(
        f"/api/chats/{chat_id}/members",
        headers=auth(alice["user_id"]),
        json={"user_id": dave["user_id"]},
    )
    assert added.status_code == 200
    new_msg = send(client, alice, chat_id, "Новое")

    with client.websocket_connect(f"/ws/{alice['user_id']}") as sock:
        assert sock.receive_json()["type"] == "presence"

        mark_read(client, dave, chat_id, new_msg["id"])
        event = sock.receive_json()
        assert event["type"] == "status"
        assert event["chat_id"] == chat_id
        assert event["user_id"] == dave["user_id"]
        assert event["last_read_message_id"] == new_msg["id"]

        by_user = {item["user_id"]: item for item in event["receipts"]}
        assert by_user[dave["user_id"]]["last_read_message_id"] == new_msg["id"]
        assert by_user[dave["user_id"]]["last_delivered_message_id"] == new_msg["id"]
        assert by_user[bob["user_id"]]["last_read_message_id"] == 0


def test_removed_member_and_deleted_account_are_excluded(client: TestClient):
    alice = register_and_login(client, "rcpt_clean_alice")
    bob = register_and_login(client, "rcpt_clean_bob")
    carol = register_and_login(client, "rcpt_clean_carol")
    chat_id = create_group(client, alice, "Состав", [bob["user_id"], carol["user_id"]])

    msg = send(client, alice, chat_id, "Проверка")
    mark_read(client, bob, chat_id, msg["id"])
    mark_read(client, carol, chat_id, msg["id"])
    assert get_readers(client, alice, msg["id"]).json()["total_eligible"] == 2

    # Вышедший/удалённый из группы участник пропадает из списка
    removed = client.delete(
        f"/api/chats/{chat_id}/members/{bob['user_id']}",
        headers=auth(alice["user_id"]),
    )
    assert removed.status_code == 204
    after_remove = get_readers(client, alice, msg["id"]).json()
    assert after_remove["total_eligible"] == 1
    assert [r["id"] for r in after_remove["readers"]] == [carol["user_id"]]

    # Удалённый аккаунт скрывается из списка прочитавших и счётчика
    deleted_acc = client.post("/api/account/delete", headers=auth(carol["user_id"]))
    assert deleted_acc.status_code == 200
    after_account_delete = get_readers(client, alice, msg["id"]).json()
    assert after_account_delete["total_eligible"] == 0
    assert after_account_delete["readers"] == []
    row = history(client, alice, chat_id)[0]
    assert row["read_by_count"] == 0
    assert row["status"] == "sent"


def test_readers_rejected_for_deleted_message_favorites_channel_and_missing(client: TestClient):
    alice = register_and_login(client, "rcpt_err_alice")
    bob = register_and_login(client, "rcpt_err_bob")
    chat_id = create_private_chat(client, alice, bob)

    msg = send(client, alice, chat_id, "Удалю")
    mark_read(client, bob, chat_id, msg["id"])
    deleted = client.delete(f"/api/messages/{msg['id']}", headers=auth(alice["user_id"]))
    assert deleted.status_code == 200
    assert get_readers(client, alice, msg["id"]).status_code == 400
    tombstone = history(client, alice, chat_id)[0]
    assert tombstone["is_deleted"] is True
    assert tombstone["read_by_count"] == 0

    fav_msg = send(client, alice, -1, "Заметка")
    assert get_readers(client, alice, fav_msg["id"]).status_code == 400

    channel = client.post(
        "/api/chats/channels",
        headers=auth(alice["user_id"]),
        json={"name": "Лента"},
    ).json()
    post = send(client, alice, channel["id"], "Пост")
    assert get_readers(client, alice, post["id"]).status_code == 400

    assert get_readers(client, alice, 999999).status_code == 404
