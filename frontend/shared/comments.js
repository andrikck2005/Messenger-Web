// Просмотр и отправка комментариев к публикациям каналов.
import { API } from "./api.js";
import { CONFIG } from "./config.js";
import { UI } from "./ui.js";

export const MessageComments = {
    message: null,
    triggerButton: null,
    root: null,
    list: null,
    form: null,
    input: null,
    submit: null,
    count: 0,
    mode: "desktop",

    init() {
        if (this.root) return;
        this.mode = document.querySelector(".m-page") ? "mobile" : "desktop";
        this.root = document.createElement("div");
        this.root.className = this.mode === "mobile" ? "comments-mobile-screen" : "comments-modal";
        this.root.setAttribute("aria-hidden", "true");
        const header = `
            <header class="comments-header">
                <button type="button" class="comments-close comments-back" aria-label="Назад" title="Назад">‹</button>
                <div class="comments-heading">
                    <div id="comments-title" class="comments-title">Комментарии</div>
                    <div class="comments-subtitle">Обсуждение публикации</div>
                </div>
            </header>`;
        const post = `
            <div class="comments-post">
                <div class="comments-post-label">Публикация канала</div>
                <div class="comments-post-text"></div>
                <div class="comments-post-media hidden"></div>
            </div>`;
        const content = `
            <div class="comments-list" aria-live="polite"></div>
            <div class="comments-error hidden" role="alert"></div>
            <form class="comments-form">
                <textarea class="comments-input" rows="1" maxlength="4000" placeholder="Написать комментарий…" aria-label="Текст комментария"></textarea>
                <button type="submit" class="comments-send" aria-label="Отправить комментарий" title="Отправить">➤</button>
            </form>`;
        this.root.innerHTML = this.mode === "mobile"
            ? `<section class="comments-mobile-page" aria-labelledby="comments-title">${header}${post}${content}</section>`
            : `<section class="comments-dialog" role="dialog" aria-modal="true" aria-labelledby="comments-title">
                <header class="comments-header">
                    <div class="comments-heading">
                        <div id="comments-title" class="comments-title">Комментарии</div>
                        <div class="comments-subtitle">Обсуждение публикации</div>
                    </div>
                    <button type="button" class="comments-close" aria-label="Закрыть">×</button>
                </header>${post}${content}</section>`;
        document.body.appendChild(this.root);
        this.list = this.root.querySelector(".comments-list");
        this.form = this.root.querySelector(".comments-form");
        this.input = this.root.querySelector(".comments-input");
        this.submit = this.root.querySelector(".comments-send");
        this.root.querySelector(".comments-close").addEventListener("click", () => this.close());
        this.root.addEventListener("click", (event) => {
            if (this.mode === "desktop" && event.target === this.root) this.close();
        });
        this.form.addEventListener("submit", (event) => this.send(event));
        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && this.isOpen()) this.close();
        });
    },

    isOpen() { return Boolean(this.root?.classList.contains("open")); },

    async open(message, triggerButton = null) {
        this.init();
        this.message = message;
        this.triggerButton = triggerButton;
        this.count = Number(message.comments_count) || 0;
        const text = this.root.querySelector(".comments-post-text");
        const media = this.root.querySelector(".comments-post-media");
        text.textContent = message.text || "Публикация без текста";
        const mediaUrls = Array.isArray(message.media_urls) && message.media_urls.length
            ? message.media_urls
            : message.media_url ? [message.media_url] : [];
        media.innerHTML = "";
        if (this.mode === "mobile") {
            for (const url of mediaUrls) {
                const image = document.createElement("img");
                image.src = CONFIG.API_BASE + url;
                image.alt = "Изображение публикации";
                image.loading = "lazy";
                media.appendChild(image);
            }
        } else {
            media.textContent = mediaUrls.length
                ? (mediaUrls.length === 1 ? "В публикации есть изображение" : `Изображений: ${mediaUrls.length}`)
                : "";
        }
        media.classList.toggle("hidden", !mediaUrls.length);
        this.updateCount();
        this.root.classList.add("open");
        this.root.setAttribute("aria-hidden", "false");
        document.body.style.overflow = "hidden";
        this.list.innerHTML = "";
        this.showState("Загрузка комментариев…");
        this.showError("");
        await this.load(message.id);
        if (this.isOpen() && this.mode === "desktop") this.input.focus();
    },

    close() {
        if (!this.isOpen()) return;
        this.root.classList.remove("open");
        this.root.setAttribute("aria-hidden", "true");
        document.body.style.overflow = "";
        const trigger = this.triggerButton;
        this.message = null;
        this.triggerButton = null;
        if (this.mode === "mobile") {
            this.input.value = "";
        } else if (trigger?.isConnected) {
            trigger.focus();
        }
    },

    showState(message) {
        this.list.innerHTML = "";
        const state = document.createElement("div");
        state.className = "comments-state";
        state.textContent = message;
        this.list.appendChild(state);
    },

    async load(messageId) {
        try {
            const result = await API.getMessageComments(messageId);
            if (!this.message || this.message.id !== messageId || !this.isOpen()) return;
            this.count = Number(result.comments_count) || 0;
            this.updateCount();
            this.render(result.comments || []);
        } catch (error) {
            if (this.isOpen()) this.showState(error.message || "Не удалось загрузить комментарии");
        }
    },

    render(comments) {
        this.list.innerHTML = "";
        if (!comments.length) {
            this.showState("Пока нет комментариев. Будьте первым.");
            return;
        }
        for (const comment of comments) this.list.appendChild(this.createItem(comment));
        this.list.scrollTop = this.list.scrollHeight;
    },

    createItem(comment) {
        const item = document.createElement("article");
        item.className = "comments-item";
        const avatar = document.createElement("div");
        avatar.className = "comments-avatar";
        avatar.textContent = (comment.nickname || "?").trim().charAt(0).toUpperCase() || "?";
        if (comment.avatar_url) {
            const image = document.createElement("img");
            image.src = CONFIG.API_BASE + comment.avatar_url;
            image.alt = "";
            image.loading = "lazy";
            image.className = "comments-avatar-image";
            image.onerror = () => image.remove();
            avatar.textContent = "";
            avatar.appendChild(image);
        }
        const body = document.createElement("div");
        body.className = "comments-item-body";
        const head = document.createElement("div");
        head.className = "comments-item-head";
        const name = document.createElement("span");
        name.className = "comments-item-name";
        name.textContent = comment.nickname || "Пользователь";
        const time = document.createElement("time");
        time.className = "comments-item-time";
        time.textContent = UI.formatClock(comment.created_at);
        head.append(name, time);
        const content = document.createElement("div");
        content.className = "comments-item-text";
        content.textContent = comment.text || "";
        body.append(head, content);
        item.append(avatar, body);
        return item;
    },

    updateCount() {
        const label = this.count > 0 ? `Комментарии · ${this.count}` : "Комментарии";
        const title = this.root?.querySelector(".comments-title");
        if (title) title.textContent = this.count > 0 ? `Комментарии (${this.count})` : "Комментарии";
        if (this.triggerButton) {
            this.triggerButton.textContent = label;
            this.triggerButton.setAttribute("aria-label", label);
        }
        if (this.message) this.message.comments_count = this.count;
    },

    async send(event) {
        event.preventDefault();
        if (!this.message) return;
        const text = this.input.value.trim();
        if (!text) return;
        const messageId = this.message.id;
        this.submit.disabled = true;
        this.showError("");
        try {
            const comment = await API.sendMessageComment(messageId, text);
            if (!this.message || this.message.id !== messageId) return;
            const empty = this.list.querySelector(".comments-state");
            if (empty) empty.remove();
            this.list.appendChild(this.createItem(comment));
            this.list.scrollTop = this.list.scrollHeight;
            this.input.value = "";
            this.count += 1;
            this.updateCount();
        } catch (error) {
            this.showError(error.message || "Не удалось отправить комментарий");
        } finally {
            this.submit.disabled = false;
        }
    },

    showError(message) {
        const error = this.root.querySelector(".comments-error");
        error.textContent = message;
        error.classList.toggle("hidden", !message);
    }
};
