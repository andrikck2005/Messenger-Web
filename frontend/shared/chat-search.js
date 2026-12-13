// Поиск по чатам: при фокусе показываем недавние контакты и переписки,
// при вводе — совпадения по всей истории сообщений и пользователей.
// Разметка и id одинаковые в десктопной и мобильной версиях.

import { API } from "./api.js";
import { Presence } from "./presence.js";
import { UI } from "./ui.js";
import { Validation } from "./validation.js";

const RECENT_CHATS_LIMIT = 12;
const RECENT_CONTACTS_LIMIT = 14;

// Время последнего совпадения: сегодня — часы, раньше — дата.
function resultTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";

    const now = new Date();
    if (date.toDateString() === now.toDateString()) {
        return UI.formatClock(value);
    }
    return date.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
}

function messagesLabel(count) {
    const value = Math.max(0, Number(count) || 0);
    return `${value} ${UI.plural(value, "сообщение", "сообщения", "сообщений")}`;
}

// Подсвечиваем совпадение, но не вставляем HTML: текст остаётся текстом.
function appendHighlighted(container, text, query) {
    const source = text || "";
    const needle = (query || "").toLocaleLowerCase("ru");
    if (!needle) {
        container.textContent = source;
        return;
    }

    const lower = source.toLocaleLowerCase("ru");
    let index = 0;
    while (index < source.length) {
        const found = lower.indexOf(needle, index);
        if (found < 0) {
            container.appendChild(document.createTextNode(source.slice(index)));
            return;
        }
        if (found > index) {
            container.appendChild(document.createTextNode(source.slice(index, found)));
        }
        const mark = document.createElement("mark");
        mark.textContent = source.slice(found, found + needle.length);
        container.appendChild(mark);
        index = found + needle.length;
    }
}

