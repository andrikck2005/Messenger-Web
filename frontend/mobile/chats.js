// Мобильная версия: список чатов на весь экран, тап — переход на отдельную страницу чата.

import { API } from "../shared/api.js";
import { ChatListActions } from "../shared/chat-list-actions.js";
import { Receipts } from "../shared/messages.js";
import { Preferences } from "../shared/preferences.js";
import { Presence } from "../shared/presence.js";
import { Realtime } from "../shared/realtime.js";
import { Session } from "../shared/session.js";
import { Settings } from "../shared/settings.js";
import { UI } from "../shared/ui.js";
import { ChatSearch } from "../shared/chat-search.js";
import { WebPush } from "../shared/web-push.js";
import { GroupCreate } from "../shared/group-create.js";
import { ChannelCatalog, ChannelCreate } from "../shared/channels.js";
import { Contacts } from "./contacts.js";
import { Menu } from "./menu.js";
import { Profile } from "./profile.js";

export const MobileChats = {
    async init() {
        if (!Session.requireAuth()) return;

        Preferences.applyAll();
        Settings.init();
        WebPush.sync();

        GroupCreate.init({
            onCreated: (chat) => {
                window.location.href = Session.chatUrl(chat.id);
            }
        });
        ChannelCreate.init({
            onCreated: (chat) => {
                window.location.href = Session.chatUrl(chat.id);
            }
        });
        ChannelCatalog.init({
            onOpen: (chat) => {
                window.location.href = Session.chatUrl(chat.id);
            },
            onChanged: () => this.refreshList()
        });

        Menu.init();
        Profile.init();
        Contacts.init();
        ChatSearch.init((chat) => {
            window.location.href = Session.chatUrl(chat.id);
        });
        // Долгое нажатие и кнопка «⋯» в строке: закрепить или удалить чат.
        ChatListActions.init(() => this.loadChats());

        // Список сам обновляется, когда в любом чате появляется сообщение.
        // Входящее сообщение здесь получено, хотя чат и не открыт, — отмечаем
        // доставку, чтобы отправитель увидел вторую серую галочку.
        Realtime.connect((msg) => {
            const mine = msg.sender_id === Session.userId();
            // У поста канала views_count больше нуля: отметок о доставке
            // там нет, считаются только уникальные просмотры.
            if (!mine && msg.chat_id > 0 && !msg.views_count) {
                Receipts.markDelivered(msg.chat_id, msg.id);
            }
            this.refreshList();
        });
        Presence.init();

        // Смена аватарки собеседника — тоже повод перерисовать список
        document.addEventListener("messenger:avatar-updated", () => this.refreshList());
        // Группу переименовали или изменили состав
        document.addEventListener("messenger:chat-updated", () => this.refreshList());

        await this.loadChats();
    },

    async loadChats() {
        const list = document.getElementById("chat-list");
        // Несколько событий могут обновлять список одновременно: применяем
        // только ответ последнего запроса, чтобы строки не задвоились.
        const generation = (this.chatsLoadGeneration || 0) + 1;
        this.chatsLoadGeneration = generation;

        try {
            const { chats } = await API.getChats();
            if (generation !== this.chatsLoadGeneration) return;

            list.innerHTML = "";
            if (!chats.length) {
                list.appendChild(UI.el("li", "m-loading", "Пока нет чатов"));
                return;
            }

            for (const chat of chats) {
                const item = UI.el("li", "m-chat-item");
                if (chat.is_pinned) item.classList.add("chat-pinned");

                const avatar = UI.avatar(
                    chat.is_favorites ? "★" : chat.title,
                    chat.is_favorites ? null : chat.avatar_url,
                    "m-avatar"
                );
                if (chat.is_favorites) avatar.classList.add("m-avatar-fav");
                Presence.attach(avatar, chat.peer_id);

                const body = UI.el("div", "m-chat-body");
                const titleNode = UI.el("div", "m-chat-title");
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
                titleNode.appendChild(document.createTextNode(chat.title));
                body.appendChild(titleNode);
                body.appendChild(UI.el("div", "m-chat-preview", chat.last_message || "Нет сообщений"));
                item.append(avatar, body);

                // Бейдж — отдельный элемент строки, поэтому выравнивается
                // по её вертикальному центру, а не по строке заголовка.
                if (chat.unread_count > 0) {
                    // Больше 99 не показываем: бейдж не должен растягиваться
                    // на всю строку. Точное число остаётся в подсказке.
                    const label = chat.unread_count > 99
                        ? "99+"
                        : String(chat.unread_count);
                    const badge = UI.el("span", "m-chat-unread", label);
                    badge.title = `Непрочитанных сообщений: ${chat.unread_count}`;
                    badge.setAttribute("aria-label", badge.title);
                    item.appendChild(badge);
                }
                item.onclick = () => { window.location.href = Session.chatUrl(chat.id); };

                // Кнопка «⋯» всегда видна: на телефоне наводить курсор нечем.
                if (!chat.is_favorites) {
                    const menuBtn = UI.el("button", "m-chat-menu-btn", "⋯");
                    menuBtn.type = "button";
                    menuBtn.title = "Действия с чатом";
                    menuBtn.setAttribute("aria-label", `Действия с чатом «${chat.title}»`);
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
        } catch (err) {
            if (generation !== this.chatsLoadGeneration) return;
            list.innerHTML = "";
            list.appendChild(UI.el("li", "m-loading", err.message));
        }
    }
};

MobileChats.refreshList = UI.debounce(() => MobileChats.loadChats());

// Возврат из чата по кнопке «назад» может восстановить страницу из bfcache:
// тогда бейдж нужно обновить, потому что сообщения уже прочитаны.
window.addEventListener("pageshow", (event) => {
    if (event.persisted) MobileChats.refreshList();
});

document.addEventListener("DOMContentLoaded", () => MobileChats.init());
