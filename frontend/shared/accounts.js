// Реестр аккаунтов на устройстве: список входов и мгновенное переключение.
//
// Активный user_id и записи всех аккаунтов лежат в localStorage под ключом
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

        // Удаляем токены из старого формата реестра: аккаунт теперь хранится
        // только как локально выбранный публичный user_id и данные профиля.
        const registry = {};
        for (const account of Object.values(parsed)) {
            if (!account || typeof account !== "object") continue;
            const userId = Number(account.user_id);
            if (!Number.isFinite(userId) || userId <= 0) continue;
            registry[String(userId)] = makeRecord(userId, account);
        }
        if (JSON.stringify(parsed) !== JSON.stringify(registry)) {
            localStorage.setItem(STORAGE.ACCOUNTS, JSON.stringify(registry));
        }
        return registry;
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
        username: String(data.username || ""),
        nickname: String(data.nickname || ""),
        avatar_url: String(data.avatar_url || ""),
        last_used_at: Number(data.last_used_at) || Date.now()
    };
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
        if (!id) return;
        const registry = {};
        registry[String(id)] = makeRecord(id, {
            username: localStorage.getItem(STORAGE.USERNAME) || "",
            nickname: localStorage.getItem(STORAGE.NICKNAME) || "",
            avatar_url: localStorage.getItem(STORAGE.AVATAR) || ""
        });
        writeRegistry(registry);
    },

    // Запоминает вход: новый аккаунт добавляется, повторный вход обновляет профиль.
    remember(data) {
        const userId = Number(data.user_id);
        if (!Number.isFinite(userId) || userId <= 0) return;

        const registry = readRegistry();
        const previous = registry[String(userId)] || {};
        registry[String(userId)] = makeRecord(userId, {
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
        if (!record) return false;

        localStorage.removeItem("messenger_token");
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

    isExpired() {
        return false;
    }
};
