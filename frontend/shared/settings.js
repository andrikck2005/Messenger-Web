// Экран настроек: профиль, дизайн, тема/обои чата, масштаб и аккаунт.
// Модуль сам создаёт разметку, поэтому одинаково работает на десктопе и
// мобильных страницах — достаточно вызвать Settings.init().

import { AccountDeletion } from "./account-deletion.js";
import { Accounts } from "./accounts.js";
import { API } from "./api.js";
import { CONFIG, PATHS } from "./config.js";
import { Design } from "./designs.js";
import { applyNavOrder, navSection } from "./navigation.js";
import { Preferences } from "./preferences.js";
import { Session } from "./session.js";
import { Theme } from "./theme.js";
import { UI } from "./ui.js";
import { Validation } from "./validation.js";
import { WebPush } from "./web-push.js";

const FIELD_CONFIG = {
    username: {
        label: "Имя пользователя",
        type: "text",
        maxlength: 30,
        autocomplete: "username",
        placeholder: "username"
    },
    nickname: {
        label: "Никнейм",
        type: "text",
        maxlength: 30,
        autocomplete: "nickname",
        placeholder: "Как вас называть"
    },
    bio: {
        label: "О себе",
        type: "textarea",
        maxlength: 150,
        placeholder: "Пара слов о себе"
    },
    birth_date: {
        label: "Дата рождения",
        type: "date",
        placeholder: ""
    }
};

function fieldRow(field) {
    const config = FIELD_CONFIG[field];
    const input = config.type === "textarea"
        ? `<textarea data-settings-input="${field}" rows="3" maxlength="${config.maxlength}" placeholder="${config.placeholder}"></textarea>`
        : `<input type="${config.type}" data-settings-input="${field}"
                ${config.maxlength ? `maxlength="${config.maxlength}"` : ""}
                ${config.autocomplete ? `autocomplete="${config.autocomplete}"` : ""}
                placeholder="${config.placeholder}">`;

    const prefix = field === "username"
        ? `<div class="settings-input-with-prefix"><span class="input-prefix">@</span>${input}</div>`
        : input;

    return `
        <div class="settings-field" data-settings-field="${field}">
            <div class="settings-field-head">
                <span class="settings-field-label">${config.label}</span>
                <button type="button" class="settings-pencil" data-settings-edit="${field}"
                        title="Редактировать" aria-label="Редактировать: ${config.label}">✏️</button>
            </div>
            <div class="settings-field-value" data-settings-value="${field}"></div>
            <form class="settings-field-editor hidden" data-settings-editor="${field}">
                ${prefix}
                <p class="error hidden" data-settings-field-error></p>
                <div class="settings-editor-actions">
                    <button type="button" class="settings-btn-ghost" data-settings-cancel="${field}">Отмена</button>
                    <button type="submit" class="settings-btn-primary">Сохранить</button>
                </div>
            </form>
        </div>`;
}

