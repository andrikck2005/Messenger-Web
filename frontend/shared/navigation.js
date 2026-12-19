// Панель навигации: «Контакты», «Чаты» и «Настройки». Порядок кнопок
// хранится в Preferences и применяется к меню на десктопе и в мобильной версии.

import { Preferences } from "./preferences.js";

export const NAV_SECTIONS = [
    {
        id: "contacts",
        label: "Контакты",
        icon: `
            <circle cx="9" cy="8" r="3.4"></circle>
            <path d="M2.6 20c0-3.4 2.9-5.3 6.4-5.3s6.4 1.9 6.4 5.3"></path>
            <path d="M15.9 5.2a3.4 3.4 0 0 1 0 6.5"></path>
            <path d="M17.9 14.9c2.2.6 3.5 2.2 3.5 4.5"></path>`
    },
    {
        id: "chats",
        label: "Чаты",
        icon: `
            <path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 9.7 9.7 0 0 1-3.6-.7L3 21l1.8-4.7a8.1 8.1 0 0 1-1.3-4.5 8.4 8.4 0 0 1 9-8.4 8.4 8.4 0 0 1 8.5 8.1z"></path>`
    },
    {
        id: "settings",
        label: "Настройки",
        icon: `
            <circle cx="12" cy="12" r="3"></circle>
            <path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.7 1.7 0 0 0-1.87-.34 1.7 1.7 0 0 0-1 1.55V21a2 2 0 1 1-4 0v-.09a1.7 1.7 0 0 0-1.1-1.55 1.7 1.7 0 0 0-1.87.34l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.7 1.7 0 0 0 .34-1.87 1.7 1.7 0 0 0-1.55-1H3a2 2 0 1 1 0-4h.09a1.7 1.7 0 0 0 1.55-1.1 1.7 1.7 0 0 0-.34-1.87l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.7 1.7 0 0 0 1.87.34h.08a1.7 1.7 0 0 0 1-1.55V3a2 2 0 1 1 4 0v.09a1.7 1.7 0 0 0 1 1.55 1.7 1.7 0 0 0 1.87-.34l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.7 1.7 0 0 0-.34 1.87v.08a1.7 1.7 0 0 0 1.55 1H21a2 2 0 1 1 0 4h-.09a1.7 1.7 0 0 0-1.55 1z"></path>`
    }
];

export function navSection(id) {
    return NAV_SECTIONS.find((section) => section.id === id) || null;
}

// Переставляет кнопки с data-nav-key внутри [data-nav-panel] в сохранённом
// порядке. Остальные пункты меню (профиль, группы, каналы) не трогаем.
export function applyNavOrder(root = document) {
    const order = Preferences.navOrder();
    for (const panel of root.querySelectorAll("[data-nav-panel]")) {
        const buttons = new Map();
        for (const button of panel.querySelectorAll("[data-nav-key]")) {
            buttons.set(button.dataset.navKey, button);
        }
        for (const id of order) {
            const button = buttons.get(id);
            if (button) panel.appendChild(button);
        }
    }
    return order;
}
