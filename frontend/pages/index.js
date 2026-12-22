// Единая точка входа: смотрим, есть ли сессия, и уводим на нужную версию.
// ?chat=N приходит из уведомления: после входа сразу открываем этот чат.

import { PATHS } from "../shared/config.js";
import { Session } from "../shared/session.js";

const rawChat = new URLSearchParams(window.location.search).get("chat");
const chatId = Number(rawChat);

if (Session.hasAccount() && rawChat !== null && Number.isInteger(chatId)) {
    window.location.replace(
        Session.isMobile() ? Session.chatUrl(chatId) : `${PATHS.DESKTOP}?chat=${chatId}`
    );
} else {
    window.location.replace(Session.token() ? Session.homePath() : PATHS.LOGIN);
}