const TEMPLATE = `
    <div id="settings-modal" class="settings-modal" aria-hidden="true">
        <div class="settings-backdrop" data-settings-close></div>
        <section class="settings-dialog" role="dialog" aria-modal="true"
                 aria-labelledby="settings-title">
            <header class="settings-header">
                <h2 id="settings-title" class="settings-title">Настройки</h2>
                <button type="button" class="settings-close" data-settings-close
                        aria-label="Закрыть настройки" title="Закрыть">×</button>
            </header>

            <div class="settings-body">
                <nav class="settings-nav" role="tablist" aria-label="Разделы настроек">
                    <button type="button" class="settings-nav-item active"
                            data-settings-tab="profile" role="tab"
                            aria-selected="true" aria-controls="settings-panel-profile">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <circle cx="12" cy="8" r="4"></circle>
                            <path d="M4 21c0-4 3.6-6.2 8-6.2s8 2.2 8 6.2"></path>
                        </svg>
                        <span>Профиль</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            data-settings-tab="design" role="tab"
                            aria-selected="false" aria-controls="settings-panel-design">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.8-.8 1.8-1.7 0-.5-.2-.9-.5-1.2-.3-.3-.5-.8-.5-1.2 0-1 .8-1.7 1.8-1.7H17a4 4 0 0 0 4-4C21 6.6 17 3 12 3z"></path>
                            <circle cx="7.5" cy="11" r="1.2"></circle>
                            <circle cx="10.5" cy="7" r="1.2"></circle>
                            <circle cx="15" cy="7.5" r="1.2"></circle>
                        </svg>
                        <span>Дизайн</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            data-settings-tab="chats" role="tab"
                            aria-selected="false" aria-controls="settings-panel-chats">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 9.7 9.7 0 0 1-3.6-.7L3 21l1.8-4.7a8.1 8.1 0 0 1-1.3-4.5 8.4 8.4 0 0 1 9-8.4 8.4 8.4 0 0 1 8.5 8.1z"></path>
                        </svg>
                        <span>Настройки чатов</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            id="settings-tab-customization"
                            data-settings-tab="customization" role="tab"
                            aria-selected="false" aria-controls="settings-panel-customization">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M4 6h8M16 6h4M4 12h4M12 12h8M4 18h10M18 18h2"></path>
                            <circle cx="14" cy="6" r="2"></circle>
                            <circle cx="10" cy="12" r="2"></circle>
                            <circle cx="16" cy="18" r="2"></circle>
                        </svg>
                        <span>Кастомизация</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            data-settings-tab="notifications" role="tab"
                            aria-selected="false" aria-controls="settings-panel-notifications">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"></path>
                            <path d="M13.7 21a2 2 0 0 1-3.4 0"></path>
                        </svg>
                        <span>Уведомления</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            data-settings-tab="scale" role="tab"
                            aria-selected="false" aria-controls="settings-panel-scale">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"></path>
                            <rect x="8" y="8" width="8" height="8" rx="1"></rect>
                        </svg>
                        <span>Масштаб</span>
                    </button>
                    <button type="button" class="settings-nav-item"
                            data-settings-tab="account" role="tab"
                            aria-selected="false" aria-controls="settings-panel-account">
                        <svg viewBox="0 0 24 24" aria-hidden="true">
                            <path d="M12 3 4.5 6v6c0 4.2 3.2 7.5 7.5 9 4.3-1.5 7.5-4.8 7.5-9V6L12 3z"></path>
                            <path d="M9.5 12h5"></path>
                        </svg>
                        <span>Аккаунт</span>
                    </button>
                </nav>

                <div class="settings-panels">
                    <section id="settings-panel-profile" class="settings-panel"
                             data-settings-panel="profile" role="tabpanel"
                             aria-labelledby="settings-tab-profile">
                        <div class="settings-profile-head">
                            <div class="settings-avatar-wrap">
                                <div id="settings-avatar" class="avatar avatar-xl">?</div>
                                <button type="button" id="settings-avatar-btn" class="settings-pencil"
                                        title="Изменить аватар" aria-label="Изменить аватар">✏️</button>
                            </div>
                            <input type="file" id="settings-avatar-input" accept="image/*" hidden>
                            <div class="settings-profile-info">
                                <h3 id="settings-profile-name" class="settings-profile-name"></h3>
                                <p id="settings-profile-username" class="settings-profile-username"></p>
                                <p id="settings-profile-since" class="settings-profile-since"></p>
                            </div>
                        </div>

                        <p id="settings-profile-error" class="error hidden"></p>

                        <div class="settings-fields">
                            ${fieldRow("username")}
                            ${fieldRow("nickname")}
                            ${fieldRow("bio")}
                            ${fieldRow("birth_date")}
                        </div>

                        <div class="settings-card settings-accounts-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Мои аккаунты</div>
                                    <p class="settings-card-hint">
                                        Аккаунты, в которые вы входили на этом устройстве.
                                        Переключение мгновенное — пароль не нужен.
                                    </p>
                                </div>
                            </div>
                            <div id="settings-accounts-list" class="settings-accounts-list"></div>
                            <div class="settings-actions-row">
                                <button type="button" id="settings-accounts-add" class="settings-btn-primary">
                                    Добавить аккаунт
                                </button>
                            </div>
                        </div>
                    </section>

                    <section id="settings-panel-design" class="settings-panel hidden"
                             data-settings-panel="design" role="tabpanel"
                             aria-labelledby="settings-tab-design">
                        <h3 class="settings-panel-title">Дизайн</h3>

                        <div id="settings-design-list" class="design-list" role="radiogroup"
                             aria-label="Дизайн интерфейса"></div>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div id="settings-design-name" class="settings-card-title"></div>
                                    <p id="settings-design-hint" class="settings-card-hint"></p>
                                </div>
                                <button type="button" id="settings-design-reset" class="settings-btn-ghost">
                                    Сбросить
                                </button>
                            </div>
                            <div id="settings-design-options" class="design-options"></div>
                        </div>
                    </section>

                    <section id="settings-panel-chats" class="settings-panel hidden"
                             data-settings-panel="chats" role="tabpanel"
                             aria-labelledby="settings-tab-chats">
                        <h3 class="settings-panel-title">Настройки чатов</h3>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Тема интерфейса</div>
                                    <p id="settings-theme-hint" class="settings-card-hint">Применяется сразу ко всем экранам.</p>
                                </div>
                            </div>
                            <div class="settings-segmented" role="group" aria-label="Тема интерфейса">
                                <button type="button" data-settings-theme="light">Светлая</button>
                                <button type="button" data-settings-theme="dark">Тёмная</button>
                            </div>
                        </div>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Быстрая реакция</div>
                                    <p class="settings-card-hint">Эмодзи, которое ставится двойным нажатием по сообщению.</p>
                                </div>
                            </div>
                            <div id="settings-quick-reactions" class="settings-reaction-choices"
                                 role="group" aria-label="Быстрая реакция">
                                ${CONFIG.REACTION_EMOJIS.map((emoji) => `
                                    <button type="button" class="settings-reaction-btn"
                                            data-settings-reaction="${emoji}"
                                            aria-label="Быстрая реакция ${emoji}">${emoji}</button>
                                `).join("")}
                            </div>
                        </div>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Обои чата</div>
                                    <p class="settings-card-hint">Фон области сообщений. Файл хранится на сервере, путь — в этом браузере.</p>
                                </div>
                            </div>
                            <div id="settings-wallpaper-preview" class="settings-wallpaper-preview">
                                <span>Обои не выбраны</span>
                            </div>
                            <div class="settings-actions-row">
                                <button type="button" id="settings-wallpaper-upload" class="settings-btn-primary">
                                    Загрузить обои
                                </button>
                                <button type="button" id="settings-wallpaper-remove" class="settings-btn-ghost hidden">
                                    Убрать обои
                                </button>
                            </div>
                            <input type="file" id="settings-wallpaper-input" accept="image/*" hidden>
                            <p id="settings-wallpaper-error" class="error hidden"></p>
                        </div>
                    </section>

                    <section id="settings-panel-customization" class="settings-panel hidden"
                             data-settings-panel="customization" role="tabpanel"
                             aria-labelledby="settings-tab-customization">
                        <h3 class="settings-panel-title">Кастомизация</h3>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Панель навигации</div>
                                    <p class="settings-card-hint">
                                        Меняйте порядок кнопок «Контакты», «Чаты» и «Настройки».
                                        Порядок сохраняется в браузере и сразу применяется к меню.
                                    </p>
                                </div>
                            </div>
                            <div id="settings-nav-order" class="settings-nav-order"></div>
                            <div class="settings-actions-row">
                                <button type="button" id="settings-nav-reset"
                                        class="settings-btn-ghost">
                                    Сбросить порядок
                                </button>
                            </div>
                        </div>
                    </section>

                    <section id="settings-panel-notifications" class="settings-panel hidden"
                             data-settings-panel="notifications" role="tabpanel"
                             aria-labelledby="settings-tab-notifications">
                        <h3 class="settings-panel-title">Уведомления</h3>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Push-уведомления в браузере</div>
                                    <p class="settings-card-hint">Приходят, когда Messenger закрыт или эта вкладка не в фокусе.</p>
                                </div>
                            </div>
                            <p id="settings-push-hint" class="settings-card-hint">Проверяем поддержку…</p>
                            <div class="settings-actions-row">
                                <button type="button" id="settings-push-enable" class="settings-btn-primary">
                                    Включить
                                </button>
                                <button type="button" id="settings-push-disable" class="settings-btn-ghost hidden">
                                    Выключить
                                </button>
                            </div>
                            <p id="settings-push-error" class="error hidden"></p>
                        </div>
                    </section>

                    <section id="settings-panel-scale" class="settings-panel hidden"
                             data-settings-panel="scale" role="tabpanel"
                             aria-labelledby="settings-tab-scale">
                        <h3 class="settings-panel-title">Масштаб</h3>

                        <div class="settings-card">
                            <div class="settings-scale-head">
                                <span>Масштаб интерфейса</span>
                                <output id="settings-scale-value" class="settings-scale-value">100%</output>
                            </div>
                            <input type="range" id="settings-scale" class="settings-range"
                                   min="100" max="250" step="10" value="100"
                                   aria-label="Масштаб интерфейса">
                            <div class="settings-scale-marks" aria-hidden="true">
                                <span>100%</span>
                                <span>250%</span>
                            </div>
                            <p class="settings-card-hint">Значение сохраняется в браузере и применяется сразу.</p>
                            <button type="button" id="settings-scale-reset" class="settings-btn-ghost">
                                Сбросить (100%)
                            </button>
                        </div>
                    </section>

                    <section id="settings-panel-account" class="settings-panel hidden"
                             data-settings-panel="account" role="tabpanel"
                             aria-labelledby="settings-tab-account">
                        <h3 class="settings-panel-title">Аккаунт</h3>

                        <div class="settings-card">
                            <div class="settings-card-head">
                                <div>
                                    <div class="settings-card-title">Удаление аккаунта</div>
                                    <p class="settings-card-hint">
                                        Аккаунт и вся переписка будут удалены безвозвратно.
                                        Восстановить их после подтверждения не получится.
                                    </p>
                                </div>
                            </div>
                            <button type="button" id="settings-delete-account"
                                    class="settings-btn-danger">
                                Удалить аккаунт
                            </button>
                        </div>
                    </section>
                </div>
            </div>
        </section>
    </div>`;