export const ChatSearch = {
    onOpenChat: null,
    chats: [],
    chatsLoaded: false,
    loadingChats: null,
    query: "",
    searchSeq: 0,
    resultsQuery: "",
    messageResults: [],
    userResults: [],
    creating: false,
    open: false,

    init(onOpenChat) {
        this.onOpenChat = onOpenChat;

        this.form = document.getElementById("new-chat-form");
        this.input = document.getElementById("new-chat-username");
        this.clearButton = document.getElementById("search-clear");
        this.panel = document.getElementById("search-panel");
        this.suggestions = document.getElementById("search-suggestions");
        this.suggestionsStatus = document.getElementById("search-suggestions-status");
        this.contactsSection = document.getElementById("search-contacts-section");
        this.contacts = document.getElementById("search-contacts");
        this.recentSection = document.getElementById("search-recent-section");
        this.recent = document.getElementById("search-recent");
        this.results = document.getElementById("search-results");
        this.messagesSection = document.getElementById("search-messages-section");
        this.messages = document.getElementById("search-messages");
        this.usersSection = document.getElementById("search-users-section");
        this.users = document.getElementById("search-users");
        this.status = document.getElementById("search-status");
        this.empty = document.getElementById("search-empty");

        if (!this.form || !this.input || !this.panel) return;

        this.debouncedSearch = UI.debounce(() => this.runSearch(), 250);

        this.form.onsubmit = (event) => this.submit(event);
        this.input.addEventListener("focus", () => this.openPanel());
        this.input.addEventListener("click", () => this.openPanel());
        this.input.addEventListener("input", () => this.onInput());
        this.input.addEventListener("keydown", (event) => {
            if (event.key === "Escape") this.closePanel();
        });
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && this.open) this.closePanel();
        });

        if (this.clearButton) {
            this.clearButton.addEventListener("click", () => {
                this.resetSearch();
                this.input.focus();
            });
        }

        // Клик мимо панели закрывает поиск и возвращает обычный список чатов.
        document.addEventListener("pointerdown", (event) => {
            if (!this.open) return;
            if (this.panel.contains(event.target) || this.form.contains(event.target)) return;
            this.closePanel();
        });

        // Собеседник сменил аватар или чат переименовали — обновим подсказки.
        const invalidate = UI.debounce(() => {
            this.chatsLoaded = false;
            if (this.open && !this.input.value.trim()) this.loadChats(true);
        }, 400);
        document.addEventListener("messenger:avatar-updated", invalidate);
        document.addEventListener("messenger:chat-updated", invalidate);
    },

    isPanelOpen() {
        return !this.panel.classList.contains("hidden");
    },

    openPanel() {
        // В свёрнутой панели остаются только аватарки: поле поиска скрыто.
        const sidebar = document.querySelector(".chat-sidebar");
        if (sidebar && sidebar.classList.contains("icons")) return;
        if (this.isPanelOpen()) return;

        this.open = true;
        this.panel.classList.remove("hidden");
        this.panel.setAttribute("aria-hidden", "false");
        this.input.setAttribute("aria-expanded", "true");
        document.getElementById("chat-list").classList.add("hidden");

        UI.hideError("new-chat-error");
        if (this.input.value.trim()) {
            this.runSearch();
        } else {
            this.showSuggestions();
            this.renderSuggestions();
        }
        this.loadChats(true);
    },

    closePanel() {
        if (!this.isPanelOpen()) return;

        this.open = false;
        this.panel.classList.add("hidden");
        this.panel.setAttribute("aria-hidden", "true");
        this.input.setAttribute("aria-expanded", "false");
        this.resetSearch();
        document.getElementById("chat-list").classList.remove("hidden");
        this.input.blur();
    },

    resetSearch() {
        this.query = "";
        this.resultsQuery = "";
        this.searchSeq += 1;
        this.messageResults = [];
        this.userResults = [];
        this.input.value = "";
        if (this.clearButton) this.clearButton.classList.add("hidden");
        UI.hideError("new-chat-error");
        this.hideSearchResults();
        this.showSuggestions();
        if (this.open) this.renderSuggestions();
    },

    onInput() {
        if (!this.isPanelOpen()) this.openPanel();

        const value = this.input.value;
        if (this.clearButton) this.clearButton.classList.toggle("hidden", !value);

        if (!value.trim()) {
            this.query = "";
            this.searchSeq += 1;
            this.messageResults = [];
            this.userResults = [];
            UI.hideError("new-chat-error");
            this.hideSearchResults();
            this.showSuggestions();
            this.renderSuggestions();
            this.loadChats(false);
            return;
        }

        UI.hideError("new-chat-error");
        this.debouncedSearch();
    },

    showSuggestions() {
        this.suggestions.classList.remove("hidden");
        this.results.classList.add("hidden");
    },

    hideSearchResults() {
        this.results.classList.add("hidden");
        this.messages.innerHTML = "";
        this.users.innerHTML = "";
        if (this.status) this.status.classList.add("hidden");
        if (this.empty) this.empty.classList.add("hidden");
    },

    renderSuggestions() {
        this.renderContacts();
        this.renderRecent();
        this.renderSuggestionsStatus();
    },

    renderSuggestionsStatus() {
        if (!this.suggestionsStatus) return;
        if (this.chats.length) {
            this.suggestionsStatus.classList.add("hidden");
            return;
        }
        this.suggestionsStatus.textContent = this.chatsLoaded
            ? "Пока нет чатов"
            : "Загружаем чаты…";
        this.suggestionsStatus.classList.remove("hidden");
    },

    renderContacts() {
        this.contacts.innerHTML = "";
        const contacts = this.chats
            .filter((chat) => chat.chat_type === "private" && chat.peer_id)
            .slice(0, RECENT_CONTACTS_LIMIT);

        if (!contacts.length) {
            this.contactsSection.classList.add("hidden");
            return;
        }

        this.contactsSection.classList.remove("hidden");
        for (const chat of contacts) {
            const button = UI.el("button", "search-contact");
            button.type = "button";
            button.title = chat.title;

            const avatar = UI.avatar(chat.title, chat.avatar_url, "search-contact-avatar");
            Presence.attach(avatar, chat.peer_id);
            button.appendChild(avatar);
            button.appendChild(UI.el("span", "search-contact-name", chat.title));
            button.onclick = () => this.openChat(chat);
            this.contacts.appendChild(button);
        }
    },

    renderRecent() {
        this.recent.innerHTML = "";
        const chats = this.chats.slice(0, RECENT_CHATS_LIMIT);

        if (!chats.length) {
            this.recentSection.classList.add("hidden");
            return;
        }

        this.recentSection.classList.remove("hidden");
        for (const chat of chats) {
            this.recent.appendChild(this.chatRow(chat, {
                preview: chat.last_message || "Нет сообщений",
                unread: chat.unread_count
            }));
        }
    },

    async loadChats(force = false) {
        if (this.loadingChats) return this.loadingChats;
        if (this.chatsLoaded && !force) return;

        this.loadingChats = API.getChats()
            .then(({ chats }) => {
                this.chats = chats;
                this.chatsLoaded = true;
                if (this.open && !this.input.value.trim()) this.renderSuggestions();
            })
            .catch(() => {
                // Подсказки не критичны: поиск по сообщениям продолжит работать.
                if (!this.open || this.input.value.trim()) return;
                if (!this.suggestionsStatus) return;
                this.suggestionsStatus.textContent = "Не удалось загрузить недавние чаты";
                this.suggestionsStatus.classList.remove("hidden");
            })
            .finally(() => {
                this.loadingChats = null;
            });
        return this.loadingChats;
    },

    async runSearch() {
        const query = this.input.value.trim();
        if (!query || !this.isPanelOpen()) return;

        const seq = ++this.searchSeq;
        this.query = query;
        this.resultsQuery = "";
        this.showSearchLoading();

        const userQuery = query.replace(/^@+/, "");
        const usersRequest = userQuery
            ? API.searchUsers(userQuery).catch(() => [])
            : Promise.resolve([]);
        try {
            const [chatData, users] = await Promise.all([
                API.searchChats(query),
                usersRequest
            ]);
            if (seq !== this.searchSeq || this.input.value.trim() !== query) return;

            this.resultsQuery = query;
            this.renderResults(chatData.results || [], users || [], query);
        } catch (err) {
            if (seq !== this.searchSeq || this.input.value.trim() !== query) return;
            this.hideSearchResults();
            UI.showError("new-chat-error", err.message);
        }
    },

    showSearchLoading() {
        this.suggestions.classList.add("hidden");
        this.results.classList.remove("hidden");
        this.messagesSection.classList.add("hidden");
        this.usersSection.classList.add("hidden");
        if (this.empty) this.empty.classList.add("hidden");
        if (this.status) {
            this.status.textContent = "Ищем по сообщениям…";
            this.status.classList.remove("hidden");
        }
    },

    renderResults(chats, users, query) {
        this.messageResults = chats;
        this.userResults = users;
        this.suggestions.classList.add("hidden");
        this.results.classList.remove("hidden");
        if (this.status) this.status.classList.add("hidden");
        if (this.empty) this.empty.classList.add("hidden");

        this.messages.innerHTML = "";
        this.messagesSection.classList.toggle("hidden", chats.length === 0);
        for (const hit of chats) {
            this.messages.appendChild(this.messageRow(hit, query));
        }

        this.users.innerHTML = "";
        const startHandle = query.replace(/^@+/, "").trim();
        const hasExactUser = users.some(
            (user) => (user.username || "").replace(/^@/, "").toLowerCase()
                === startHandle.toLowerCase()
        );
        const canStartChat = Boolean(startHandle) && !Validation.username(startHandle);

        if (canStartChat && !hasExactUser) {
            this.users.appendChild(this.startChatRow(startHandle));
        }
        for (const user of users) {
            this.users.appendChild(this.userRow(user));
        }

        const hasUsers = this.users.children.length > 0;
        this.usersSection.classList.toggle("hidden", !hasUsers);
        if (this.empty) {
            this.empty.classList.toggle("hidden", chats.length > 0 || hasUsers);
        }
    },

    chatRow(chat, options = {}) {
        const item = UI.el("li", "search-row");
        item.tabIndex = 0;

        const avatar = UI.avatar(
            chat.is_favorites ? "★" : chat.title,
            chat.is_favorites ? null : chat.avatar_url,
            "search-row-avatar"
        );
        if (chat.is_favorites) avatar.classList.add("search-row-avatar-fav");
        Presence.attach(avatar, chat.peer_id);
        item.appendChild(avatar);

        const body = UI.el("div", "search-row-body");
        body.appendChild(UI.el("div", "search-row-title", chat.title));

        const preview = UI.el("div", "search-row-text", options.preview || "Нет сообщений");
        body.appendChild(preview);

        if (options.meta) {
            body.appendChild(UI.el("div", "search-row-meta", options.meta));
        }
        item.appendChild(body);

        if (options.unread > 0) {
            item.appendChild(UI.el("span", "search-row-unread", options.unread > 99
                ? "99+"
                : String(options.unread)));
        }

        this.makeClickable(item, () => this.openChat(chat));
        return item;
    },

    messageRow(hit, query) {
        const chat = hit.chat || {};
        const item = UI.el("li", "search-row");
        item.tabIndex = 0;

        const avatar = UI.avatar(
            chat.is_favorites ? "★" : chat.title,
            chat.is_favorites ? null : chat.avatar_url,
            "search-row-avatar"
        );
        if (chat.is_favorites) avatar.classList.add("search-row-avatar-fav");
        Presence.attach(avatar, chat.peer_id);
        item.appendChild(avatar);

        const body = UI.el("div", "search-row-body");
        const head = UI.el("div", "search-row-head");
        head.appendChild(UI.el("span", "search-row-title", chat.title));
        const time = resultTime(hit.matched_at);
        if (time) head.appendChild(UI.el("span", "search-row-time", time));
        body.appendChild(head);

        const snippet = UI.el("div", "search-row-text");
        if (hit.snippet) {
            appendHighlighted(snippet, hit.snippet, query);
        } else {
            snippet.textContent = "Совпадение в названии чата";
        }
        body.appendChild(snippet);

        let meta;
        if (hit.match_type === "message") {
            meta = messagesLabel(hit.matches_count);
            if (hit.sender_nickname) meta += ` · ${hit.sender_nickname}`;
        } else {
            meta = "Название чата";
        }
        body.appendChild(UI.el("div", "search-row-meta", meta));
        item.appendChild(body);

        this.makeClickable(item, () => this.openChat(chat));
        return item;
    },

    userRow(user) {
        const item = UI.el("li", "search-row");
        item.tabIndex = 0;

        const avatar = UI.avatar(user.nickname, user.avatar_url, "search-row-avatar");
        Presence.attach(avatar, user.id);
        item.appendChild(avatar);

        const body = UI.el("div", "search-row-body");
        body.appendChild(UI.el("div", "search-row-title", user.nickname || user.username));
        if (user.username) {
            body.appendChild(UI.el("div", "search-row-text search-user-username", user.username));
        }
        body.appendChild(UI.el("div", "search-row-meta", "Начать чат"));
        item.appendChild(body);

        this.makeClickable(item, () => this.createChatWith(user.username));
        return item;
    },

    startChatRow(handle) {
        const item = UI.el("li", "search-row search-start-row");
        item.tabIndex = 0;
        item.appendChild(UI.el("span", "search-start-icon", "+"));
        const body = UI.el("div", "search-row-body");
        body.appendChild(UI.el("div", "search-row-title", `Начать чат с @${handle}`));
        item.appendChild(body);
        this.makeClickable(item, () => this.createChatWith(handle));
        return item;
    },

    makeClickable(item, action) {
        item.addEventListener("click", action);
        item.addEventListener("keydown", (event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            action();
        });
    },

    openChat(chat) {
        this.closePanel();
        if (this.onOpenChat) this.onOpenChat(chat);
    },

    async submit(event) {
        event.preventDefault();
        const query = this.input.value.trim();
        if (!query) {
            this.openPanel();
            return;
        }

        // Если по запросу уже есть точное совпадение имени — открываем его,
        // иначе переходим к первому найденному чату, и только потом пробуем
        // создать переписку с введённым именем (как раньше).
        if (this.resultsQuery === query) {
            const handle = query.replace(/^@+/, "").toLowerCase();
            const exactUser = this.userResults.find(
                (user) => (user.username || "").replace(/^@/, "").toLowerCase() === handle
            );
            if (exactUser) {
                await this.createChatWith(exactUser.username);
                return;
            }
            if (this.messageResults.length) {
                this.openChat(this.messageResults[0].chat);
                return;
            }
        }

        const username = query.replace(/^@+/, "").trim();
        const error = Validation.username(username);
        if (error) {
            // Это скорее фраза для поиска, чем username: результаты уже показаны.
            return;
        }
        await this.createChatWith(username);
    },

    async createChatWith(username) {
        if (this.creating) return;
        this.creating = true;
        try {
            const chat = await API.createChat((username || "").replace(/^@/, "").trim());
            this.closePanel();
            if (this.onOpenChat) await this.onOpenChat(chat);
        } catch (err) {
            UI.showError("new-chat-error", err.message);
        } finally {
            this.creating = false;
        }
    }
};
