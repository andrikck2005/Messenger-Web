// HTTP-клиент: все запросы к FastAPI в одном месте.

import { CONFIG } from "./config.js";
import { Realtime } from "./realtime.js";
import { Session } from "./session.js";

// Серверные тексты тоже показываем по-русски, не меняя API.
function localizeErrorMessage(message) {
    return String(message)
        .replace("Этот username уже занят", "Это имя пользователя уже занято")
        .replace("Неверный username или пароль", "Неверное имя пользователя или пароль")
        .replace("Пользователь с таким username не найден", "Пользователь с таким именем пользователя не найден")
        .replace("Введите username", "Введите имя пользователя")
        .replace("Пишите username без символа @", "Пишите имя пользователя без символа @")
        .replace("Username не может быть длиннее", "Имя пользователя не может быть длиннее")
        .replace("Username: только", "Имя пользователя: только")
        .replace("Введите nickname", "Введите имя")
        .replace("Пишите nickname без символа @", "Пишите имя без символа @")
        .replace("Nickname не может быть длиннее", "Имя не может быть длиннее")
        .replace("Nickname: только", "Имя: только");
}

async function createVideoThumbnail(file) {
    const objectUrl = URL.createObjectURL(file);
    const video = document.createElement("video");
    video.preload = "auto";
    video.muted = true;
    video.playsInline = true;
    const metadataReady = new Promise((resolve, reject) => {
        video.addEventListener("loadedmetadata", resolve, { once: true });
        video.addEventListener("error", () => reject(new Error("Не удалось прочитать видео")), { once: true });
    });
    video.src = objectUrl;

    try {
        await metadataReady;
        if (!video.videoWidth || !video.videoHeight) {
            throw new Error("Не удалось получить превью видео");
        }
        const targetTime = Math.min(0.15, Math.max(0, (video.duration || 0) * 0.03));
        if (targetTime > 0) {
            await new Promise((resolve, reject) => {
                video.addEventListener("seeked", resolve, { once: true });
                video.addEventListener("error", () => reject(new Error("Не удалось подготовить превью видео")), { once: true });
                video.currentTime = targetTime;
            });
        } else {
            await new Promise((resolve, reject) => {
                if (video.readyState >= 2) return resolve();
                video.addEventListener("loadeddata", resolve, { once: true });
                video.addEventListener("error", () => reject(new Error("Не удалось подготовить превью видео")), { once: true });
            });
        }

        const scale = Math.min(1, 640 / video.videoWidth);
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
        canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
        const context = canvas.getContext("2d");
        if (!context) throw new Error("Не удалось создать превью видео");
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
        return await new Promise((resolve, reject) => {
            canvas.toBlob(
                (blob) => blob ? resolve(blob) : reject(new Error("Не удалось сохранить превью видео")),
                "image/jpeg",
                0.82
            );
        });
    } finally {
        video.removeAttribute("src");
        video.load();
        URL.revokeObjectURL(objectUrl);
    }
}

