r"""Тесты удаления аккаунта.

Запуск:  .\.venv\Scripts\python.exe backend/tests/test_account_delete.py -v
Требуется запущенный сервер на http://localhost:8000 и PostgreSQL в контейнере messenger-pg.

Другой адрес сервера задаётся переменной окружения:
    $env:MESSENGER_TEST_BASE="http://localhost:8001"
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
import uuid

import pytest
import websockets
from websockets.exceptions import ConnectionClosed

BASE = (os.getenv("MESSENGER_TEST_BASE") or "http://localhost:8000").rstrip("/")
WS = BASE.replace("https://", "wss://").replace("http://", "ws://")

# Это интеграционные тесты: им нужен живой сервер и PostgreSQL. Под pytest
# они пропускаются, чтобы обычный прогон не зависел от окружения. Прямой
# запуск файла (python backend/tests/test_account_delete.py) работает как раньше.
pytestmark = pytest.mark.skipif(
    os.getenv("MESSENGER_TEST_RUN_INTEGRATION") != "1",
    reason="нужен запущенный сервер; задайте MESSENGER_TEST_RUN_INTEGRATION=1",
)


def api(method: str, path: str, body: dict | None = None, user_id: int | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header("Content-Type", "application/json; charset=utf-8")
    if user_id:
        r.add_header("X-User-ID", str(user_id))
    with urllib.request.urlopen(r, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def register_and_login(nickname_suffix: str = "") -> dict:
    # Уникальный хвост: тесты можно запускать повторно, в том числе после
    # успешного удаления аккаунта (войти под ним уже не получится).
    uname = f"test{nickname_suffix}_{uuid.uuid4().hex[:8]}"
    api("POST", "/api/register", {"username": uname, "password": "pw123456"})
    resp = api("POST", "/api/login", {"username": uname, "password": "pw123456"})
    return resp[1]


def delete_account(user_id: int):
    # Подтверждение спрашивает интерфейс, поэтому телу запроса здесь нечего
    # передавать: достаточно действующего токена.
    return api("POST", "/api/account/delete", user_id=user_id)


def test_delete_account_flow():
    """Полный сценарий: регистрация → удаление → вход невозможен → данные в группе сохраняются."""
    # --- Регистрируем двух пользователей ---
    a = register_and_login("a")
    b = register_and_login("b")

    # --- Создаём личный чат и шлём сообщения ---
    chat = api("POST", "/api/chats", {"username": b["username"][1:]}, user_id=a["user_id"])[1]
    assert chat["id"] > 0

    api("POST", "/api/messages", {"chat_id": chat["id"], "text": "Привет, Боб!"}, user_id=a["user_id"])
    api("POST", "/api/messages", {"chat_id": chat["id"], "text": "Привет, Алиса!"}, user_id=b["user_id"])

    # --- Удаляем аккаунт Алисы ---
    status, body = delete_account(a["user_id"])
    assert status == 200
    assert body["status"] == "deletion_scheduled"
    assert body["user_id"] == a["user_id"]

    # --- Удалённый аккаунт больше недоступен ---
    try:
        api("GET", "/api/me", user_id=a["user_id"])
        assert False, "Ожидалась ошибка 401"
    except urllib.error.HTTPError as e:
        assert e.code == 401

    # --- Вход невозможен (такая же ошибка, как при неверном пароле) ---
    try:
        api("POST", "/api/login", {"username": a["username"][1:], "password": "pw123456"})
        assert False, "Ожидалась ошибка 401"
    except urllib.error.HTTPError as e:
        assert e.code == 401

    # --- Аккаунт не виден в списке пользователей ---
    users = api("GET", "/api/users", user_id=b["user_id"])[1]
    usernames = [u["username"] for u in users]
    assert a["username"] not in usernames

    # --- Боб по-прежнему видит чат, сообщения Алисы отображаются как «Удалённый пользователь» ---
    chats_list = api("GET", "/api/chats", user_id=b["user_id"])[1]["chats"]
    bob_chat = next(c for c in chats_list if c["id"] == chat["id"])
    assert bob_chat["title"] == "Удалённый пользователь"

    messages = api("GET", f"/api/messages/{chat['id']}", user_id=b["user_id"])[1]
    # Первое сообщение от Алисы — отправитель отображается как удалённый
    alice_msgs = [m for m in messages if m["sender_id"] == a["user_id"]]
    assert len(alice_msgs) == 1
    assert alice_msgs[0]["sender_nickname"] == "Удалённый пользователь"
    assert alice_msgs[0]["text"] == "Привет, Боб!"

    print("test_delete_account_flow: OK")


async def test_websocket_disconnected_on_delete():
    """При удалении аккаунта все WS-соединения пользователя разрываются."""
    a = register_and_login("ws")

    async with websockets.connect(f"{WS}/ws/{a['user_id']}") as sock:
        await asyncio.sleep(0.5)

        # При подключении сервер присылает presence о самом пользователе:
        # так синхронизируются его вкладки. Вычитываем стартовые события,
        # иначе они маскируют закрытие сокета после удаления.
        while True:
            try:
                await asyncio.wait_for(sock.recv(), timeout=0.3)
            except asyncio.TimeoutError:
                break

        # Удаляем аккаунт — соединение должно закрыться, а не остаться висеть
        delete_account(a["user_id"])

        try:
            msg = await asyncio.wait_for(sock.recv(), timeout=5)
            raise AssertionError(f"WS не закрыт после удаления, получено: {msg}")
        except asyncio.TimeoutError:
            raise AssertionError("WS не закрыт после удаления (таймаут)")
        except ConnectionClosed:
            pass

    print("test_websocket_disconnected_on_delete: OK")


async def test_ws_rejects_deleted_user():
    """Удалённый пользователь не может установить WS-соединение по прежнему идентификатору."""
    a = register_and_login("ws2")

    delete_account(a["user_id"])

    # Соединение должно быть либо отклонено при handshake, либо сразу закрыто.
    # Открытый сокет (в том числе молчащий) — ошибка.
    connected = False
    try:
        async with websockets.connect(f"{WS}/ws/{a['user_id']}") as sock:
            connected = True
            try:
                msg = await asyncio.wait_for(sock.recv(), timeout=2)
            except ConnectionClosed:
                connected = False
            else:
                raise AssertionError(f"Удалённый пользователь получил сообщение по WS: {msg}")
    except AssertionError:
        raise
    except Exception:
        # Handshake отклонён (403) — ожидаемо
        pass

    assert not connected, "WS-соединение для удалённого пользователя осталось открытым"
    print("test_ws_rejects_deleted_user: OK")


def test_login_with_deleted_user_401():
    """Удалённый пользователь не может войти — 401 без раскрытия деталей."""
    a = register_and_login("login")

    delete_account(a["user_id"])

    # Ошибка та же, что и при неверном пароле
    try:
        api("POST", "/api/login", {"username": a["username"][1:], "password": "pw123456"})
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 401
        detail = json.loads(e.read().decode("utf-8"))["detail"]
        assert detail == "Неверный username или пароль"

    print("test_login_with_deleted_user_401: OK")


if __name__ == "__main__":
    test_delete_account_flow()
    test_login_with_deleted_user_401()
    asyncio.run(test_websocket_disconnected_on_delete())
    asyncio.run(test_ws_rejects_deleted_user())
    print("\nВсе тесты прошли!")
