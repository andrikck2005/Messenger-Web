// Мобильное боковое меню: гамбургер в шапке открывает выдвижную панель
// слева. Разделы те же, что в десктопном меню, — профиль и контакты.

import { API } from "../shared/api.js";
import { PATHS } from "../shared/config.js";
import { applyNavOrder } from "../shared/navigation.js";
import { Session } from "../shared/session.js";
import { Settings } from "../shared/settings.js";
import { UI } from "../shared/ui.js";
import { GroupCreate } from "../shared/group-create.js";
import { ChannelCatalog, ChannelCreate } from "../shared/channels.js";
import { Contacts } from "./contacts.js";
import { Profile } from "./profile.js";

export const Menu = {
    init() {
        this.menu = document.getElementById("side-menu");
        this.backdrop = document.getElementById("menu-backdrop");
        this.button = document.getElementById("menu-btn");

        this.button.onclick = () => this.open();
        this.backdrop.onclick = () => this.close();
        applyNavOrder(this.menu);

        const chatsBtn = document.getElementById("menu-chats");
        if (chatsBtn) {
            chatsBtn.onclick = () => {
                this.close();
                // Обычно меню открыто на странице списка чатов; если оно
                // появится на другой странице — переходим к списку.
                if (!document.getElementById("chat-list")) {
                    window.location.href = PATHS.MOBILE_CHATS;
                }
            };
        }

        document.getElementById("menu-profile").onclick = () => {
            this.close();
            Profile.open();
        };
        document.getElementById("menu-contacts").onclick = () => {
            this.close();
            Contacts.open();
        };
        document.getElementById("menu-create-group").onclick = () => {
            this.close();
            GroupCreate.open();
        };
        document.getElementById("menu-channels").onclick = () => {
            this.close();
            ChannelCatalog.open();
        };
        document.getElementById("menu-create-channel").onclick = () => {
            this.close();
            ChannelCreate.open();
        };

        const settingsBtn = document.getElementById("menu-settings");
        if (settingsBtn) {
            settingsBtn.onclick = () => {
                this.close();
                Settings.open();
            };
        }

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && this.isOpen()) this.close();
        });

        // Своя аватарка могла измениться с другого устройства
        document.addEventListener("messenger:avatar-updated", (event) => {
            const data = event.detail || {};
            if (Number(data.user_id) !== Session.userId()) return;
            Session.setAvatar(data.avatar_url);
            if (this.isOpen()) this.renderUser();
        });
    },

    isOpen() {
        return this.menu.classList.contains("open");
    },

    renderUser() {
        UI.setAvatar(
            document.getElementById("menu-avatar"),
            Session.nickname(),
            Session.avatar()
        );
        document.getElementById("menu-nickname").textContent = Session.nickname();
        document.getElementById("menu-username").textContent = Session.username();
    },

    // В localStorage с прошлой версии мог не сохраниться avatar_url
    async refreshUser() {
        try {
            const me = await API.getMe();
            Session.setIdentity(me.username, me.nickname);
            Session.setAvatar(me.avatar_url);
            if (this.isOpen()) this.renderUser();
        } catch (err) {
            // Меню уже показано из сессии — сетевую ошибку здесь не показываем
        }
    },

    open() {
        if (this.isOpen()) return;

        // Ник и аватарка могли смениться, пока меню было закрыто
        this.renderUser();
        applyNavOrder(this.menu);

        this.menu.classList.add("open");
        this.backdrop.classList.add("open");
        this.menu.setAttribute("aria-hidden", "false");
        this.button.setAttribute("aria-expanded", "true");
        document.getElementById("menu-profile").focus();
        this.refreshUser();
    },

    close() {
        if (!this.isOpen()) return;

        this.menu.classList.remove("open");
        this.backdrop.classList.remove("open");
        this.menu.setAttribute("aria-hidden", "true");
        this.button.setAttribute("aria-expanded", "false");
        this.button.focus();
    }
};