export const API = {
    async request(url, options = {}) {
        // auth: false — запрос без токена (вход и регистрация): чужой 401
        // не должен трогать активную сессию.
        const { auth = true, ...fetchOptions } = options;
        const headers = {};
        // FormData: Content-Type с boundary браузер выставляет сам, вручную
        // его задавать нельзя — иначе сервер не разберёт multipart.
        if (!(fetchOptions.body instanceof FormData)) {
            headers["Content-Type"] = "application/json";
        }
        const token = auth ? Session.token() : null;
        if (token) headers["Authorization"] = `Bearer ${token}`;

        const response = await fetch(CONFIG.API_BASE + url, {
            // Данные чатов меняются постоянно. Без этого браузер может отдать
            // список из HTTP-кэша при возврате назад — например, со старым
            // числом непрочитанных.
            cache: "no-store",
            headers,
            ...fetchOptions,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            // Токен протух — убираем только этот аккаунт и возвращаем на вход.
            // Ответ 401 на запрос без токена (неверный пароль) — обычная ошибка.
            if (response.status === 401 && token) Session.expire(token);
            throw new Error(localizeErrorMessage(data.detail || `HTTP ${response.status}`));
        }
        return data;
    },

    register(username, password) {
        return this.request("/api/register", {
            method: "POST",
            auth: false,
            body: JSON.stringify({ username, password })
        });
    },

    login(username, password) {
        return this.request("/api/login", {
            method: "POST",
            auth: false,
            body: JSON.stringify({ username, password })
        });
    },

    getUsers() {
        return this.request("/api/users");
    },

    searchUsers(query) {
        return this.request(`/api/users?q=${encodeURIComponent(query)}`);
    },

    getUser(userId) {
        return this.request(`/api/users/${userId}`);
    },

    getContacts() {
        return this.request("/api/contacts");
    },

    addContact(username) {
        return this.request("/api/contacts", {
            method: "POST",
            body: JSON.stringify({ username })
        });
    },

    getChats() {
        return this.request("/api/chats");
    },

    // Поиск по всей истории: сервер возвращает чаты с фрагментами сообщений.
    searchChats(query) {
        return this.request(`/api/chats/search?q=${encodeURIComponent(query)}`);
    },

    getPresence() {
        return this.request("/api/presence");
    },

    createChat(username) {
        return this.request("/api/chats", {
            method: "POST",
            body: JSON.stringify({ username })
        });
    },

    createGroup(name, userIds) {
        return this.request("/api/chats/group", {
            method: "POST",
            body: JSON.stringify({ name, user_ids: userIds })
        });
    },

    createChannel(name) {
        return this.request("/api/chats/channels", {
            method: "POST",
            body: JSON.stringify({ name })
        });
    },

    // Каталог каналов: поиск по названию, подписка не требуется
    getChannels(query = "") {
        const suffix = query ? `?query=${encodeURIComponent(query)}` : "";
        return this.request(`/api/chats/channels${suffix}`);
    },

    getChannel(chatId) {
        return this.request(`/api/chats/channels/${chatId}`);
    },

    subscribeChannel(chatId) {
        return this.request(`/api/chats/${chatId}/subscribe`, { method: "POST" });
    },

    unsubscribeChannel(chatId) {
        return this.request(`/api/chats/${chatId}/subscribe`, { method: "DELETE" });
    },

    // Закрепление чата — личная настройка: порядок в списке меняется только
    // у текущего пользователя.
    pinChat(chatId) {
        return this.request(`/api/chats/${chatId}/pin`, { method: "POST" });
    },

    unpinChat(chatId) {
        return this.request(`/api/chats/${chatId}/pin`, { method: "DELETE" });
    },

    // «Без звука»: push по чату выключен, бейдж непрочитанных остаётся.
    muteChat(chatId) {
        return this.request(`/api/chats/${chatId}/mute`, { method: "POST" });
    },

    unmuteChat(chatId) {
        return this.request(`/api/chats/${chatId}/mute`, { method: "DELETE" });
    },

    // Убирает чат из списка; новое сообщение вернёт его обратно.
    deleteChat(chatId) {
        return this.request(`/api/chats/${chatId}`, { method: "DELETE" });
    },

    getPinnedMessage(chatId) {
        return this.request(`/api/chats/${chatId}/pinned`);
    },

    pinMessage(messageId) {
        return this.request(`/api/messages/${messageId}/pin`, { method: "POST" });
    },

    unpinMessage(messageId) {
        return this.request(`/api/messages/${messageId}/pin`, { method: "DELETE" });
    },

    // Уникальный просмотр поста канала: повторный вызов счётчик не меняет
    viewMessage(messageId) {
        return this.request(`/api/messages/${messageId}/view`, { method: "POST" });
    },

    getChatMembers(chatId) {
        return this.request(`/api/chats/${chatId}/members`);
    },

    addChatMember(chatId, userId) {
        return this.request(`/api/chats/${chatId}/members`, {
            method: "POST",
            body: JSON.stringify({ user_id: userId })
        });
    },

    removeChatMember(chatId, userId) {
        return this.request(`/api/chats/${chatId}/members/${userId}`, {
            method: "DELETE"
        });
    },

    updateChat(chatId, data = {}) {
        // PATCH принимает multipart: так одним запросом можно передать
        // и новое название, и файл аватара.
        const form = new FormData();
        if (data.name !== undefined && data.name !== null) {
            form.append("name", data.name);
        }
        if (data.file) form.append("file", data.file);

        return this.request(`/api/chats/${chatId}`, {
            method: "PATCH",
            body: form
        });
    },

    // История постранично: без beforeId — последние сообщения, с ним — более старые.
    getMessages(chatId, { limit = 50, beforeId = null } = {}) {
        const params = new URLSearchParams({ limit: String(limit) });
        if (beforeId !== null && beforeId !== undefined) {
            params.set("before_id", String(beforeId));
        }
        return this.request(`/api/messages/${chatId}?${params}`);
    },

    markDelivered(chatId, messageId) {
        return this.request(`/api/chats/${chatId}/delivered`, {
            method: "POST",
            body: JSON.stringify({ message_id: messageId })
        });
    },

    markRead(chatId, messageId) {
        return this.request(`/api/chats/${chatId}/read`, {
            method: "POST",
            body: JSON.stringify({ message_id: messageId })
        });
    },

    getMessageReaders(messageId) {
        return this.request(`/api/messages/${messageId}/readers`);
    },

    toggleReaction(messageId, emoji) {
        return this.request(`/api/messages/${messageId}/reaction`, {
            method: "POST",
            body: JSON.stringify({ emoji })
        });
    },

    getMessageReactions(messageId) {
        return this.request(`/api/messages/${messageId}/reactions`);
    },

    getMessageComments(messageId) {
        return this.request(`/api/messages/${messageId}/comments`);
    },

    sendMessageComment(messageId, text) {
        return this.request(`/api/messages/${messageId}/comments`, {
            method: "POST",
            body: JSON.stringify({ text })
        });
    },

    sendMessage(chatId, text, replyToId = null) {
        const payload = { chat_id: chatId, text };
        if (replyToId) payload.reply_to_id = replyToId;
        return this.request("/api/messages", {
            method: "POST",
            body: JSON.stringify(payload)
        }).then((msg) => {
            // Сообщение уже показано по ответу, а сервер разошлёт его же по сокету.
            // Помечаем как увиденное, чтобы Realtime не показал его второй раз.
            Realtime.markSeen(msg.id);
            return msg;
        });
    },

    editMessage(messageId, text, file = null) {
        // multipart нужен и для текста: так одним запросом можно заменить фото.
        const form = new FormData();
        form.append("text", text || "");
        if (file) form.append("file", file);

        return this.request(`/api/messages/${messageId}`, {
            method: "PATCH",
            body: form
        });
    },

    deleteMessage(messageId) {
        return this.request(`/api/messages/${messageId}`, { method: "DELETE" });
    },

    deleteMessages(messageIds) {
        return this.request("/api/messages/batch-delete", {
            method: "POST",
            body: JSON.stringify({ message_ids: messageIds })
        });
    },

    forwardMessages(messageIds, chatIds, keepReply = false) {
        return this.request("/api/messages/forward", {
            method: "POST",
            body: JSON.stringify({
                message_ids: messageIds,
                chat_ids: chatIds,
                keep_reply: Boolean(keepReply)
            })
        }).then((messages) => {
            for (const msg of messages) Realtime.markSeen(msg.id);
            return messages;
        });
    },

    // До 5 фото одним сообщением. Для одного файла оставляем старое поле
    // `file`: так запрос понимает и прежняя версия сервера.
    uploadImages(chatId, files, caption = "", replyToId = null) {
        const form = new FormData();
        form.append("chat_id", chatId);
        const list = Array.from(files || []);
        if (list.length === 1) {
            form.append("file", list[0]);
        } else {
            for (const file of list) form.append("files", file);
        }
        if (caption) form.append("caption", caption);
        if (replyToId) form.append("reply_to_id", replyToId);

        return this.request("/api/messages/upload", {
            method: "POST",
            body: form
        }).then((msg) => {
            // Как и у текстового сообщения: своё не показываем дважды
            Realtime.markSeen(msg.id);
            return msg;
        });
    },

    uploadImage(chatId, file, caption = "", replyToId = null) {
        return this.uploadImages(chatId, [file], caption, replyToId);
    },

    // Голосовое сообщение: файл записи и длительность в секундах.
    uploadVoice(chatId, blob, duration, replyToId = null) {
        const form = new FormData();
        form.append("chat_id", chatId);
        const type = String(blob?.type || "");
        const extension = type.includes("ogg")
            ? "ogg"
            : type.includes("mp4")
            ? "m4a"
            : "webm";
        form.append("file", blob, `voice.${extension}`);
        form.append("duration", String(Math.max(1, Math.round(duration))));
        if (replyToId) form.append("reply_to_id", replyToId);

        return this.request("/api/messages/voice", {
            method: "POST",
            body: form
        }).then((msg) => {
            Realtime.markSeen(msg.id);
            return msg;
        });
    },

    // Видеосообщение-кружок: файл записи и длительность в секундах.
    uploadVideoNote(chatId, blob, duration, replyToId = null) {
        const form = new FormData();
        form.append("chat_id", chatId);
        const type = String(blob?.type || "");
        const extension = type.includes("mp4")
            ? "mp4"
            : type.includes("ogg")
            ? "ogv"
            : "webm";
        form.append("file", blob, `video_note.${extension}`);
        form.append("duration", String(Math.max(1, Math.round(duration))));
        if (replyToId) form.append("reply_to_id", replyToId);

        return this.request("/api/messages/video-note", {
            method: "POST",
            body: form
        }).then((msg) => {
            Realtime.markSeen(msg.id);
            return msg;
        });
    },

    // Обычная музыка: файл хранится отдельно от голосовых сообщений.
    uploadMusic(chatId, file, replyToId = null) {
        const form = new FormData();
        form.append("chat_id", chatId);
        form.append("file", file, file.name || "audio");
        if (replyToId) form.append("reply_to_id", replyToId);
        return this.request("/api/messages/music", {
            method: "POST",
            body: form
        }).then((msg) => {
            Realtime.markSeen(msg.id);
            return msg;
        });
    },

    // Видео получает небольшой JPEG-кадр для отображения в истории без загрузки ролика.
    async uploadVideo(chatId, file, replyToId = null) {
        const thumbnail = await createVideoThumbnail(file);
        const form = new FormData();
        form.append("chat_id", chatId);
        form.append("file", file, file.name || "video");
        form.append("thumbnail", thumbnail, "video-thumbnail.jpg");
        if (replyToId) form.append("reply_to_id", replyToId);
        const msg = await this.request("/api/messages/video", {
            method: "POST",
            body: form
        });
        Realtime.markSeen(msg.id);
        return msg;
    },

    uploadAvatar(file) {
        const form = new FormData();
        form.append("file", file);

        return this.request("/api/accounts/avatar", {
            method: "POST",
            body: form
        });
    },

    uploadWallpaper(file) {
        const form = new FormData();
        form.append("file", file);

        return this.request("/api/accounts/wallpaper", {
            method: "POST",
            body: form
        });
    },

    getMe() {
        return this.request("/api/me");
    },

    updateMe(data) {
        return this.request("/api/me", {
            method: "PATCH",
            body: JSON.stringify(data)
        });
    },

    getWebPushKey() {
        return this.request("/api/push/web/key");
    },

    registerWebPush(subscription) {
        return this.request("/api/push/web", {
            method: "POST",
            body: JSON.stringify(subscription)
        });
    },

    unregisterWebPush(endpoint) {
        return this.request("/api/push/web", {
            method: "DELETE",
            body: JSON.stringify({ endpoint })
        });
    },

    deleteAccount() {
        return this.request("/api/account/delete", { method: "POST" });
    }
};
