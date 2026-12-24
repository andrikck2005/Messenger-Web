// Меню действий со списком чатов: закрепление, «без звука» и удаление.
//
// Открывается правой кнопкой на десктопе, долгим нажатием на телефоне или
// кнопкой «⋯» в строке чата. Сами действия выполняет API, после чего страница
// перечитывает список: порядок закреплённых хранит сервер.

import { API } from "./api.js";
import { Preferences } from "./preferences.js";
import { UI } from "./ui.js";

const LONG_PRESS_MS = 500;

export const ChatListActions = {
    menu: null,
    menuChat: null,
    onChange: null,
    pressTimer: null,
    pressStart: null,
    suppressClick: false,
    bound: false,

    init(onChange) {
        this.onChange = onChange || null;
        this.ensureMenu();
        this.bindGlobal();
    },

    ensureMenu() {
        if (this.menu) return;

        const menu = UI.el("div", "chat-menu hidden");
        menu.id = "chat-context-menu";
        menu.setAttribute("role", "menu");
        menu.addEventListener("contextmenu", (event) => event.preventDefault());
        menu.addEventListener("click", (event) => {
            const button = event.target.closest("[data-chat-action]");
            if (!button || button.disabled) return;
            const chat = this.menuChat;
            const action = button.dataset.chatAction;
            this.close();
            if (!chat) return;
            if (action === "pin") this.togglePin(chat);
            else if (action === "mute") this.toggleMute(chat);
            else if (action === "delete") this.remove(chat);
        });
        (document.getElementById("app-root") || document.body).appendChild(menu);
        this.menu = menu;
    },

    bindGlobal() {
        if (this.bound) return;
        this.bound = true;

        document.addEventListener("click", (event) => {
            if (!this.menu || this.menu.classList.contains("hidden")) return;
            if (!this.menu.contains(event.target)) this.close();
        });
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape") this.close();
        });
        window.addEventListener("resize", () => this.close());
        // Список прокручивается отдельно от body: слушаем всплытие.
        document.addEventListener("scroll", () => this.close(), true);
    },

    // Навешивает меню на строку чата. «Избранное» закреплять и удалять нельзя.
    attach(item, chat) {
        if (!item || !chat || chat.is_favorites) return;

        item.addEventListener("contextmenu", (event) => {
            event.preventDefault();
            this.open(event.clientX, event.clientY, chat);
        });

        item.addEventListener("pointerdown", (event) => {
            if (event.pointerType === "mouse") return;
            this.cancelLongPress();
            this.pressStart = { x: event.clientX, y: event.clientY };
            this.pressTimer = setTimeout(() => {
                this.pressTimer = null;
                this.suppressClick = true;
                // Клик после долгого нажатия не должен открывать чат.
                setTimeout(() => {
                    this.suppressClick = false;
                }, 800);
                if (navigator.vibrate) navigator.vibrate(10);
                this.open(event.clientX, event.clientY, chat);
            }, LONG_PRESS_MS);
        });
        item.addEventListener("pointerup", () => this.cancelLongPress());
        item.addEventListener("pointercancel", () => this.cancelLongPress());
        item.addEventListener("pointermove", (event) => {
            if (!this.pressTimer || !this.pressStart) return;
            const dx = Math.abs(event.clientX - this.pressStart.x);
            const dy = Math.abs(event.clientY - this.pressStart.y);
            if (dx > 12 || dy > 12) this.cancelLongPress();
        });
        item.addEventListener(
            "click",
            (event) => {
                if (!this.suppressClick) return;
                event.preventDefault();
                event.stopPropagation();
            },
            true
        );
    },

    cancelLongPress() {
        if (this.pressTimer) clearTimeout(this.pressTimer);
        this.pressTimer = null;
        this.pressStart = null;
    },

    open(x, y, chat) {
        if (!chat || chat.is_favorites) return;
        this.ensureMenu();
        this.menuChat = chat;
        const menu = this.menu;
        menu.innerHTML = "";

        const pin = UI.el("button", "chat-menu-item");
        pin.type = "button";
        pin.dataset.chatAction = "pin";
        pin.appendChild(UI.el("span", "chat-menu-icon", "📌"));
        pin.appendChild(
            UI.el("span", "", chat.is_pinned ? "Открепить чат" : "Закрепить чат")
        );
        menu.appendChild(pin);

        const mute = UI.el("button", "chat-menu-item");
        mute.type = "button";
        mute.dataset.chatAction = "mute";
        mute.appendChild(UI.el("span", "chat-menu-icon", chat.is_muted ? "🔔" : "🔕"));
        mute.appendChild(
            UI.el(
                "span",
                "",
                chat.is_muted ? "Включить уведомления" : "Выключить уведомления"
            )
        );
        menu.appendChild(mute);

        const remove = UI.el("button", "chat-menu-item danger");
        remove.type = "button";
        remove.dataset.chatAction = "delete";
        remove.appendChild(UI.el("span", "chat-menu-icon", "🗑"));
        remove.appendChild(UI.el("span", "", "Удалить чат"));
        menu.appendChild(remove);

        menu.classList.remove("hidden");

        // Координаты указателя приходят в экранных пикселях, а меню живёт
        // внутри #app-root с transform: scale(). Пересчитываем, как в меню
        // сообщений, чтобы попасть под курсор при любом масштабе.
        const factor = Preferences.factor();
        menu.style.left = "0px";
        menu.style.top = "0px";
        const rect = menu.getBoundingClientRect();
        const margin = 8;
        const viewWidth = window.innerWidth / factor;
        const viewHeight = window.innerHeight / factor;
        const width = rect.width / factor;
        const height = rect.height / factor;
        const left = Math.max(margin, Math.min(x / factor, viewWidth - width - margin));
        const top = Math.max(margin, Math.min(y / factor, viewHeight - height - margin));
        menu.style.left = `${left}px`;
        menu.style.top = `${top}px`;
    },

    close() {
        if (!this.menu) return;
        this.menu.classList.add("hidden");
        this.menuChat = null;
    },

    async togglePin(chat) {
        try {
            if (chat.is_pinned) {
                await API.unpinChat(chat.id);
                UI.toast("Чат откреплён");
            } else {
                await API.pinChat(chat.id);
                UI.toast("Чат закреплён");
            }
            if (this.onChange) await this.onChange();
        } catch (err) {
            UI.toast(err.message);
        }
    },

    async toggleMute(chat) {
        try {
            if (chat.is_muted) {
                await API.unmuteChat(chat.id);
                UI.toast("Уведомления включены");
            } else {
                await API.muteChat(chat.id);
                UI.toast("Уведомления выключены");
            }
            if (this.onChange) await this.onChange();
        } catch (err) {
            UI.toast(err.message);
        }
    },

    async remove(chat) {
        const ok = window.confirm(
            `Удалить чат «${chat.title}»?\n\n`
            + (chat.chat_type === "private"
                ? "Переписка и все вложения будут безвозвратно удалены у обоих участников."
                : "Чат будет скрыт из вашего списка.")
        );
        if (!ok) return;

        try {
            await API.deleteChat(chat.id);
            UI.toast("Чат удалён");
            if (this.onChange) await this.onChange({ deletedChatId: chat.id });
        } catch (err) {
            UI.toast(err.message);
        }
    }
};
