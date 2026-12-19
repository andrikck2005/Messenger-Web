// Экран входа и регистрации.

import { Accounts } from "../shared/accounts.js";
import { API } from "../shared/api.js";
import { Design } from "../shared/designs.js";
import { Session } from "../shared/session.js";
import { Theme } from "../shared/theme.js";
import { UI } from "../shared/ui.js";
import { Validation } from "../shared/validation.js";

const LoginPage = {
    mode: "login",
    addMode: false,

    init() {
        // Вход оформлен в той же теме, что и остальной интерфейс. Масштаб
        // сюда не применяем: страница входа должна оставаться компактной.
        Theme.apply(Session.theme());
        Design.apply();

        const params = new URLSearchParams(window.location.search);
        // Если сессия уже есть, страница открыта для добавления аккаунта:
        // текущий аккаунт остаётся активным до успешного входа.
        this.addMode = Boolean(Session.token());
        this.setupAddMode();

        if (params.get("expired") === "1") {
            this.showNotice("Сессия истекла. Войдите снова — остальные аккаунты сохранены.");
        }

        const prefill = params.get("user");
        if (prefill) {
            document.getElementById("username").value = prefill.replace(/^@/, "");
            document.getElementById("password").focus();
            if (!this.addMode) {
                this.showNotice("Введите пароль, чтобы войти в этот аккаунт.");
            }
        }

        document.getElementById("tab-login").onclick = () => this.setMode("login");
        document.getElementById("tab-register").onclick = () => this.setMode("register");
        document.getElementById("auth-form").onsubmit = (e) => this.submit(e);
        document.getElementById("auth-back").onclick = () => {
            window.location.replace(Session.homePath());
        };

        // После удаления аккаунта возвращаемся сразу на вкладку регистрации.
        this.setMode(params.get("mode") === "register" ? "register" : "login");
        this.renderAccounts();
    },

    setupAddMode() {
        if (!this.addMode) return;
        document.title = "Добавить аккаунт — Messenger";
        document.getElementById("auth-title").textContent = "Добавить аккаунт";
        document.getElementById("auth-back").classList.remove("hidden");
        document.getElementById("auth-accounts-title").textContent = "Мои аккаунты";
        this.showNotice("Войдите в другой аккаунт — текущий останется в списке.");
    },

    showNotice(text) {
        const node = document.getElementById("auth-notice");
        if (!node) return;
        node.textContent = text;
        node.classList.remove("hidden");
    },

    renderAccounts() {
        const box = document.getElementById("auth-accounts");
        const list = document.getElementById("auth-accounts-list");
        const accounts = Accounts.list();
        const activeId = Accounts.activeId();

        list.textContent = "";
        box.classList.toggle("hidden", accounts.length === 0);

        for (const account of accounts) {
            const active = this.addMode && account.user_id === activeId;
            const expired = !active && Accounts.isExpired(account);
            const displayName = account.nickname || account.username || "Без имени";
            const username = String(account.username || "").replace(/^@/, "");

            const row = UI.el("div", "auth-account-row");
            const main = UI.el("button", "auth-account");
            main.type = "button";
            main.dataset.accountId = String(account.user_id);
            if (active) main.classList.add("is-active");

            const avatar = UI.avatar(displayName, account.avatar_url, "auth-account-avatar");
            const info = UI.el("span", "auth-account-info");
            info.appendChild(UI.el("span", "auth-account-name", displayName));
            if (username) {
                info.appendChild(UI.el("span", "auth-account-username", `@${username}`));
            }
            main.append(avatar, info);

            const status = UI.el(
                "span",
                `auth-account-status${expired ? " expired" : ""}`,
                active ? "Активный" : expired ? "Истекла" : "Войти"
            );
            main.appendChild(status);
            main.onclick = () => this.openAccount(account);
            row.appendChild(main);

            if (!active) {
                const remove = UI.el("button", "auth-account-remove", "✕");
                remove.type = "button";
                remove.title = "Убрать с устройства";
                remove.setAttribute(
                    "aria-label",
                    `Убрать аккаунт ${displayName} с устройства`
                );
                remove.onclick = () => {
                    Accounts.remove(account.user_id);
                    this.renderAccounts();
                };
                row.appendChild(remove);
            }

            list.appendChild(row);
        }
    },

    openAccount(account) {
        if (this.addMode && account.user_id === Accounts.activeId()) {
            window.location.replace(Session.homePath());
            return;
        }

        // Токен протух — не отправляем его на сервер, а сразу просим пароль.
        if (Accounts.isExpired(account)) {
            this.setMode("login");
            document.getElementById("username").value =
                String(account.username || "").replace(/^@/, "");
            document.getElementById("password").value = "";
            document.getElementById("password").focus();
            this.showNotice("Сессия истекла — введите пароль, чтобы войти снова.");
            return;
        }

        if (!Accounts.activate(account.user_id)) {
            UI.showError("auth-error", "Не удалось открыть аккаунт");
            return;
        }
        window.location.replace(Session.homePath());
    },

    setMode(mode) {
        this.mode = mode;
        const isLogin = mode === "login";
        document.getElementById("tab-login").classList.toggle("active", isLogin);
        document.getElementById("tab-register").classList.toggle("active", !isLogin);
        document.getElementById("auth-submit").textContent =
            isLogin ? "Войти" : "Зарегистрироваться";
        document.getElementById("password").autocomplete =
            isLogin ? "current-password" : "new-password";
        document.getElementById("auth-hint").textContent = isLogin
            ? "Вход по логину, без символа @"
            : "Имя создастся автоматически из логина";
        UI.hideError("auth-error");
    },

    async submit(e) {
        e.preventDefault();
        const input = document.getElementById("username");
        const username = input.value.trim();
        const password = document.getElementById("password").value;

        UI.hideError("auth-error");

        const usernameError = Validation.username(username);
        if (usernameError) {
            UI.showError("auth-error", usernameError);
            return;
        }
        if (!password) {
            UI.showError("auth-error", "Введите пароль");
            return;
        }

        try {
            if (this.mode === "register") {
                await API.register(username, password);
                alert("Аккаунт создан. Теперь войдите.");
                this.setMode("login");
                input.value = username;
                document.getElementById("password").focus();
            } else {
                const data = await API.login(username, password);
                Session.save(data);
                window.location.replace(Session.homePath());
            }
        } catch (err) {
            UI.showError("auth-error", err.message);
        }
    }
};

LoginPage.init();
