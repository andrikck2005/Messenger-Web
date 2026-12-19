// Реестр аккаунтов на устройстве: список входов и мгновенное переключение.
//
// Активные ключи сессии (messenger_token и остальные) остаются прежними,
// а записи всех аккаунтов лежат рядом в localStorage под ключом
// messenger_accounts. Переключение — локальная подмена активных ключей,
// без запроса к серверу и без пароля.

import { CONFIG } from "./config.js";

const STORAGE = CONFIG.STORAGE;

function readRegistry() {
    try {
        const raw = localStorage.getItem(STORAGE.ACCOUNTS);
        if (!raw) return {};
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
        return parsed;
    } catch (err) {
        return {};
    }
}

function writeRegistry(registry) {
    try {
        localStorage.setItem(STORAGE.ACCOUNTS, JSON.stringify(registry));
    } catch (err) {
        // Хранилище переполнено или недоступно — работаем без реестра.
    }
}

function makeRecord(userId, data) {
    const id = Number(userId);
    return {
        user_id: id,
        token: String(data.token || data.access_token || ""),
        username: String(data.username || ""),
        nickname: String(data.nickname || ""),
        avatar_url: String(data.avatar_url || ""),
        last_used_at: Number(data.last_used_at) || Date.now()
    };
}

// Срок жизни JWT известен из поля exp. Подпись на клиенте не проверяем:
// она нужна только чтобы заранее подсказать «сессия истекла».
function tokenExpired(token) {
    try {
        const part = String(token || "").split(".")[1];
        if (!part) return false;
        const base64 = part.replace(/-/g, "+").replace(/_/g, "/");
        const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
        const binary = atob(padded);
        const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
        const payload = JSON.parse(new TextDecoder().decode(bytes));
        return typeof payload.exp === "number" && payload.exp * 1000 <= Date.now();
    } catch (err) {
        return false;
    }
}

export const Accounts = {
    // Сначала недавно использованные. Заодно переносит активную сессию
    // старых пользователей в реестр, если его ещё не было.
    list() {
        this.ensureActive();
        const registry = readRegistry();
        return Object.values(registry)
            .filter((account) => (
                account
                && typeof account === "object"
                && Number(account.user_id) > 0
                && account.token
            ))
            .sort((a, b) => (Number(b.last_used_at) || 0) - (Number(a.last_used_at) || 0));
    },

    activeId() {
        const id = Number(localStorage.getItem(STORAGE.USER_ID));
        return Number.isFinite(id) && id > 0 ? id : 0;
    },

    get(userId) {
        const id = Number(userId);
        if (!Number.isFinite(id) || id <= 0) return null;
        const record = readRegistry()[String(id)];
        return record && typeof record === "object" ? record : null;
    },

    ensureActive() {
        if (localStorage.getItem(STORAGE.ACCOUNTS) !== null) return;
        const id = this.activeId();
        const token = localStorage.getItem(STORAGE.TOKEN);
        if (!id || !token) return;
        const registry = {};
        registry[String(id)] = makeRecord(id, {
            token,
            username: localStorage.getItem(STORAGE.USERNAME) || "",
            nickname: localStorage.getItem(STORAGE.NICKNAME) || "",
            avatar_url: localStorage.getItem(STORAGE.AVATAR) || ""
        });
        writeRegistry(registry);
    },

    // Запоминает вход: новый аккаунт добавляется, повторный вход обновляет токен.
    remember(data) {
        const userId = Number(data.user_id);
        const token = String(data.access_token || data.token || "");
        if (!Number.isFinite(userId) || userId <= 0 || !token) return;

        const registry = readRegistry();
        const previous = registry[String(userId)] || {};
        registry[String(userId)] = makeRecord(userId, {
            token,
            username: data.username ?? previous.username ?? "",
            nickname: data.nickname ?? previous.nickname ?? "",
            avatar_url: data.avatar_url ?? previous.avatar_url ?? "",
            last_used_at: Date.now()
        });
        writeRegistry(registry);
    },

    updateActiveIdentity(username, nickname) {
        const record = this.get(this.activeId());
        if (!record) return;
        record.username = String(username || "");
        record.nickname = String(nickname || "");
        const registry = readRegistry();
        registry[String(record.user_id)] = record;
        writeRegistry(registry);
    },

    updateActiveAvatar(avatarUrl) {
        const record = this.get(this.activeId());
        if (!record) return;
        record.avatar_url = String(avatarUrl || "");
        const registry = readRegistry();
        registry[String(record.user_id)] = record;
        writeRegistry(registry);
    },

    remove(userId) {
        const id = Number(userId);
        const registry = readRegistry();
        if (!registry[String(id)]) return false;
        delete registry[String(id)];
        writeRegistry(registry);
        return true;
    },

    // Делает запись активной: подменяет ключи сессии и поднимает аккаунт
    // в начало списка. После этого страница перезагружается.
    activate(userId) {
        const record = this.get(userId);
        if (!record || !record.token) return false;

        localStorage.setItem(STORAGE.TOKEN, record.token);
        localStorage.setItem(STORAGE.USER_ID, String(record.user_id));
        localStorage.setItem(STORAGE.USERNAME, record.username || "");
        localStorage.setItem(STORAGE.NICKNAME, record.nickname || "");
        localStorage.setItem(STORAGE.AVATAR, record.avatar_url || "");

        const registry = readRegistry();
        record.last_used_at = Date.now();
        registry[String(record.user_id)] = record;
        writeRegistry(registry);
        return true;
    },

    isExpired(account) {
        return Boolean(account) && tokenExpired(account.token);
    }
};
