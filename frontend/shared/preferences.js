// Клиентские настройки интерфейса: тема, дизайн, обои чата и масштаб.
// Всё хранится в localStorage — база данных и серверные настройки не меняются.

import { CONFIG } from "./config.js";
import { Session } from "./session.js";
import { Design } from "./designs.js";
import { Theme } from "./theme.js";

const MIN_SCALE = 100;
const MAX_SCALE = 250;
const DEFAULT_SCALE = 100;

// Кнопки панели навигации. Порядок можно менять в «Кастомизации».
export const NAV_ITEMS = ["contacts", "chats", "settings"];

function clampScale(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return DEFAULT_SCALE;
    return Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round(number)));
}

function validNavOrder(value) {
    return Array.isArray(value)
        && value.length === NAV_ITEMS.length
        && value.every((id) => NAV_ITEMS.includes(id))
        && NAV_ITEMS.every((id) => value.includes(id));
}

export const Preferences = {
    MIN_SCALE,
    MAX_SCALE,
    DEFAULT_SCALE,
    DEFAULT_NAV_ORDER: NAV_ITEMS.slice(),

    scale() {
        const raw = localStorage.getItem(CONFIG.STORAGE.SCALE);
        return raw === null || raw === "" ? DEFAULT_SCALE : clampScale(raw);
    },

    wallpaper() {
        return localStorage.getItem(CONFIG.STORAGE.WALLPAPER) || "";
    },

    quickReaction() {
        const stored = localStorage.getItem(CONFIG.STORAGE.QUICK_REACTION) || "";
        return CONFIG.REACTION_EMOJIS.includes(stored)
            ? stored
            : CONFIG.DEFAULT_QUICK_REACTION;
    },

    setQuickReaction(emoji) {
        if (!CONFIG.REACTION_EMOJIS.includes(emoji)) return;
        localStorage.setItem(CONFIG.STORAGE.QUICK_REACTION, emoji);
    },

    navOrder() {
        const raw = localStorage.getItem(CONFIG.STORAGE.NAV_ORDER);
        if (!raw) return NAV_ITEMS.slice();
        try {
            const parsed = JSON.parse(raw);
            if (validNavOrder(parsed)) return parsed.slice();
        } catch (err) {
            // Повреждённое значение заменяем порядком по умолчанию.
        }
        return NAV_ITEMS.slice();
    },

    setNavOrder(order) {
        if (!validNavOrder(order)) return;
        localStorage.setItem(CONFIG.STORAGE.NAV_ORDER, JSON.stringify(order));
    },

    // Коэффициент для пересчёта координат указателя: события мыши приходят
    // в экранных пикселях, а элементы внутри #app-root живут в уменьшенной
    // системе координат (см. transform: scale в base.css).
    factor() {
        return this.scale() / 100;
    },

    // Масштаб применяется к #app-root через transform: scale(). Ширина и высота
    // корня делятся на тот же коэффициент, поэтому макет остаётся в границах
    // экрана и не появляется лишняя прокрутка.
    applyScale(value = this.scale(), persist = true) {
        const scale = clampScale(value);
        if (persist) {
            localStorage.setItem(CONFIG.STORAGE.SCALE, String(scale));
        }
        if (document.body) {
            document.body.style.setProperty("--ui-scale", String(scale / 100));
            document.body.dataset.uiScale = String(scale);
        }
        return scale;
    },

    applyWallpaper(url = this.wallpaper(), persist = true) {
        const value = url || "";
        if (persist) {
            if (value) {
                localStorage.setItem(CONFIG.STORAGE.WALLPAPER, value);
            } else {
                localStorage.removeItem(CONFIG.STORAGE.WALLPAPER);
            }
        }
        if (!document.body) return value;

        document.body.classList.toggle("has-wallpaper", Boolean(value));
        if (value) {
            // Кавычки и переводы строк не должны разрывать CSS-значение.
            const safe = value.replace(/["\\\n\r]/g, "");
            document.body.style.setProperty("--chat-wallpaper", `url("${safe}")`);
        } else {
            document.body.style.removeProperty("--chat-wallpaper");
        }
        return value;
    },

    // Применяет все сохранённые настройки при загрузке страницы.
    applyAll() {
        Theme.apply(Session.theme());
        // Дизайн применяется после темы: он может зафиксировать светлую
        // или тёмную основу поверх выбора пользователя.
        Design.apply();
        this.applyScale(this.scale(), false);
        this.applyWallpaper(this.wallpaper(), false);
    }
};
