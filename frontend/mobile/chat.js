// Мобильная версия: один чат на весь экран. Открывается как chat.html?id=N,
// где -1 — виртуальное «Избранное».

import { API } from "../shared/api.js";
import { ComposerAttachments } from "../shared/composer-attachments.js";
import { CONFIG, PATHS } from "../shared/config.js";
import { ContactSuggestion } from "../shared/contact-suggestion.js";
import { Preferences } from "../shared/preferences.js";
import { Presence } from "../shared/presence.js";
import { Realtime } from "../shared/realtime.js";
import { Session } from "../shared/session.js";
import { UI } from "../shared/ui.js";
import { VoiceRecorder } from "../shared/voice-recorder.js";
import { WebPush } from "../shared/web-push.js";
import { GroupInfo } from "../shared/group-info.js";
import { ChannelBar, ChannelInfo } from "../shared/channels.js";
import { MessageComments } from "../shared/comments.js";
import {
    appendIncoming,
    appendMessage,
    loadMessageHistory,
    sendWithPreview,
    MESSAGE_CLASSES,
    Receipts,
    updateMessageStatuses,
    updateMessageViews
} from "../shared/messages.js";
import { MessageActions } from "../shared/message-actions.js";
import { PinnedMessage } from "../shared/pinned-message.js";

