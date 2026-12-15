// Панель информации о собеседнике (десктоп): часть раскладки чата.
// При открытии сужает окно переписки влево, пользователь может
// продолжать общаться. Данные — через GET /api/users/{id}.
// WebSocket и отправка сообщений не затрагиваются.

import { API } from "../shared/api.js";
import { UI } from "../shared/ui.js";

export const PeerInfo = {
    panel: null,

    init() {
        this.panel = document.getElementById("peer-info");

        document.getElementById("peer-info-close").onclick = () => this.close();

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && this.isOpen()) this.close();
        });
    },

    isOpen() {
        return this.panel.classList.contains("open");
    },

    // peerUsername — логин собеседника с «@» (из списка чатов).
    // fallback — то, что уже известно без запроса к серверу: ник и аватар из чата.
    async open(peerUsername, { nickname = "", avatarUrl = "" } = {}) {
        let user = null;
        try {
            const users = await API.searchUsers(peerUsername);
            const match = users.find(
                (u) => u.username.replace(/^@/, "").toLowerCase()
                    === peerUsername.replace(/^@/, "").toLowerCase()
            ) || users[0];
            if (match) user = await API.getUser(match.id);
        } catch (err) {
            // Собеседник мог удалить аккаунт — покажем то, что есть из списка чатов.
            user = null;
        }
        this.show(user, { nickname, avatarUrl });
    },

    // Профиль по id: нужен для перехода по нику автора в группе, где
    // username может быть не под рукой, а sender_id уже есть в сообщении.
    async openById(userId, { nickname = "", avatarUrl = "" } = {}) {
        let user = null;
        try {
            user = await API.getUser(userId);
        } catch (err) {
            // Аккаунт мог быть удалён — покажем известный ник из сообщения.
            user = null;
        }
        this.show(user, { nickname, avatarUrl });
    },

    show(user, fallback) {
        this.render(user, fallback);

        this.panel.classList.add("open");
        this.panel.setAttribute("aria-hidden", "false");
        document.getElementById("chat-main").classList.add("with-panel");
        document.getElementById("peer-info-close").focus();
    },

    render(user, fallback) {
        const nickname = (user && user.nickname) || fallback.nickname || "Собеседник";
        document.getElementById("peer-info-name").textContent = nickname;
        UI.setAvatar(
            document.getElementById("peer-info-avatar"),
            nickname,
            (user && user.avatar_url) || fallback.avatarUrl || null
        );

        const usernameEl = document.getElementById("peer-info-username");
        const username = user ? user.username : "";
        usernameEl.textContent = username || "—";

        const bioEl = document.getElementById("peer-info-bio");
        if (user && user.bio) {
            bioEl.textContent = user.bio;
            bioEl.hidden = false;
        } else {
            bioEl.textContent = "";
            bioEl.hidden = true;
        }

        const birthEl = document.getElementById("peer-info-birth");
        if (user && user.birth_date) {
            // Дата рождения приходит без времени: без T00:00:00 браузер
            // считает её UTC и в западных часовых поясах сдвигает на день.
            birthEl.textContent = new Date(`${user.birth_date}T00:00:00`).toLocaleDateString("ru-RU", {
                day: "numeric",
                month: "long",
                year: "numeric"
            });
            birthEl.hidden = false;
        } else {
            birthEl.textContent = "";
            birthEl.hidden = true;
        }
    },

    close() {
        if (!this.isOpen()) return;
        this.panel.classList.remove("open");
        this.panel.setAttribute("aria-hidden", "true");
        document.getElementById("chat-main").classList.remove("with-panel");
    }
};
