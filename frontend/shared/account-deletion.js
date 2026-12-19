// Общий сценарий удаления аккаунта для десктопа и мобильной версии.
//
// В профиле есть одна кнопка. Она открывает диалог подтверждения, после
// согласия вызывает API, очищает сессию и уводит на экран регистрации.
//
// Подтверждение рисуем сами, а не через window.confirm: мобильные браузеры
// и встроенные webview умеют подавлять нативные диалоги — тогда кнопка
// выглядит «мёртвой», потому что confirm молча возвращает false.

import { Accounts } from "./accounts.js";
import { API } from "./api.js";
import { PATHS } from "./config.js";
import { Session } from "./session.js";
import { UI } from "./ui.js";

let initialized = false;

export const AccountDeletion = {
    init({ buttonId }) {
        if (initialized) return;

        const button = document.getElementById(buttonId);
        if (!button) return;

        initialized = true;
        button.addEventListener("click", (event) => {
            event.preventDefault();
            this.submit(button);
        });
    },

    async submit(button) {
        if (button.disabled) return;
        if (!(await this.confirm())) return;

        const label = button.textContent;
        button.disabled = true;
        button.textContent = "Удаляем…";

        try {
            await API.deleteAccount();
            // Аккаунт удалён, старый токен больше не действует. Убираем его
            // и с этого устройства, остальные сохранённые аккаунты остаются.
            Accounts.remove(Session.userId());
            Session.logout(PATHS.REGISTER);
        } catch (err) {
            UI.toast(err.message);
            button.disabled = false;
            button.textContent = label;
        }
    },

    // Собственный диалог подтверждения. Возвращает Promise<boolean>.
    confirm() {
        return new Promise((resolve) => {
            const previousFocus = document.activeElement;
            const overlay = UI.el("div", "confirm-overlay");
            const dialog = UI.el("div", "confirm-dialog");

            dialog.setAttribute("role", "alertdialog");
            dialog.setAttribute("aria-modal", "true");
            dialog.setAttribute("aria-labelledby", "confirm-title");
            dialog.setAttribute("aria-describedby", "confirm-text");

            const title = UI.el("h2", "confirm-title", "Удалить аккаунт?");
            title.id = "confirm-title";

            const text = UI.el(
                "p",
                "confirm-text",
                "Аккаунт и вся переписка будут удалены безвозвратно. Восстановить их не получится."
            );
            text.id = "confirm-text";

            const actions = UI.el("div", "confirm-actions");
            const cancel = UI.el("button", "confirm-btn confirm-cancel", "Отмена");
            const remove = UI.el("button", "confirm-btn confirm-danger", "Удалить");
            cancel.type = "button";
            remove.type = "button";

            let closed = false;
            const close = (result) => {
                if (closed) return;
                closed = true;

                document.removeEventListener("keydown", onKeydown);
                document.body.classList.remove("confirm-open");
                overlay.classList.remove("open");
                overlay.addEventListener("transitionend", () => overlay.remove(), { once: true });
                // На случай, если transition отключён (prefers-reduced-motion)
                setTimeout(() => overlay.remove(), 250);

                if (previousFocus && document.contains(previousFocus)) {
                    previousFocus.focus();
                }
                resolve(result);
            };

            const onKeydown = (event) => {
                if (event.key === "Escape") {
                    event.preventDefault();
                    close(false);
                }
            };

            cancel.addEventListener("click", () => close(false));
            remove.addEventListener("click", () => close(true));
            overlay.addEventListener("click", (event) => {
                if (event.target === overlay) close(false);
            });
            document.addEventListener("keydown", onKeydown);

            actions.append(cancel, remove);
            dialog.append(title, text, actions);
            overlay.append(dialog);
            document.body.appendChild(overlay);
            document.body.classList.add("confirm-open");

            // Даём браузеру отрисовать стартовое состояние для анимации
            requestAnimationFrame(() => overlay.classList.add("open"));
            cancel.focus();
        });
    }
};