export const MobileChat = {
    chatId: null,
    peerUsername: null,
    peerAvatarUrl: null,
    peerIsContact: false,
    chatType: "private",
    chatMembersCount: null,
    chatAvatarUrl: null,
    chatSubscribed: false,
    chatOwnerId: null,
    // Событие о прочтении может прийти раньше ответа на отправку — применим
    // отметки после того, как сообщение появится в DOM.
    statusDelivered: 0,
    statusRead: 0,
    statusReceipts: null,

    async init() {
        if (!Session.requireAuth()) return;

        MessageComments.init();
        Preferences.applyAll();
        WebPush.sync();

        // Без id (например, заход вручную) — возвращаем к списку
        const raw = new URLSearchParams(window.location.search).get("id");
        const parsed = Number(raw);
        if (raw === null || !Number.isInteger(parsed)) {
            window.location.replace(PATHS.MOBILE_CHATS);
            return;
        }
        this.chatId = parsed;

        MessageActions.init({
            mode: "mobile",
            classes: MESSAGE_CLASSES.mobile,
            getChatId: () => this.chatId,
            onChanged: () => {},
            onBeginEdit: () => ComposerAttachments.clear()
        });
        ComposerAttachments.init({
            isEditing: () => MessageActions.isEditing(),
            onEditImage: (file) => MessageActions.setEditImage(file)
        });
        PinnedMessage.init({
            onJump: (messageId) => MessageActions.jumpToMessage(messageId)
        });

        document.getElementById("back-btn").onclick = () => window.location.href = PATHS.MOBILE_CHATS;
        document.getElementById("message-form").onsubmit = (e) => this.sendMessage(e);
        const messageInput = document.getElementById("message-input");
        if (messageInput) {
            messageInput.addEventListener("input", () => {
                // Во время правки не затираем черновик нового сообщения
                if (!MessageActions.isEditing()) {
                    this.saveDraft(this.chatId, messageInput.value);
                    if (messageInput.value.trim()) {
                        Realtime.sendTyping(this.chatId);
                    }
                }
                this.resizeInput(messageInput);
            });
            messageInput.addEventListener("keydown", (e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    document.getElementById("message-form").requestSubmit();
                }
            });
        }
        const attachMenu = document.getElementById("attach-menu");
        document.getElementById("attach-btn").onclick = () =>
            attachMenu.classList.toggle("hidden");
        attachMenu.querySelectorAll("[data-attach-kind]").forEach((button) => {
            button.onclick = () => {
                attachMenu.classList.add("hidden");
                const kind = button.dataset.attachKind;
                document.getElementById(
                    kind === "image" ? "image-input"
                        : kind === "video" ? "video-input" : "music-input"
                ).click();
            };
        });
        document.getElementById("image-input").onchange = (e) =>
            this.addImages(e.target);
        document.getElementById("video-input").onchange = (e) =>
            this.sendMediaFile(e.target, "video");
        document.getElementById("music-input").onchange = (e) =>
            this.sendMediaFile(e.target, "music");
        VoiceRecorder.init({
            canRecord: () =>
                this.chatId !== null
                && !MessageActions.isEditing()
                && ComposerAttachments.files().length === 0
                && (this.chatType !== "channel"
                    || this.chatOwnerId === Session.userId()),
            onRecord: (blob, duration) => this.sendVoice(blob, duration),
            onVideoRecord: (blob, duration) => this.sendVideoNote(blob, duration)
        });
        document.getElementById("chat-contact-banner-add").onclick =
            () => this.addPeerToContacts();
        document.getElementById("chat-contact-banner-close").onclick =
            () => this.dismissContactSuggestion();
        document.getElementById("chat-info-btn").onclick = () =>
            this.openInfo();

        GroupInfo.init({
            onChanged: () => this.loadTitle(),
            onRemovedSelf: () => {
                window.location.href = PATHS.MOBILE_CHATS;
            }
        });
        ChannelInfo.init({
            onChanged: () => this.loadTitle()
        });
        ChannelBar.init({
            onChanged: () => this.loadTitle()
        });

        document.getElementById("peer-info-close").onclick = () =>
            this.closePeerInfo();
        document.querySelector(".m-peer-info-backdrop").onclick = () =>
            this.closePeerInfo();

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && this.isPeerInfoOpen()) this.closePeerInfo();
        });

        // Собеседник пишет — сообщение появляется здесь без перезагрузки
        Realtime.connect(
            (msg) => this.onIncoming(msg),
            (status) => this.onStatus(status)
        );
        Presence.init();

        // Вернулись на вкладку — всё, что пришло в открытый чат, стало прочитано
        document.addEventListener("visibilitychange", () => {
            if (document.visibilityState === "visible") {
                this.markCurrentChatRead();
            }
        });

        // Аватарку собеседника обновили — перечитываем данные чата
        document.addEventListener("messenger:avatar-updated", () => this.loadTitle());
        // Группу переименовали, сменили аватар или состав участников
        document.addEventListener("messenger:chat-updated", (event) => {
            const data = event.detail || {};
            if (Number(data.chat_id) === this.chatId) {
                MessageActions.onChatUpdated(this.chatId);
            }
            this.loadTitle();
        });
        document.addEventListener("messenger:presence", (event) => {
            const data = event.detail || {};
            if (!data.online && data.last_seen_at === null) {
                MessageActions.onAccountDeleted();
            }
        });
        document.addEventListener("messenger:message-edited", (event) => {
            MessageActions.onMessageEdited(event.detail || {});
        });
        document.addEventListener("messenger:message-deleted", (event) => {
            MessageActions.onMessageDeleted(event.detail || {});
        });
        document.addEventListener("messenger:message-reactions", (event) => {
            MessageActions.onMessageReactions(event.detail || {});
        });
        document.addEventListener("messenger:open-sender", (event) => {
            this.openSenderProfile(event.detail || {});
        });

        await this.loadTitle();
        await this.loadMessages();
        const initialInput = document.getElementById("message-input");
        if (initialInput) {
            initialInput.value = this.getDraft(this.chatId);
            this.resizeInput(initialInput);
            initialInput.focus();
        }
    },

    // Параметры общего рендера: мобильные классы, выбор и контекстные действия.
    // В «Избранном» галочки статусов не нужны: там нет собеседника.
    messageOptions() {
        return {
            ...MessageActions.messageOptions(),
            // В группе и канале подписываем чужие сообщения отправителем
            // или названием канала. Переход в профиль — только в группе:
            // подпись канала ведёт на канал, а не на аккаунт владельца.
            showSender: this.chatType === "group" || this.chatType === "channel",
            showSenderForMine: this.chatType === "channel",
            senderClickable: this.chatType === "group",
            groupSenderLabels: this.chatType === "group",
            showComments: this.chatType === "channel",
            onOpenComments: (msg, button) => MessageComments.open(msg, button)
        };
    },

    onIncoming(msg) {
        // В избранное сервер шлёт отправителю, у него chat_id = -1
        if (msg.chat_id !== this.chatId) return;

        const mine = msg.sender_id === Session.userId();
        // Сообщение пришло — гасим индикатор только этого автора:
        // в группе остальные участники могут продолжать печатать.
        if (!mine) Presence.clearTyping(msg.chat_id, msg.sender_id);
        appendIncoming(document.getElementById("messages"), msg, this.messageOptions());
        if (mine) this.applyCachedStatuses();
        if (this.chatType === "channel") {
            // Новый пост — сразу отмечаем уникальный просмотр и обновляем счётчик
            if (!mine) this.markPostViewed(msg.id);
            return;
        }
        if (!mine) {
            // Чат открыт: если вкладка видима — сообщение сразу прочитано
            Receipts.acknowledgeMessage(msg.chat_id, msg.id, true);
        }
    },

    // Просмотр поста канала: сервер не увеличит счётчик повторно
    async markPostViewed(messageId) {
        try {
            const result = await API.viewMessage(messageId);
            updateMessageViews(
                document.getElementById("messages"),
                result.message_id,
                result.views_count
            );
        } catch (err) {
            // Счётчик обновится при следующей загрузке истории
        }
    },

    // Собеседник получил или прочитал наши сообщения — обновляем галочки
    onStatus(status) {
        if (status.chat_id !== this.chatId) return;
        this.statusDelivered = status.last_delivered_message_id || 0;
        this.statusRead = status.last_read_message_id || 0;
        this.statusReceipts = Array.isArray(status.receipts) ? status.receipts : null;
        this.applyCachedStatuses();
        MessageActions.onReceiptsUpdated(status.chat_id);
    },

    applyCachedStatuses() {
        updateMessageStatuses(
            document.getElementById("messages"),
            this.statusDelivered,
            this.statusRead,
            this.statusReceipts
        );
    },

    async markCurrentChatRead() {
        if (this.chatType === "channel") return;
        await Receipts.acknowledgeHistory(
            document.getElementById("messages"),
            this.chatId
        );
    },

    // Заголовок берём из списка чатов — так он всегда совпадает с тем, что видит собеседник.
    // Канал без подписки в списке отсутствует, поэтому его читаем отдельно.
    async loadTitle() {
        const titleEl = document.getElementById("chat-title");
        titleEl.textContent = this.chatId === CONFIG.FAVORITES_CHAT_ID ? "Избранное" : "Чат";
        try {
            const { chats } = await API.getChats();
            const found = chats.find((c) => c.id === this.chatId);
            if (found) {
                this.applyChat(found);
                return;
            }
            if (this.chatId > 0) {
                try {
                    const channel = await API.getChannel(this.chatId);
                    this.applyChat(channel);
                    return;
                } catch (err) {
                    // Ни чата, ни канала — значит, доступа больше нет
                }
            }
            // Чата нет (удалили или с другого устройства) — назад к списку
            window.location.replace(PATHS.MOBILE_CHATS);
        } catch (err) {
            titleEl.textContent = "Чат";
        }
    },

    applyChat(found) {
        const titleEl = document.getElementById("chat-title");
        titleEl.textContent = found.title;
        this.chatType = found.chat_type || "private";
        this.chatMembersCount = found.members_count ?? null;
        this.chatSubscribed = Boolean(found.is_subscribed);
        this.chatOwnerId = found.owner_id ?? null;
        this.peerUsername = this.chatType === "group" || this.chatType === "channel"
            ? null
            : (found.peer_username || null);
        this.chatAvatarUrl = found.avatar_url || null;
        this.peerAvatarUrl = this.chatType === "group" || this.chatType === "channel"
            ? null
            : (found.avatar_url || null);
        this.peerIsContact = Boolean(found.is_contact);
        this.setChatAvatar(found.title, found.avatar_url, found.peer_id);
        this.setChatStatus(found.peer_id, found.id);
        this.updateContactSuggestion();
        this.updateInfoButton();
        this.updateComposer();
    },

    // В канале поле ввода есть только у владельца: остальные читают ленту
    // и могут подписаться кнопкой под сообщениями.
    updateComposer() {
        const isChannel = this.chatType === "channel";
        const isOwner = isChannel && this.chatOwnerId === Session.userId();
        const form = document.getElementById("message-form");
        if (form) form.classList.toggle("hidden", isChannel && !isOwner);

        const input = document.getElementById("message-input");
        if (input) {
            input.placeholder = isChannel ? "Написать пост..." : "Введите сообщение...";
        }

        if (isChannel) {
            ChannelBar.show({
                chatId: this.chatId,
                title: document.getElementById("chat-title").textContent,
                subscribed: this.chatSubscribed,
                isOwner
            });
        } else {
            ChannelBar.hide();
        }
        MessageActions.setChatContext(this.chatType, this.chatSubscribed, isOwner);
        PinnedMessage.setCanUnpin(!isChannel || isOwner);
    },

    setChatAvatar(title, avatarUrl, peerId = null) {
        const avatar = document.getElementById("chat-avatar");
        if (!avatar) return;

        // У «Избранного» нет собеседника
        if (this.chatId === CONFIG.FAVORITES_CHAT_ID) {
            avatar.classList.add("hidden");
            return;
        }

        this.chatAvatarUrl = avatarUrl || null;
        avatar.classList.remove("hidden");
        UI.setAvatar(avatar, title, avatarUrl);
        Presence.attach(avatar, peerId);
    },

    setChatStatus(peerId, chatId) {
        const element = document.getElementById("chat-status");
        if (!element) return;

        if (this.chatType === "channel") {
            element.textContent = this.chatMembersCount !== null
                ? UI.subscribersLabel(this.chatMembersCount)
                : "Канал";
            element.classList.remove("hidden");
            return;
        }

        if (this.chatType === "group") {
            // Пока никто не печатает — число участников; как только кто-то
            // набирает текст, Presence подменяет строку на «Имя печатает...».
            Presence.bindGroupStatus(
                element,
                chatId,
                this.chatMembersCount !== null
                    ? UI.membersLabel(this.chatMembersCount)
                    : "Группа"
            );
            return;
        }

        Presence.bindStatus(element, peerId, chatId);
    },

    updateContactSuggestion() {
        const banner = document.getElementById("chat-contact-banner");
        const button = document.getElementById("chat-contact-banner-add");
        const show = Boolean(this.peerUsername)
            && !this.peerIsContact
            && !ContactSuggestion.isDismissed(this.peerUsername);

        banner.classList.toggle("hidden", !show);
        button.disabled = false;
        UI.hideError("chat-contact-banner-error");
    },

    // Кнопка информации: профиль собеседника в личном чате, панель группы
    // или канала в соответствующем чате. У «Избранного» собеседника нет.
    updateInfoButton() {
        const btn = document.getElementById("chat-info-btn");
        const isGroup = this.chatType === "group";
        const isChannel = this.chatType === "channel";
        btn.classList.toggle(
            "hidden",
            this.chatId === CONFIG.FAVORITES_CHAT_ID
                || (!isGroup && !isChannel && !this.peerUsername)
        );
        const label = isChannel
            ? "Информация о канале"
            : isGroup
                ? "Информация о группе"
                : "Профиль собеседника";
        btn.title = label;
        btn.setAttribute("aria-label", label);
    },

    openInfo() {
        if (this.chatType === "channel") {
            ChannelInfo.open(this.chatId, {
                title: document.getElementById("chat-title").textContent,
                avatar_url: this.chatAvatarUrl,
                members_count: this.chatMembersCount,
                owner_id: this.chatOwnerId,
                is_subscribed: this.chatSubscribed
            });
            return;
        }
        if (this.chatType === "group") {
            GroupInfo.open(this.chatId, {
                title: document.getElementById("chat-title").textContent,
                avatar_url: this.chatAvatarUrl,
                members_count: this.chatMembersCount
            });
            return;
        }
        if (this.peerUsername) this.openPeerInfo();
    },

    isPeerInfoOpen() {
        return document.getElementById("peer-info-modal").classList.contains("open");
    },

    // Профиль собеседника на весь экран: не уходим со страницы чата,
    // поэтому WebSocket и отправка сообщений продолжают работать.
    async openPeerInfo() {
        let user = null;
        try {
            const users = await API.searchUsers(this.peerUsername);
            const match = users.find(
                (u) => u.username.replace(/^@/, "").toLowerCase()
                    === this.peerUsername.replace(/^@/, "").toLowerCase()
            ) || users[0];
            if (match) user = await API.getUser(match.id);
        } catch (err) {
            // Собеседник мог удалить аккаунт — покажем то, что есть из чата.
            user = null;
        }
        this.showPeerInfo(user, {
            nickname: document.getElementById("chat-title").textContent,
            avatarUrl: this.peerAvatarUrl
        });
    },

    // Профиль по id из сообщения группы: username может быть неизвестен,
    // а sender_id сервер присылает вместе с каждым сообщением.
    async openSenderProfile({ user_id, nickname } = {}) {
        const userId = Number(user_id);
        if (!Number.isInteger(userId) || userId <= 0) return;
        if (userId === Session.userId()) return;

        let user = null;
        try {
            user = await API.getUser(userId);
        } catch (err) {
            // Аккаунт мог быть удалён — показываем ник из сообщения.
            user = null;
        }
        this.showPeerInfo(user, { nickname: nickname || "" });
    },

    showPeerInfo(user, { nickname = "", avatarUrl = "" } = {}) {
        this.renderPeerInfo(user, { nickname, avatarUrl });

        const modal = document.getElementById("peer-info-modal");
        modal.classList.add("open");
        modal.setAttribute("aria-hidden", "false");
        document.getElementById("peer-info-close").focus();
    },

    renderPeerInfo(user, { nickname = "", avatarUrl = "" } = {}) {
        const titleEl = document.getElementById("chat-title");
        const name = (user && user.nickname) || nickname || titleEl.textContent || "Собеседник";
        document.getElementById("peer-info-name").textContent = name;
        UI.setAvatar(
            document.getElementById("peer-info-avatar"),
            name,
            (user && user.avatar_url) || avatarUrl || null
        );

        const usernameEl = document.getElementById("peer-info-username");
        usernameEl.textContent = user ? user.username : "—";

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

    closePeerInfo() {
        const modal = document.getElementById("peer-info-modal");
        if (!modal.classList.contains("open")) return;
        modal.classList.remove("open");
        modal.setAttribute("aria-hidden", "true");
    },

    dismissContactSuggestion() {
        if (!this.peerUsername) return;
        ContactSuggestion.dismiss(this.peerUsername);
        this.updateContactSuggestion();
        document.getElementById("message-input").focus();
    },

    async addPeerToContacts() {
        if (!this.peerUsername) return;

        const button = document.getElementById("chat-contact-banner-add");
        button.disabled = true;
        UI.hideError("chat-contact-banner-error");

        try {
            await ContactSuggestion.add(this.peerUsername);
            this.peerIsContact = true;
            this.updateContactSuggestion();
            UI.toast("Контакт добавлен");
        } catch (err) {
            UI.showError("chat-contact-banner-error", err.message);
        } finally {
            button.disabled = false;
        }
    },

    async loadMessages() {
        const box = document.getElementById("messages");
        this.statusDelivered = 0;
        this.statusRead = 0;
        this.statusReceipts = null;
        await loadMessageHistory(box, this.chatId, this.messageOptions());
        this.applyCachedStatuses();
        // Полоса закреплённого сообщения: одна на чат, грузим вместе с лентой.
        const isChannel = this.chatType === "channel";
        await PinnedMessage.load(this.chatId, {
            canUnpin: !isChannel || this.chatOwnerId === Session.userId()
        });
        // Открыли чат — всё входящее в ленте получено и (в видимой вкладке) прочитано.
        // В канале отметок о прочтении нет: там считаются просмотры постов.
        if (this.chatType !== "channel") {
            await Receipts.acknowledgeHistory(box, this.chatId);
        }
    },

    draftKey(chatId) {
        return `messenger_draft_${Session.userId()}_${chatId}`;
    },

    saveDraft(chatId, text) {
        if (chatId === null || chatId === undefined) return;
        try {
            localStorage.setItem(this.draftKey(chatId), text || "");
        } catch (e) {}
    },

    getDraft(chatId) {
        if (chatId === null || chatId === undefined) return "";
        try {
            return localStorage.getItem(this.draftKey(chatId)) || "";
        } catch (e) {
            return "";
        }
    },

    clearDraft(chatId) {
        if (chatId === null || chatId === undefined) return;
        try {
            localStorage.removeItem(this.draftKey(chatId));
        } catch (e) {}
    },

    resizeInput(input) {
        if (!input) return;

        const styles = getComputedStyle(input);
        const lineHeight = parseFloat(styles.lineHeight) || 22.4;
        const verticalPadding =
            parseFloat(styles.paddingTop) + parseFloat(styles.paddingBottom);
        const verticalBorder =
            parseFloat(styles.borderTopWidth) + parseFloat(styles.borderBottomWidth);
        // Поле растёт до 10 строк, дальше включается внутренняя прокрутка.
        const maxHeight = lineHeight * 10 + verticalPadding + verticalBorder;
        const wasScrollable = input.classList.contains("is-scrollable");

        input.style.height = "auto";
        // scrollHeight не учитывает рамку, а при border-box она входит в высоту.
        const contentHeight = input.scrollHeight + verticalBorder;
        const scrollable = contentHeight > maxHeight;

        input.classList.toggle("is-scrollable", scrollable);
        input.style.height = Math.min(contentHeight, maxHeight) + "px";

        if (scrollable && !wasScrollable) {
            input.scrollTop = input.scrollHeight;
        } else if (!scrollable) {
            input.scrollTop = 0;
        }
    },

    async sendMessage(e) {
        e.preventDefault();
        // В канал пишет только владелец, остальные читают ленту
        if (this.chatType === "channel" && this.chatOwnerId !== Session.userId()) {
            return;
        }
        const input = document.getElementById("message-input");

        // Enter в режиме правки сохраняет изменение, а не отправляет новое
        if (MessageActions.isEditing()) {
            if (!MessageActions.canSaveEdit(input.value)) return;
            try {
                await MessageActions.saveEdit(input.value);
            } catch (err) {
                alert(err.message);
            }
            return;
        }

        const text = input.value.trim();
        const files = ComposerAttachments.files();
        if (!text && !files.length) return;

        const chatId = this.chatId;
        const replyTo = MessageActions.reply;
        const replyToId = MessageActions.replyToId();

        // Несколько фото уходят одним сообщением, подпись — из поля ввода.
        if (files.length) {
            await this.sendPhotos(chatId, files, text, replyToId, input);
            return;
        }

        // Поле и цитата очищаются сразу: сообщение уже видно в ленте,
        // сервер подтвердит его в фоне.
        input.value = "";
        this.clearDraft(chatId);
        this.resizeInput(input);
        MessageActions.clearReply();
        try {
            await sendWithPreview(
                document.getElementById("messages"),
                {
                    chatId,
                    text,
                    replyTo,
                    senderNickname: this.chatType === "channel"
                        ? document.getElementById("chat-title").textContent
                        : null
                },
                this.messageOptions(),
                () => API.sendMessage(chatId, text, replyToId)
            );
            this.applyCachedStatuses();
        } catch (err) {
            // Не отправилось — возвращаем текст и цитату, чтобы ничего не потерять
            if (!input.value) {
                input.value = text;
                this.resizeInput(input);
                if (replyTo) MessageActions.beginReply(replyTo);
            }
            alert(err.message);
        }
    },

    // Отправка выбранных фото одним сообщением. При ошибке текст и файлы
    // остаются в предпросмотре, чтобы можно было повторить.
    async sendPhotos(chatId, files, text, replyToId, input) {
        if (this.photosSending) return;
        this.photosSending = true;
        ComposerAttachments.setBusy(true);
        try {
            const msg = await API.uploadImages(chatId, files, text, replyToId);
            if (this.chatId !== chatId) return;

            if (input.value.trim() === text) {
                input.value = "";
                this.clearDraft(chatId);
                this.resizeInput(input);
            }
            MessageActions.clearReply();
            ComposerAttachments.clear();

            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses();
            UI.scrollToBottom(box);
        } catch (err) {
            alert(err.message);
        } finally {
            this.photosSending = false;
            ComposerAttachments.setBusy(false);
        }
    },

    // Голосовое сообщение: запись уже остановлена, отправляем файл отдельным
    // сообщением. Цитата ответа сохраняется, как и у обычной отправки.
    async sendVoice(blob, duration) {
        const chatId = this.chatId;
        if (chatId === null || this.voiceSending) return;
        this.voiceSending = true;
        try {
            const msg = await API.uploadVoice(
                chatId,
                blob,
                duration,
                MessageActions.replyToId()
            );
            // Пользователь мог уйти в другой чат, пока шла загрузка.
            if (this.chatId !== chatId) return;
            MessageActions.clearReply();

            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses();
            UI.scrollToBottom(box);
        } catch (err) {
            alert(err.message);
        } finally {
            this.voiceSending = false;
        }
    },

    // Видеосообщение-кружок: запись уже остановлена, отправляем файл
    // отдельным сообщением. Цитата ответа сохраняется.
    async sendVideoNote(blob, duration) {
        const chatId = this.chatId;
        if (chatId === null || this.videoSending) return;
        this.videoSending = true;
        try {
            const msg = await API.uploadVideoNote(
                chatId,
                blob,
                duration,
                MessageActions.replyToId()
            );
            // Пользователь мог уйти в другой чат, пока шла загрузка.
            if (this.chatId !== chatId) return;
            MessageActions.clearReply();

            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses();
            UI.scrollToBottom(box);
        } catch (err) {
            alert(err.message);
        } finally {
            this.videoSending = false;
        }
    },

    // Обычные музыкальные и видеофайлы отправляются отдельным сообщением.
    async sendMediaFile(input, kind) {
        const file = input.files?.[0];
        input.value = "";
        if (!file) return;
        if (this.chatId === null) return;
        if (this.chatType === "channel" && this.chatOwnerId !== Session.userId()) return;
        if (file.size > 500 * 1024 * 1024) {
            alert("Файл больше 500 МБ");
            return;
        }
        if (this.mediaSending) return;

        const chatId = this.chatId;
        const replyToId = MessageActions.replyToId();
        this.mediaSending = true;
        try {
            const msg = kind === "video"
                ? await API.uploadVideo(chatId, file, replyToId)
                : await API.uploadMusic(chatId, file, replyToId);
            if (this.chatId !== chatId) return;
            MessageActions.clearReply();
            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses();
            UI.scrollToBottom(box);
            
        } catch (err) {
            alert(err.message || "Не удалось отправить файл");
        } finally {
            this.mediaSending = false;
        }
    },

    // Скрепка: выбранные файлы попадают в предпросмотр над полем ввода.
    // Отдельно отправляются только по кнопке или Enter.
    addImages(input) {
        // В канал посты публикует только владелец
        if (this.chatType === "channel" && this.chatOwnerId !== Session.userId()) {
            input.value = "";
            return;
        }
        const files = Array.from(input.files || []);
        // Сбрасываем значение, иначе повторный выбор тех же файлов не сработает
        input.value = "";
        if (!files.length) return;
        ComposerAttachments.addFiles(files);
    }
};

document.addEventListener("DOMContentLoaded", () => MobileChat.init());
