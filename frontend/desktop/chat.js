// Десктопная версия: список чатов и окно переписки на одной странице.

import { API } from "../shared/api.js";
import { ComposerAttachments } from "../shared/composer-attachments.js";
import { CONFIG } from "../shared/config.js";
import { ContactSuggestion } from "../shared/contact-suggestion.js";
import { Presence } from "../shared/presence.js";
import { Realtime } from "../shared/realtime.js";
import { Session } from "../shared/session.js";
import { UI } from "../shared/ui.js";
import { VoiceRecorder } from "../shared/voice-recorder.js";
import { stopAllVoicePlayback } from "../shared/voice-player.js";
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
import { ChatListActions } from "../shared/chat-list-actions.js";
import { PinnedMessage } from "../shared/pinned-message.js";
import { ChatSearch } from "../shared/chat-search.js";
import { GroupInfo } from "../shared/group-info.js";
import { ChannelBar, ChannelInfo } from "../shared/channels.js";
import { MessageComments } from "../shared/comments.js";
import { PeerInfo } from "./peer-info.js";

export const Chat = {
    currentChatId: null,
    peerUsername: null,
    peerIsContact: false,
    // "private" | "group": у группы нет собеседника, но есть название и аватар
    chatType: "private",
    chatMembersCount: null,
    chatAvatarUrl: null,
    chatSubscribed: false,
    chatOwnerId: null,
    // Последние отметки по чатам: событие может прийти раньше, чем ответ
    // на отправку добавит сообщение в DOM. Тогда применим их после рендера.
    statusBounds: new Map(),
    chats: [],

    async init() {
        MessageComments.init();
        MessageActions.init({
            mode: "desktop",
            classes: MESSAGE_CLASSES.desktop,
            getChatId: () => this.currentChatId,
            onChanged: () => this.refreshList(),
            onBeginEdit: () => ComposerAttachments.clear()
        });
        ComposerAttachments.init({
            isEditing: () => MessageActions.isEditing(),
            // В режиме правки скрепка заменяет картинку сообщения, а не
            // добавляет вложение к новому.
            onEditImage: (file) => MessageActions.setEditImage(file)
        });
        // Список чатов: закрепление и удаление через правую кнопку, «⋯»
        // или долгое нажатие. После действия список перечитывает сервер.
        ChatListActions.init(({ deletedChatId } = {}) => {
            if (deletedChatId !== undefined && deletedChatId === this.currentChatId) {
                this.closeChat();
            }
            this.loadChats();
        });
        // Полоса закреплённого сообщения над лентой: переход по клику.
        PinnedMessage.init({
            onJump: (messageId) => MessageActions.jumpToMessage(messageId)
        });

        document.getElementById("message-form").onsubmit = (e) => this.sendMessage(e);
        const messageInput = document.getElementById("message-input");
        if (messageInput) {
            messageInput.addEventListener("input", () => {
                // Во время правки поле временно показывает текст сообщения,
                // а не черновик нового — не затираем сохранённый черновик.
                if (!MessageActions.isEditing()) {
                    this.saveDraft(this.currentChatId, messageInput.value);
                    if (messageInput.value.trim()) {
                        Realtime.sendTyping(this.currentChatId);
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
            this.resizeInput(messageInput);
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
                this.currentChatId !== null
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
        ChatSearch.init((chat) => this.openChatFromResponse(chat));

        document.addEventListener("messenger:avatar-updated", () => {
            // В списке чатов мог измениться собеседник, а в шапке — его аватар
            this.refreshList();
        });

        document.addEventListener("messenger:chat-updated", (event) => {
            const data = event.detail || {};
            if (Number(data.chat_id) === this.currentChatId) {
                this.refreshCurrentChat();
                MessageActions.onChatUpdated(this.currentChatId);
            }
            this.refreshList();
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

        await this.loadChats();
        await this.openChatFromQuery();
    },

    // Уведомление открывает /desktop/index.html?chat=N. После загрузки списка
    // находим чат и показываем его, чтобы клик по push вёл сразу в переписку.
    async openChatFromQuery() {
        const raw = new URLSearchParams(window.location.search).get("chat");
        if (raw === null) return;

        const chatId = Number(raw);
        if (!Number.isInteger(chatId)) return;

        const chat = (this.chats || []).find((item) => item.id === chatId);
        if (chat) await this.openChatFromResponse(chat);
    },

    // Параметры общего рендера: классы десктопа, выбор и контекстные действия.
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

    // Сообщение от другого человека пришло по сокету
    async onIncoming(msg) {
        const mine = msg.sender_id === Session.userId();
        // Сообщение пришло — гасим индикатор только этого автора:
        // в группе остальные участники могут продолжать печатать.
        if (!mine) Presence.clearTyping(msg.chat_id, msg.sender_id);
        if (msg.chat_id === this.currentChatId) {
            appendIncoming(document.getElementById("messages"), msg, this.messageOptions());
            if (mine) this.applyCachedStatuses(msg.chat_id);
            if (this.chatType === "channel") {
                // Новый пост — сразу отмечаем уникальный просмотр
                if (!mine) this.markPostViewed(msg.id);
                this.refreshList();
                return;
            }
            if (!mine) {
                // Чат открыт: если вкладка видима — сообщение сразу прочитано.
                // Ждём отметку, иначе список успеет показать бейдж непрочитанного.
                await Receipts.acknowledgeMessage(msg.chat_id, msg.id, true);
            }
        } else if (!mine && !msg.views_count) {
            // Чат закрыт, но сообщение получено — отмечаем доставку.
            // У поста канала views_count всегда больше нуля: там отметок
            // о доставке нет, считаются только просмотры.
            Receipts.markDelivered(msg.chat_id, msg.id);
        }
        this.refreshList();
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
        this.statusBounds.set(status.chat_id, {
            delivered: status.last_delivered_message_id || 0,
            read: status.last_read_message_id || 0,
            receipts: Array.isArray(status.receipts) ? status.receipts : null
        });
        if (status.chat_id !== this.currentChatId) return;
        this.applyCachedStatuses(status.chat_id);
        MessageActions.onReceiptsUpdated(status.chat_id);
    },

    applyCachedStatuses(chatId) {
        const bounds = this.statusBounds.get(chatId);
        if (!bounds) return;
        updateMessageStatuses(
            document.getElementById("messages"),
            bounds.delivered,
            bounds.read,
            bounds.receipts
        );
    },

    async markCurrentChatRead() {
        if (this.currentChatId === null || this.chatType === "channel") return;
        await Receipts.acknowledgeHistory(
            document.getElementById("messages"),
            this.currentChatId
        );
        // Бейдж непрочитанных в списке тоже должен исчезнуть
        this.refreshList();
    },

    // ---------- Список чатов ----------

    async loadChats() {
        const list = document.getElementById("chat-list");
        // Список могут обновлять сразу несколько событий (сообщение, смена
        // группы, ответ на отправку). Считаем только последний запрос, иначе
        // два параллельных ответа допишут чаты в список дважды.
        const generation = (this.chatsLoadGeneration || 0) + 1;
        this.chatsLoadGeneration = generation;

        try {
            const { chats } = await API.getChats();
            if (generation !== this.chatsLoadGeneration) return;
            this.chats = chats;

            list.innerHTML = "";
            if (!chats.length) {
                list.appendChild(UI.el("li", "chat-item loading-item", "Пока нет чатов"));
                return;
            }

            for (const chat of chats) {
                const item = UI.el("li", "chat-item");
                if (chat.is_pinned) item.classList.add("chat-pinned");
                if (chat.id === this.currentChatId) item.classList.add("active");

                const avatar = UI.avatar(
                    chat.is_favorites ? "★" : chat.title,
                    chat.is_favorites ? null : chat.avatar_url,
                    "avatar avatar-lg chat-item-avatar"
                );
                if (chat.is_favorites) avatar.classList.add("avatar-fav");
                Presence.attach(avatar, chat.peer_id);

                const title = chat.is_favorites ? "★ " + chat.title : chat.title;
                // В узком режиме текст скрыт, поэтому название остаётся в подсказке
                item.title = title;

                const body = UI.el("div", "chat-item-body");
                const titleNode = UI.el("div", "chat-item-title");
                if (chat.is_pinned) {
                    const pin = UI.el("span", "chat-pin-mark", "📌");
                    pin.title = "Закреплённый чат";
                    titleNode.appendChild(pin);
                }
                if (chat.is_muted) {
                    const mute = UI.el("span", "chat-mute-mark", "🔕");
                    mute.title = "Уведомления выключены";
                    titleNode.appendChild(mute);
                }
                titleNode.appendChild(document.createTextNode(title));
                body.appendChild(titleNode);
                body.appendChild(UI.el("div", "chat-item-preview",
                    chat.last_message || "Нет сообщений"));
                item.append(avatar, body);

                // Бейдж — отдельный элемент строки, поэтому выравнивается
                // по её вертикальному центру, а не по строке заголовка.
                if (chat.unread_count > 0) {
                    // Больше 99 не показываем: бейдж не должен растягиваться
                    // на всю строку. Точное число остаётся в подсказке.
                    const label = chat.unread_count > 99
                        ? "99+"
                        : String(chat.unread_count);
                    const badge = UI.el("span", "chat-item-unread", label);
                    badge.title = `Непрочитанных сообщений: ${chat.unread_count}`;
                    badge.setAttribute("aria-label", badge.title);
                    item.appendChild(badge);
                }
                item.onclick = () => this.openChatFromResponse(chat);

                // Кнопка «⋯» — меню закрепления и удаления чата. У
                // «Избранного» его нет: этот чат удалять нельзя.
                if (!chat.is_favorites) {
                    const menuBtn = UI.el("button", "chat-item-menu-btn", "⋯");
                    menuBtn.type = "button";
                    menuBtn.title = "Действия с чатом";
                    menuBtn.setAttribute("aria-label", `Действия с чатом «${title}»`);
                    menuBtn.onclick = (event) => {
                        event.stopPropagation();
                        const rect = menuBtn.getBoundingClientRect();
                        ChatListActions.open(rect.left, rect.bottom + 4, chat);
                    };
                    item.appendChild(menuBtn);
                    ChatListActions.attach(item, chat);
                }
                list.appendChild(item);
            }

            // Если открыт чат, шапка тоже должна подхватить свежие название
            // и аватар: у группы они могли измениться с другого устройства.
            const current = chats.find((chat) => chat.id === this.currentChatId);
            if (current) {
                this.applyChatHeader(current);
            }
        } catch (err) {
            if (generation !== this.chatsLoadGeneration) return;
            list.innerHTML = "";
            list.appendChild(UI.el("li", "chat-item loading-item", err.message));
        }
    },

    // ---------- Окно переписки ----------

    openChatFromResponse(chat) {
        return this.openChat(
            chat.id,
            chat.title,
            chat.peer_username,
            chat.is_contact,
            chat.avatar_url,
            chat.peer_id,
            chat.chat_type || "private",
            chat.members_count ?? null,
            chat.is_subscribed ?? false,
            chat.owner_id ?? null
        );
    },

    async openChat(
        chatId,
        title,
        peerUsername = null,
        isContact = false,
        avatarUrl = null,
        peerId = null,
        chatType = "private",
        membersCount = null,
        isSubscribed = false,
        ownerId = null
    ) {
        // Сохраняем черновик текущего чата перед переключением. Если открыта
        // правка, в поле лежит текст сообщения, а не черновик — его не трогаем.
        if (this.currentChatId !== null && !MessageActions.isEditing()) {
            const currentInput = document.getElementById("message-input");
            if (currentInput) this.saveDraft(this.currentChatId, currentInput.value);
        }
        // Ответ, правка, выбранные сообщения и неотправленные фото не
        // переносятся в другой чат.
        MessageActions.reset();
        ComposerAttachments.clear();

        this.currentChatId = chatId;
        this.peerUsername = peerUsername || null;
        this.peerIsContact = Boolean(isContact);
        this.chatType = chatType || "private";
        this.chatMembersCount = membersCount ?? null;
        this.chatAvatarUrl = avatarUrl || null;
        this.chatSubscribed = Boolean(isSubscribed);
        this.chatOwnerId = ownerId ?? null;
        this.updateContactSuggestion();

        // Панели профиля собеседника и группы взаимоисключающие
        if (this.chatType === "group") {
            if (PeerInfo.isOpen()) PeerInfo.close();
        } else if (this.chatType === "channel") {
            if (PeerInfo.isOpen()) PeerInfo.close();
            if (GroupInfo.isOpen()) GroupInfo.close();
        } else if (GroupInfo.isOpen()) {
            GroupInfo.close();
        }
        if (ChannelInfo.isOpen()) ChannelInfo.close();
        this.updateInfoButton();

        // Переключаемся между личными чатами: панель профиля остаётся открытой,
        // просто перерисовываем её под нового собеседника.
        // У «Избранного», группы и канала нет собеседника — панель закрываем.
        if (this.chatType !== "group" && this.chatType !== "channel" && PeerInfo.isOpen()) {
            if (this.peerUsername) {
                PeerInfo.open(this.peerUsername, { nickname: title, avatarUrl });
            } else {
                PeerInfo.close();
            }
        }

        document.getElementById("chat-placeholder").classList.add("hidden");
        document.getElementById("chat-window").classList.remove("hidden");
        document.getElementById("chat-title").textContent = title;
        this.setChatAvatar(title, avatarUrl, peerId);
        this.setChatStatus(peerId, chatId);
        this.updateComposer();
        // Чат могли создать только что: собеседник уже был онлайн, поэтому
        // события о его входе не приходило — уточняем состояние.
        Presence.refresh();

        const input = document.getElementById("message-input");
        if (input) {
            input.value = this.getDraft(chatId);
            this.resizeInput(input);
        }

        const box = document.getElementById("messages");
        this.statusBounds.delete(chatId);
        await loadMessageHistory(box, chatId, this.messageOptions());
        this.applyCachedStatuses(chatId);
        // Закреплённое сообщение грузим после ленты: полоса над ней
        // ссылается на строку, к которой будет прокручивать.
        const isChannel = this.chatType === "channel";
        await PinnedMessage.load(chatId, {
            canUnpin: !isChannel || this.chatOwnerId === Session.userId()
        });
        // Открыли чат — всё входящее в ленте получено и (в видимой вкладке) прочитано.
        // В канале отметок о прочтении нет: там считаются просмотры постов.
        if (this.chatType !== "channel") {
            await Receipts.acknowledgeHistory(box, chatId);
        }
        await this.loadChats();
    },

    // Обновляет шапку по свежей записи из GET /api/chats
    applyChatHeader(chat) {
        this.chatType = chat.chat_type || "private";
        this.chatMembersCount = chat.members_count ?? null;
        this.peerUsername = chat.peer_username || null;
        this.peerIsContact = Boolean(chat.is_contact);
        this.chatAvatarUrl = chat.avatar_url || null;
        this.chatSubscribed = Boolean(chat.is_subscribed);
        this.chatOwnerId = chat.owner_id ?? null;

        document.getElementById("chat-title").textContent = chat.title;
        this.setChatAvatar(chat.title, chat.avatar_url, chat.peer_id);
        this.setChatStatus(chat.peer_id, chat.id);
        this.updateContactSuggestion();
        this.updateInfoButton();
        this.updateComposer();
    },

    // После события chat_updated: имя, аватар и состав группы могли измениться
    async refreshCurrentChat() {
        if (this.currentChatId === null) return;
        if (this.currentChatId === CONFIG.FAVORITES_CHAT_ID) {
            await this.loadChats();
            return;
        }

        try {
            const { chats } = await API.getChats();
            const current = chats.find((chat) => chat.id === this.currentChatId);
            if (current) {
                this.applyChatHeader(current);
            } else if (this.chatType === "channel") {
                // Канал без подписки в списке чатов отсутствует, но остаётся
                // доступным для чтения — перечитываем его отдельно.
                const channel = await API.getChannel(this.currentChatId);
                this.applyChatHeader(channel);
            } else {
                // Пользователя удалили из группы — открывать больше нечего
                this.closeChat();
                await this.loadChats();
                return;
            }
        } catch (err) {
            // Сеть отвалилась: оставляем то, что уже показано
        }
        await this.loadChats();
    },

    closeChat() {
        if (GroupInfo.isOpen()) GroupInfo.close();
        if (ChannelInfo.isOpen()) ChannelInfo.close();
        if (PeerInfo.isOpen()) PeerInfo.close();
        MessageActions.reset();
        ComposerAttachments.clear();

        this.currentChatId = null;
        this.peerUsername = null;
        this.peerIsContact = false;
        this.chatType = "private";
        this.chatMembersCount = null;
        this.chatAvatarUrl = null;
        this.chatSubscribed = false;
        this.chatOwnerId = null;
        MessageActions.setChatContext("private", false);
        PinnedMessage.close();
        ChannelBar.hide();

        document.getElementById("chat-window").classList.add("hidden");
        document.getElementById("chat-placeholder").classList.remove("hidden");
        stopAllVoicePlayback();
        document.getElementById("messages").innerHTML = "";
        document.getElementById("chat-title").textContent = "";
    },

    // Клик по нику автора в группе: показываем его профиль в боковой панели.
    // Панели группы и канала взаимоисключающие с профилем собеседника.
    openSenderProfile({ user_id, nickname } = {}) {
        const userId = Number(user_id);
        if (!Number.isInteger(userId) || userId <= 0) return;
        if (userId === Session.userId()) return;
        if (GroupInfo.isOpen()) GroupInfo.close();
        if (ChannelInfo.isOpen()) ChannelInfo.close();
        PeerInfo.openById(userId, { nickname: nickname || "" });
    },

    updateInfoButton() {
        const infoBtn = document.getElementById("chat-info-btn");
        if (!infoBtn) return;

        const isGroup = this.chatType === "group";
        const isChannel = this.chatType === "channel";
        infoBtn.classList.toggle(
            "hidden",
            !isGroup && !isChannel && !this.peerUsername
        );

        if (isChannel) {
            infoBtn.title = "Информация о канале";
            infoBtn.setAttribute("aria-label", "Информация о канале");
            infoBtn.onclick = () => {
                if (ChannelInfo.isOpen() && ChannelInfo.chatId === this.currentChatId) {
                    ChannelInfo.close();
                    return;
                }
                ChannelInfo.open(this.currentChatId, {
                    title: document.getElementById("chat-title").textContent,
                    avatar_url: this.chatAvatarUrl,
                    members_count: this.chatMembersCount,
                    owner_id: this.chatOwnerId,
                    is_subscribed: this.chatSubscribed
                });
            };
            return;
        }

        if (isGroup) {
            infoBtn.title = "Информация о группе";
            infoBtn.setAttribute("aria-label", "Информация о группе");
            infoBtn.onclick = () => {
                if (GroupInfo.isOpen() && GroupInfo.chatId === this.currentChatId) {
                    GroupInfo.close();
                    return;
                }
                GroupInfo.open(this.currentChatId, {
                    title: document.getElementById("chat-title").textContent,
                    avatar_url: this.chatAvatarUrl,
                    members_count: this.chatMembersCount
                });
            };
            return;
        }

        infoBtn.title = "Профиль собеседника";
        infoBtn.setAttribute("aria-label", "Информация о собеседнике");
        infoBtn.onclick = () => {
            if (!this.peerUsername) return;
            if (PeerInfo.isOpen()) {
                PeerInfo.close();
                return;
            }
            PeerInfo.open(this.peerUsername, {
                nickname: document.getElementById("chat-title").textContent,
                avatarUrl: this.chatAvatarUrl
            });
        };
    },

    setChatAvatar(title, avatarUrl, peerId = null) {
        const avatar = document.getElementById("chat-avatar");
        if (!avatar) return;

        // У «Избранного» нет собеседника
        if (this.currentChatId === CONFIG.FAVORITES_CHAT_ID) {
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
            // В канале не бывает «печатает…»: показываем число подписчиков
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
                chatId: this.currentChatId,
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
            await this.loadChats();
        } catch (err) {
            UI.showError("chat-contact-banner-error", err.message);
        } finally {
            button.disabled = false;
        }
    },

    markContactAdded(username) {
        const normalized = (username || "").replace(/^@/, "").trim();
        const current = (this.peerUsername || "").replace(/^@/, "").trim();
        if (!current || normalized !== current) return;

        this.peerIsContact = true;
        this.updateContactSuggestion();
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
        if ((!text && !files.length) || this.currentChatId === null) return;

        const chatId = this.currentChatId;
        const replyTo = MessageActions.reply;
        const replyToId = MessageActions.replyToId();

        // Фото уходят одним запросом и создают одно сообщение с подписью.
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
            if (this.currentChatId === chatId) this.applyCachedStatuses(chatId);
            // Превью в списке чатов обновится в фоне, отправку это не задерживает
            this.refreshList();
        } catch (err) {
            // Не отправилось — возвращаем текст и цитату, чтобы ничего не потерять
            if (this.currentChatId === chatId && !input.value) {
                input.value = text;
                this.resizeInput(input);
                if (replyTo) MessageActions.beginReply(replyTo);
            }
            alert(err.message);
        }
    },

    // Отправка выбранных фото одним сообщением. Пока идёт запрос, превью
    // заблокировано; при ошибке текст и файлы остаются на месте.
    async sendPhotos(chatId, files, text, replyToId, input) {
        if (this.photosSending) return;
        this.photosSending = true;
        ComposerAttachments.setBusy(true);
        try {
            const msg = await API.uploadImages(chatId, files, text, replyToId);
            // Пользователь мог уйти в другой чат, пока шла загрузка.
            if (this.currentChatId !== chatId) return;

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
            this.applyCachedStatuses(chatId);
            UI.scrollToBottom(box);
            // Превью в списке чатов обновится в фоне
            this.refreshList();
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
        const chatId = this.currentChatId;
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
            if (this.currentChatId !== chatId) return;
            MessageActions.clearReply();

            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses(chatId);
            UI.scrollToBottom(box);
            // Превью в списке чатов обновится в фоне
            this.refreshList();
        } catch (err) {
            alert(err.message);
        } finally {
            this.voiceSending = false;
        }
    },

    // Видеосообщение-кружок: запись уже остановлена, отправляем файл
    // отдельным сообщением. Цитата ответа сохраняется.
    async sendVideoNote(blob, duration) {
        const chatId = this.currentChatId;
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
            if (this.currentChatId !== chatId) return;
            MessageActions.clearReply();

            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses(chatId);
            UI.scrollToBottom(box);
            // Превью в списке чатов обновится в фоне
            this.refreshList();
        } catch (err) {
            alert(err.message);
        } finally {
            this.videoSending = false;
        }
    },

    // Черновики и размер поля ввода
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

    // Обычные музыкальные и видеофайлы отправляются отдельным сообщением.
    async sendMediaFile(input, kind) {
        const file = input.files?.[0];
        input.value = "";
        if (!file) return;
        if (this.currentChatId === null) return;
        if (this.chatType === "channel" && this.chatOwnerId !== Session.userId()) return;
        if (file.size > 500 * 1024 * 1024) {
            alert("Файл больше 500 МБ");
            return;
        }
        if (this.mediaSending) return;

        const chatId = this.currentChatId;
        const replyToId = MessageActions.replyToId();
        this.mediaSending = true;
        try {
            const msg = kind === "video"
                ? await API.uploadVideo(chatId, file, replyToId)
                : await API.uploadMusic(chatId, file, replyToId);
            if (this.currentChatId !== chatId) return;
            MessageActions.clearReply();
            const box = document.getElementById("messages");
            const hint = box.querySelector(".empty-hint");
            if (hint) hint.remove();
            appendMessage(box, msg, this.messageOptions());
            this.applyCachedStatuses(chatId);
            UI.scrollToBottom(box);
            this.refreshList();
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
        if (!files.length || this.currentChatId === null) return;
        ComposerAttachments.addFiles(files);
    }
};

// Список перерисовываем не на каждое сообщение, а пачкой: события из разных
// чатов могут прийти подряд
Chat.refreshList = UI.debounce(() => Chat.loadChats());