export const Settings = {
    init() {
        if (this.initialized) return;
        this.initialized = true;

        const holder = document.getElementById("app-root") || document.body;
        holder.insertAdjacentHTML("beforeend", TEMPLATE);

        this.modal = document.getElementById("settings-modal");
        this.avatarInput = document.getElementById("settings-avatar-input");
        this.wallpaperInput = document.getElementById("settings-wallpaper-input");
        this.scaleInput = document.getElementById("settings-scale");
        this.scaleValue = document.getElementById("settings-scale-value");
        this.me = null;

        AccountDeletion.init({ buttonId: "settings-delete-account" });

        this.modal.querySelectorAll("[data-settings-close]").forEach((node) => {
            node.addEventListener("click", () => this.close());
        });

        this.modal.querySelectorAll("[data-settings-tab]").forEach((button) => {
            button.addEventListener("click", () => this.showTab(button.dataset.settingsTab));
        });

        this.modal.querySelectorAll("[data-settings-edit]").forEach((button) => {
            button.addEventListener("click", () => this.startEdit(button.dataset.settingsEdit));
        });

        this.modal.querySelectorAll("[data-settings-cancel]").forEach((button) => {
            button.addEventListener("click", () => this.cancelEdit(button.dataset.settingsCancel));
        });

        this.modal.querySelectorAll("[data-settings-editor]").forEach((form) => {
            form.addEventListener("submit", (event) => {
                event.preventDefault();
                this.saveField(form.dataset.settingsEditor, form);
            });
        });

        document.getElementById("settings-avatar-btn").onclick = () => this.avatarInput.click();
        this.avatarInput.onchange = (event) => this.uploadAvatar(event.target);

        document.querySelectorAll("[data-settings-theme]").forEach((button) => {
            button.addEventListener("click", () => {
                Theme.apply(button.dataset.settingsTheme);
                this.renderChatSettings();
            });
        });

        document.querySelectorAll("[data-settings-reaction]").forEach((button) => {
            button.addEventListener("click", () => {
                Preferences.setQuickReaction(button.dataset.settingsReaction);
                this.renderChatSettings();
            });
        });

        this.designList = document.getElementById("settings-design-list");
        this.designOptions = document.getElementById("settings-design-options");
        this.designList.addEventListener("click", (event) => {
            const button = event.target.closest("[data-design-id]");
            if (!button) return;
            Design.select(button.dataset.designId);
            this.renderDesign();
            this.renderChatSettings();
        });
        document.getElementById("settings-design-reset").onclick = () => {
            Design.resetOptions();
            this.renderDesign();
        };
        this.bindDesignOptions();

        document.getElementById("settings-wallpaper-upload").onclick = () => this.wallpaperInput.click();
        this.wallpaperInput.onchange = (event) => this.uploadWallpaper(event.target);
        document.getElementById("settings-wallpaper-remove").onclick = () => this.removeWallpaper();

        document.getElementById("settings-push-enable").onclick = () => this.enablePush();
        document.getElementById("settings-push-disable").onclick = () => this.disablePush();

        this.accountsList = document.getElementById("settings-accounts-list");
        this.accountsList.addEventListener("click", (event) => {
            const remove = event.target.closest("[data-account-remove]");
            if (remove) {
                this.removeAccount(Number(remove.dataset.accountRemove));
                return;
            }
            const switchButton = event.target.closest("[data-account-id]");
            if (switchButton) this.switchAccount(Number(switchButton.dataset.accountId));
        });
        document.getElementById("settings-accounts-add").onclick = () => this.addAccount();

        this.navOrderList = document.getElementById("settings-nav-order");
        this.navOrderList.addEventListener("click", (event) => {
            const button = event.target.closest("[data-nav-move]");
            if (!button) return;
            this.moveNavItem(
                button.dataset.navId,
                button.dataset.navMove === "up" ? -1 : 1
            );
        });
        document.getElementById("settings-nav-reset").onclick = () => {
            Preferences.setNavOrder(Preferences.DEFAULT_NAV_ORDER);
            applyNavOrder(document);
            this.renderCustomization();
        };

        this.scaleInput.addEventListener("input", () => {
            const value = Preferences.applyScale(this.scaleInput.value);
            this.scaleValue.textContent = `${value}%`;
        });
        document.getElementById("settings-scale-reset").onclick = () => {
            Preferences.applyScale(Preferences.DEFAULT_SCALE);
            this.renderScale();
        };

        // Календарь не должен предлагать будущие даты
        const birthInput = this.modal.querySelector('[data-settings-input="birth_date"]');
        if (birthInput) birthInput.max = new Date().toISOString().slice(0, 10);

        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && this.isOpen()) this.close();
        });
    },

    isOpen() {
        return Boolean(this.modal && this.modal.classList.contains("open"));
    },

    async open(tab = "profile") {
        if (!this.modal) return;

        this.modal.classList.add("open");
        this.modal.setAttribute("aria-hidden", "false");
        this.showTab(tab);
        this.renderDesign();
        this.renderChatSettings();
        this.renderScale();
        this.renderCustomization();
        this.renderPush();
        this.renderAccounts();
        this.closeEditors();
        UI.hideError("settings-profile-error");
        UI.hideError("settings-wallpaper-error");

        const closeButton = this.modal.querySelector(".settings-close");
        if (closeButton) closeButton.focus();

        await this.loadProfile();
    },

    close() {
        if (!this.modal) return;
        this.closeEditors();
        this.modal.classList.remove("open");
        this.modal.setAttribute("aria-hidden", "true");
    },

    showTab(name) {
        this.modal.querySelectorAll("[data-settings-tab]").forEach((button) => {
            const active = button.dataset.settingsTab === name;
            button.classList.toggle("active", active);
            button.setAttribute("aria-selected", String(active));
        });
        this.modal.querySelectorAll("[data-settings-panel]").forEach((panel) => {
            panel.classList.toggle("hidden", panel.dataset.settingsPanel !== name);
        });
    },

    async loadProfile() {
        this.renderProfile({
            nickname: Session.nickname(),
            username: Session.username(),
            avatar_url: Session.avatar(),
            bio: null,
            birth_date: null,
            created_at: null
        });

        try {
            const me = await API.getMe();
            Session.setIdentity(me.username, me.nickname);
            Session.setAvatar(me.avatar_url);
            this.renderProfile(me);
            // В реестре могли остаться старые имя или аватар — обновляем список.
            this.renderAccounts();
        } catch (err) {
            UI.showError("settings-profile-error", err.message);
        }
    },

    renderAccounts() {
        const list = this.accountsList;
        if (!list) return;
        list.textContent = "";

        const accounts = Accounts.list();
        const activeId = Accounts.activeId();

        if (!accounts.length) {
            list.appendChild(UI.el(
                "p",
                "settings-card-hint settings-accounts-empty",
                "Пока нет сохранённых аккаунтов."
            ));
            return;
        }

        for (const account of accounts) {
            const active = account.user_id === activeId;
            const expired = !active && Accounts.isExpired(account);
            const displayName = account.nickname || account.username || "Без имени";
            const username = String(account.username || "").replace(/^@/, "");

            const row = UI.el("div", "settings-account");
            const main = UI.el("button", "settings-account-main");
            main.type = "button";
            main.dataset.accountId = String(account.user_id);
            if (active) {
                main.classList.add("is-active");
                main.setAttribute("aria-current", "true");
            }

            const avatar = UI.avatar(displayName, account.avatar_url, "avatar settings-account-avatar");
            const info = UI.el("span", "settings-account-info");
            info.appendChild(UI.el("span", "settings-account-name", displayName));
            if (username) {
                info.appendChild(UI.el("span", "settings-account-username", `@${username}`));
            }
            main.append(avatar, info);

            if (active) {
                main.appendChild(UI.el("span", "settings-account-badge", "Активный"));
            } else if (expired) {
                main.appendChild(UI.el("span", "settings-account-badge expired", "Истекла"));
            } else {
                const arrow = UI.el("span", "settings-account-arrow", "›");
                arrow.setAttribute("aria-hidden", "true");
                main.appendChild(arrow);
            }
            row.appendChild(main);

            if (!active) {
                const remove = UI.el("button", "settings-account-remove", "✕");
                remove.type = "button";
                remove.dataset.accountRemove = String(account.user_id);
                remove.title = "Убрать с устройства";
                remove.setAttribute(
                    "aria-label",
                    `Убрать аккаунт ${displayName} с устройства`
                );
                row.appendChild(remove);
            }

            list.appendChild(row);
        }
    },

    switchAccount(userId) {
        if (!userId || userId === Accounts.activeId()) return;
        const account = Accounts.get(userId);
        if (!account) return;

        if (Accounts.isExpired(account)) {
            UI.toast("Сессия истекла — войдите заново");
            const username = String(account.username || "").replace(/^@/, "");
            const query = username ? `?user=${encodeURIComponent(username)}` : "";
            window.location.href = `${PATHS.LOGIN}${query}`;
            return;
        }

        if (!Accounts.activate(userId)) {
            UI.toast("Не удалось переключить аккаунт");
            return;
        }
        // Перезагрузка пересоздаёт WebSocket, присутствие и push уже под
        // новым токеном — так переключение остаётся мгновенным и надёжным.
        window.location.replace(Session.homePath());
    },

    removeAccount(userId) {
        if (!userId || userId === Accounts.activeId()) return;
        if (!Accounts.remove(userId)) return;
        this.renderAccounts();
        UI.toast("Аккаунт убран с устройства");
    },

    addAccount() {
        window.location.href = `${PATHS.LOGIN}?add=1`;
    },

    renderProfile(me) {
        this.me = me;
        UI.setAvatar(
            document.getElementById("settings-avatar"),
            me.nickname,
            me.avatar_url
        );

        document.getElementById("settings-profile-name").textContent = me.nickname || "Без имени";
        document.getElementById("settings-profile-username").textContent =
            me.username ? `@${String(me.username).replace(/^@/, "")}` : "";

        const since = document.getElementById("settings-profile-since");
        since.textContent = me.created_at
            ? "В Messenger с " + new Date(me.created_at).toLocaleDateString("ru-RU", {
                day: "numeric", month: "long", year: "numeric"
            })
            : "";

        this.setValue("username", me.username ? `@${String(me.username).replace(/^@/, "")}` : "Не указано");
        this.setValue("nickname", me.nickname || "Не указано");
        this.setValue("bio", me.bio || "Не указано");
        this.setValue("birth_date", this.formatBirthDate(me.birth_date));
    },

    setValue(field, text) {
        const node = this.modal.querySelector(`[data-settings-value="${field}"]`);
        if (!node) return;
        node.textContent = text;
        node.classList.toggle("is-empty", !text || text === "Не указано" || text === "Не указана");
    },

    formatBirthDate(value) {
        if (!value) return "Не указана";
        const date = new Date(`${value}T00:00:00`);
        if (Number.isNaN(date.getTime())) return value;
        return date.toLocaleDateString("ru-RU", {
            day: "numeric", month: "long", year: "numeric"
        });
    },

    startEdit(field) {
        this.closeEditors();

        const row = this.modal.querySelector(`[data-settings-field="${field}"]`);
        const editor = this.modal.querySelector(`[data-settings-editor="${field}"]`);
        const value = this.modal.querySelector(`[data-settings-value="${field}"]`);
        const input = editor?.querySelector("[data-settings-input]");
        if (!row || !editor || !input) return;

        const current = this.me || {};
        if (field === "username") {
            input.value = String(current.username || "").replace(/^@/, "");
        } else if (field === "birth_date") {
            input.value = current.birth_date || "";
        } else {
            input.value = current[field] || "";
        }

        row.classList.add("editing");
        value.classList.add("hidden");
        editor.classList.remove("hidden");
        const error = editor.querySelector("[data-settings-field-error]");
        if (error) error.classList.add("hidden");

        input.focus();
        if (input.select && input.type !== "date") input.select();
    },

    cancelEdit(field) {
        const row = this.modal.querySelector(`[data-settings-field="${field}"]`);
        const editor = this.modal.querySelector(`[data-settings-editor="${field}"]`);
        const value = this.modal.querySelector(`[data-settings-value="${field}"]`);
        if (!row || !editor || !value) return;
        row.classList.remove("editing");
        editor.classList.add("hidden");
        value.classList.remove("hidden");
    },

    closeEditors() {
        if (!this.modal) return;
        this.modal.querySelectorAll("[data-settings-field].editing").forEach((row) => {
            this.cancelEdit(row.dataset.settingsField);
        });
    },

    showFieldError(form, message) {
        const node = form.querySelector("[data-settings-field-error]");
        if (!node) return;
        node.textContent = message;
        node.classList.remove("hidden");
    },

    async saveField(field, form) {
        const input = form.querySelector("[data-settings-input]");
        if (!input) return;

        let value = input.value;
        let error = "";

        if (field === "username") {
            value = value.trim().replace(/^@/, "");
            error = Validation.username(value);
        } else if (field === "nickname") {
            value = value.trim();
            error = Validation.nickname(value);
        } else if (field === "bio") {
            value = value.trim();
            if (value.length > 150) {
                error = "О себе не может быть длиннее 150 символов";
            }
        }

        if (error) {
            this.showFieldError(form, error);
            return;
        }

        const payload = {};
        if (field === "birth_date") {
            payload.birth_date = value || null;
        } else if (field === "bio") {
            payload.bio = value;
        } else {
            payload[field] = value;
        }

        const button = form.querySelector('button[type="submit"]');
        if (button) button.disabled = true;

        try {
            const me = await API.updateMe(payload);
            this.renderProfile(me);
            Session.setIdentity(me.username, me.nickname);
            Session.setAvatar(me.avatar_url);
            this.cancelEdit(field);
            this.dispatchProfileUpdated(me);
            UI.toast("Профиль сохранён");
        } catch (err) {
            this.showFieldError(form, err.message);
        } finally {
            if (button) button.disabled = false;
        }
    },

    async uploadAvatar(input) {
        const file = input.files && input.files[0];
        input.value = "";
        if (!file) return;

        if (!file.type.startsWith("image/")) {
            UI.showError("settings-profile-error", "Можно загружать только изображения");
            return;
        }
        if (file.size > CONFIG.MAX_IMAGE_BYTES) {
            UI.showError("settings-profile-error", "Файл больше 5 МБ");
            return;
        }

        const button = document.getElementById("settings-avatar-btn");
        button.disabled = true;
        UI.hideError("settings-profile-error");

        try {
            const me = await API.uploadAvatar(file);
            this.renderProfile(me);
            Session.setAvatar(me.avatar_url);
            this.dispatchProfileUpdated(me);
            UI.toast("Аватар обновлён");
        } catch (err) {
            UI.showError("settings-profile-error", err.message);
        } finally {
            button.disabled = false;
        }
    },

    dispatchProfileUpdated(me) {
        document.dispatchEvent(new CustomEvent("messenger:profile-updated", {
            detail: me
        }));
    },

    renderDesign() {
        const currentId = Design.current();
        const designs = Design.list();

        this.designList.innerHTML = designs.map((design) => {
            const p = design.preview;
            const active = design.id === currentId;
            return `
                <button type="button" class="design-option${active ? " active" : ""}"
                        data-design-id="${design.id}" role="radio" aria-checked="${active}">
                    <span class="design-preview" aria-hidden="true"
                          style="--p-bg: ${p.bg}; --p-panel: ${p.panel}; --p-in: ${p.in}; --p-out: ${p.out}">
                        <span class="design-preview-side"></span>
                        <span class="design-preview-chat">
                            <span class="design-preview-in"></span>
                            <span class="design-preview-out"></span>
                            <span class="design-preview-in short"></span>
                        </span>
                    </span>
                    <span class="design-option-name">${design.name}</span>
                </button>`;
        }).join("");

        const current = designs.find((design) => design.id === currentId);
        document.getElementById("settings-design-name").textContent = current.name;
        document.getElementById("settings-design-hint").textContent = current.hint;
        document.getElementById("settings-design-reset").classList.toggle(
            "hidden", Object.keys(current.options).length === 0
        );
        this.renderDesignOptions();
    },

    renderDesignOptions() {
        const id = Design.current();
        const def = Design.list().find((design) => design.id === id);
        const values = Design.options(id);
        const entries = Object.entries(def.options).filter(([, option]) => {
            if (!option.showIf) return true;
            return Object.entries(option.showIf).every(([key, value]) => values[key] === value);
        });

        if (!entries.length) {
            this.designOptions.innerHTML =
                '<p class="settings-card-hint">У этого дизайна нет своих параметров.</p>';
            return;
        }

        this.designOptions.innerHTML = entries.map(([key, option]) => {
            const value = values[key];
            const label = `<span class="design-option-label">${option.label}</span>`;

            if (option.type === "swatch") {
                return `<div class="design-field">${label}
                    <div class="design-swatches" role="radiogroup" aria-label="${option.label}">
                        ${option.values.map((color) => `
                            <button type="button" class="design-swatch${color === value ? " active" : ""}"
                                    data-design-option="${key}" data-value="${color}"
                                    role="radio" aria-checked="${color === value}"
                                    aria-label="${option.label}: ${color}"
                                    style="--swatch: ${color}"></button>`).join("")}
                    </div></div>`;
            }

            if (option.type === "choice") {
                return `<div class="design-field">${label}
                    <div class="settings-segmented design-choices" role="radiogroup" aria-label="${option.label}">
                        ${option.values.map((item) => `
                            <button type="button" class="${item.id === value ? "active" : ""}"
                                    data-design-option="${key}" data-value="${item.id}"
                                    role="radio" aria-checked="${item.id === value}">
                                ${item.swatch ? `<span class="design-choice-swatch" style="background: ${item.swatch}"></span>` : ""}
                                ${item.label}
                            </button>`).join("")}
                    </div></div>`;
            }

            if (option.type === "color") {
                return `<label class="design-field design-field-inline">${label}
                    <input type="color" class="design-color" data-design-option="${key}" value="${value}">
                </label>`;
            }

            if (option.type === "range") {
                return `<div class="design-field">
                    <div class="settings-scale-head">${label}
                        <output class="settings-scale-value" data-design-output="${key}">${value}${option.unit || ""}</output>
                    </div>
                    <input type="range" class="settings-range" data-design-option="${key}"
                           min="${option.min}" max="${option.max}" step="${option.step}" value="${value}"
                           aria-label="${option.label}">
                </div>`;
            }

            return `<label class="design-field design-toggle">
                <input type="checkbox" data-design-option="${key}" ${value ? "checked" : ""}>
                <span class="design-toggle-track" aria-hidden="true"></span>
                ${label}
            </label>`;
        }).join("");
    },

    bindDesignOptions() {
        const box = this.designOptions;

        box.addEventListener("click", (event) => {
            const button = event.target.closest("button[data-design-option]");
            if (!button) return;
            Design.setOption(button.dataset.designOption, button.dataset.value);
            this.renderDesignOptions();
        });

        // Ползунки и палитра применяются на лету, без перерисовки панели:
        // иначе перетаскивание прерывалось бы на каждом шаге.
        box.addEventListener("input", (event) => {
            const input = event.target;
            const key = input.dataset.designOption;
            if (!key) return;
            if (input.type === "range") {
                const option = Design.list().find((d) => d.id === Design.current()).options[key];
                Design.setOption(key, Number(input.value));
                const output = box.querySelector(`[data-design-output="${key}"]`);
                if (output) output.textContent = `${input.value}${option.unit || ""}`;
            } else if (input.type === "color") {
                Design.setOption(key, input.value);
            }
        });

        box.addEventListener("change", (event) => {
            const input = event.target;
            if (input.type !== "checkbox" || !input.dataset.designOption) return;
            Design.setOption(input.dataset.designOption, input.checked);
        });
    },

    renderChatSettings() {
        const current = Theme.current();
        // Большинство дизайнов задают свою основу: светлую или тёмную.
        // Тогда переключатель темы недоступен, а подсказка объясняет почему.
        const forced = Design.forcedMode();
        this.modal.querySelectorAll("[data-settings-theme]").forEach((button) => {
            button.classList.toggle("active", button.dataset.settingsTheme === current);
            button.disabled = Boolean(forced);
        });
        const themeHint = document.getElementById("settings-theme-hint");
        if (themeHint) {
            themeHint.textContent = forced
                ? `Дизайн «${Design.list().find((d) => d.id === Design.current()).name}» использует свою тему. Тема выбирается в «Классике».`
                : "Применяется сразу ко всем экранам.";
        }

        const quickReaction = Preferences.quickReaction();
        this.modal.querySelectorAll("[data-settings-reaction]").forEach((button) => {
            const active = button.dataset.settingsReaction === quickReaction;
            button.classList.toggle("active", active);
            button.setAttribute("aria-pressed", active ? "true" : "false");
        });

        const preview = document.getElementById("settings-wallpaper-preview");
        const removeButton = document.getElementById("settings-wallpaper-remove");
        const url = Preferences.wallpaper();
        preview.classList.toggle("has-image", Boolean(url));
        preview.style.backgroundImage = url ? `url("${url.replace(/["\\\n\r]/g, "")}")` : "";
        preview.textContent = url ? "" : "Обои не выбраны";
        removeButton.classList.toggle("hidden", !url);
    },

    async uploadWallpaper(input) {
        const file = input.files && input.files[0];
        input.value = "";
        if (!file) return;

        if (!file.type.startsWith("image/")) {
            UI.showError("settings-wallpaper-error", "Можно загружать только изображения");
            return;
        }
        if (file.size > CONFIG.MAX_WALLPAPER_BYTES) {
            UI.showError("settings-wallpaper-error", "Файл больше 10 МБ");
            return;
        }

        const button = document.getElementById("settings-wallpaper-upload");
        const label = button.textContent;
        button.disabled = true;
        button.textContent = "Загрузка…";
        UI.hideError("settings-wallpaper-error");

        try {
            const data = await API.uploadWallpaper(file);
            Preferences.applyWallpaper(data.url);
            this.renderChatSettings();
            UI.toast("Обои загружены");
        } catch (err) {
            UI.showError("settings-wallpaper-error", err.message);
        } finally {
            button.disabled = false;
            button.textContent = label;
        }
    },

    removeWallpaper() {
        Preferences.applyWallpaper("");
        this.renderChatSettings();
        UI.toast("Обои убраны");
    },

    async renderPush() {
        const hint = document.getElementById("settings-push-hint");
        const enable = document.getElementById("settings-push-enable");
        const disable = document.getElementById("settings-push-disable");
        if (!hint || !enable || !disable) return;

        UI.hideError("settings-push-error");
        let status;
        try {
            status = await WebPush.status();
        } catch (err) {
            hint.textContent = "Не удалось проверить уведомления";
            enable.classList.add("hidden");
            disable.classList.add("hidden");
            return;
        }

        this.pushStatus = status;
        enable.classList.toggle("hidden", status.subscribed || !status.supported);
        disable.classList.toggle("hidden", !status.subscribed);

        if (status.subscribed) {
            hint.textContent = "Push-уведомления включены для этого браузера.";
        } else if (!status.supported) {
            hint.textContent = WebPush.unsupportedMessage();
        } else if (status.permission === "denied") {
            hint.textContent = "Уведомления запрещены. Разрешите их в настройках сайта и обновите страницу.";
        } else if (status.iosNeedsInstall) {
            hint.textContent = "На iPhone добавьте сайт на экран «Домой» и откройте его оттуда.";
        } else {
            hint.textContent = "Можно включить: браузер спросит разрешение на уведомления.";
        }
    },

    async enablePush() {
        const button = document.getElementById("settings-push-enable");
        if (button) button.disabled = true;
        UI.hideError("settings-push-error");

        try {
            await WebPush.enable();
            await this.renderPush();
            UI.toast("Уведомления включены");
        } catch (err) {
            UI.showError("settings-push-error", err.message);
            await this.renderPush();
        } finally {
            if (button) button.disabled = false;
        }
    },

    async disablePush() {
        const button = document.getElementById("settings-push-disable");
        if (button) button.disabled = true;
        UI.hideError("settings-push-error");

        try {
            await WebPush.disable();
            await this.renderPush();
            UI.toast("Уведомления выключены");
        } catch (err) {
            UI.showError("settings-push-error", err.message);
        } finally {
            if (button) button.disabled = false;
        }
    },

    renderScale() {
        const value = Preferences.scale();
        this.scaleInput.value = String(value);
        this.scaleValue.textContent = `${value}%`;
    },

    renderCustomization() {
        const list = this.navOrderList;
        if (!list) return;
        const order = Preferences.navOrder();
        list.innerHTML = order.map((id, index) => {
            const section = navSection(id);
            if (!section) return "";
            const upDisabled = index === 0 ? " disabled" : "";
            const downDisabled = index === order.length - 1 ? " disabled" : "";
            return `
                <div class="settings-nav-order-item" data-nav-order-item="${section.id}">
                    <span class="settings-nav-order-icon" aria-hidden="true">
                        <svg viewBox="0 0 24 24">${section.icon}</svg>
                    </span>
                    <span class="settings-nav-order-label">${section.label}</span>
                    <div class="settings-nav-order-actions">
                        <button type="button" class="settings-nav-move"
                                data-nav-move="up" data-nav-id="${section.id}"
                                title="Переместить выше"
                                aria-label="Переместить «${section.label}» выше"${upDisabled}>↑</button>
                        <button type="button" class="settings-nav-move"
                                data-nav-move="down" data-nav-id="${section.id}"
                                title="Переместить ниже"
                                aria-label="Переместить «${section.label}» ниже"${downDisabled}>↓</button>
                    </div>
                </div>`;
        }).join("");

        const reset = document.getElementById("settings-nav-reset");
        if (reset) {
            const isDefault = order.join(",") === Preferences.DEFAULT_NAV_ORDER.join(",");
            reset.classList.toggle("hidden", isDefault);
        }
    },

    moveNavItem(id, direction) {
        const order = Preferences.navOrder();
        const from = order.indexOf(id);
        const to = from + direction;
        if (from < 0 || to < 0 || to >= order.length) return;

        [order[from], order[to]] = [order[to], order[from]];
        Preferences.setNavOrder(order);
        applyNavOrder(document);
        this.renderCustomization();

        // После перерисовки возвращаем фокус на кнопку этого же пункта
        const list = this.navOrderList;
        if (!list) return;
        const same = list.querySelector(
            `[data-nav-id="${id}"][data-nav-move="${direction < 0 ? "up" : "down"}"]`
        );
        const fallback = list.querySelector(
            `[data-nav-id="${id}"][data-nav-move="${direction < 0 ? "down" : "up"}"]`
        );
        const target = same && !same.disabled ? same : fallback;
        if (target) target.focus();
    }
};
