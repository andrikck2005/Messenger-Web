// Активный аккаунт и данные пользователя; JWT и временных сессий нет.

import { Accounts } from "./accounts.js";
import { CONFIG, PATHS } from "./config.js";

// Удаляем JWT, оставшийся в localStorage от старых версий клиента.
localStorage.removeItem("messenger_token");

export const Session = {
    isMobile() {
        return window.matchMedia(`(max-width: ${CONFIG.MOBILE_MAX_WIDTH}px)`).matches;
    },

    // Куда попасть после входа и куда возвращаться из приложения
    homePath() {
        return this.isMobile() ? PATHS.MOBILE_CHATS : PATHS.DESKTOP;
    },

    chatUrl(chatId) {
        return `${PATHS.MOBILE_CHAT}?id=${chatId}`;
    },

    hasAccount() {
        return this.userId() > 0;
    },

    username() {
        return localStorage.getItem(CONFIG.STORAGE.USERNAME) || "";
    },

    nickname() {
        return localStorage.getItem(CONFIG.STORAGE.NICKNAME) || "?";
    },

    avatar() {
        return localStorage.getItem(CONFIG.STORAGE.AVATAR) || "";
    },

    theme() {
        return localStorage.getItem(CONFIG.STORAGE.THEME) || "dark";
    },

    userId() {
        return Number(localStorage.getItem(CONFIG.STORAGE.USER_ID));
    },

    save(data) {
        // Сначала запоминаем аккаунт в реестре устройства: так к нему можно
        // вернуться из «Моих аккаунтов» без пароля.
        Accounts.remember(data);
        localStorage.removeItem("messenger_token");
        localStorage.setItem(CONFIG.STORAGE.USER_ID, data.user_id);
        localStorage.setItem(CONFIG.STORAGE.USERNAME, data.username || "");
        localStorage.setItem(CONFIG.STORAGE.NICKNAME, data.nickname || "");
        localStorage.setItem(CONFIG.STORAGE.AVATAR, data.avatar_url || "");
        // Тема — локальная настройка браузера, поэтому theme из ответа логина
        // не сохраняем: иначе сервер перебивал бы выбор пользователя.
    },

    // После смены username/nickname выбранный аккаунт остаётся активным по id
    setIdentity(username, nickname) {
        localStorage.setItem(CONFIG.STORAGE.USERNAME, username || "");
        localStorage.setItem(CONFIG.STORAGE.NICKNAME, nickname || "");
        Accounts.updateActiveIdentity(username, nickname);
    },

    setAvatar(avatarUrl) {
        localStorage.setItem(CONFIG.STORAGE.AVATAR, avatarUrl || "");
        Accounts.updateActiveAvatar(avatarUrl);
    },

    setTheme(theme) {
        localStorage.setItem(CONFIG.STORAGE.THEME, theme === "light" ? "light" : "dark");
    },

    logout(redirectTo = PATHS.LOGIN) {
        // Отвязываем push-подписку от уходящего аккаунта. Саму подписку
        // браузера не трогаем: при входе другого пользователя sync()
        // зарегистрирует её заново. keepalive переживает переход на логин.
        const userId = this.userId();
        const endpoint = localStorage.getItem(CONFIG.STORAGE.WEB_PUSH_ENDPOINT);
        if (userId && endpoint) {
            fetch("/api/push/web", {
                method: "DELETE",
                headers: {
                    "X-User-ID": String(userId),
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({ endpoint }),
                keepalive: true
            }).catch(() => {});
        }
        localStorage.removeItem(CONFIG.STORAGE.WEB_PUSH_ENDPOINT);

        // Выход снимает только активную сессию: запись аккаунта остаётся
        // в реестре, чтобы вернуться в него одним нажатием с экрана входа.
        this.clearActive();
        window.location.replace(redirectTo);
    },

    // Удаляем только данные активной сессии. Тема, обои, масштаб и реестр
    // аккаунтов — настройки браузера, они переживают выход.
    clearActive() {
        localStorage.removeItem("messenger_token");
        localStorage.removeItem(CONFIG.STORAGE.USER_ID);
        localStorage.removeItem(CONFIG.STORAGE.USERNAME);
        localStorage.removeItem(CONFIG.STORAGE.NICKNAME);
        localStorage.removeItem(CONFIG.STORAGE.AVATAR);
    },

    requireAuth() {
        if (!this.hasAccount()) {
            window.location.replace(PATHS.LOGIN);
            return false;
        }
        return true;
    }
};
