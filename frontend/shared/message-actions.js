// Контекстное меню сообщений, выбор нескольких сообщений, ответ, правка,
// удаление и пересылка. Модуль общий для десктопной и мобильной версий:
// отличается только способ вызова меню (ПКМ или долгое нажатие).

import { API } from "./api.js";
import { CONFIG } from "./config.js";
import {
    appendMessage,
    messageMediaUrls,
    refreshSenderLabels,
    removeMessageRow,
    renderMessage,
    updateMessageReactions,
    updateMessageRow
} from "./messages.js";
import { Preferences } from "./preferences.js";
import { Session } from "./session.js";
import { UI } from "./ui.js";

const LONG_PRESS_MS = 500;
// Смахивание влево: насколько нужно увести палец, чтобы сработал ответ,
// и насколько далеко пузырь может уехать визуально.
const SWIPE_START_PX = 12;
const SWIPE_REPLY_PX = 56;
const SWIPE_MAX_PX = 84;

export const MessageActions = {
    mode: "desktop",
    classes: null,
    getChatId: () => null,
    onChanged: null,
    // "private" | "group" | "channel". Списки прочитавших и авторов реакций
    // показываются только в группах; в канале нет ответов на посты.
    chatType: "private",
    isChannel: false,
    isSubscribed: false,
    isOwner: false,

    menu: null,
    picker: null,
    pickerMessageId: null,
    pickerMessage: null,
    selectionMode: false,
    selected: new Map(),

    reply: null,
    edit: null,

    forwardMessages: [],
    deleteResolve: null,
    readersMessageId: null,
    readersSeq: 0,
    reactionsMessageId: null,
    reactionsFilter: "all",
    reactionsData: null,
    reactionsSeq: 0,
    reactionReqSeq: new Map(),
    lastLongPressAt: 0,
    suppressClick: false,

    init({ mode, classes, getChatId, onChanged, onBeginEdit }) {
        this.mode = mode;
        this.classes = classes;
        this.getChatId = getChatId;
        this.onChanged = onChanged || null;
        this.onBeginEdit = onBeginEdit || null;

        this.ensureMenu();
        this.ensureReactionPicker();
        this.ensureDeleteModal();
        this.ensureForwardModal();
        this.ensureReadersModal();
        this.ensureReactionsModal();
        this.bindMessagesBox();
        this.bindSelectionPanel();
        this.bindComposerBanner();
        this.bindKeyboard();

        // Закрепление приходит и от сокета, и от локального действия —
        // в обоих случаях обновляем строку и снимаем значок с прошлой.
        document.addEventListener("messenger:message-pinned", (event) => {
            this.onMessagePinned({ ...(event.detail || {}), type: "message_pinned" });
        });
        document.addEventListener("messenger:message-unpinned", (event) => {
            this.onMessagePinned({ ...(event.detail || {}), type: "message_unpinned" });
        });
    },

    box() {
        return document.getElementById("messages");
    },

    input() {
        return document.getElementById("message-input");
    },

    // ---------- Настройки общего рендера ----------

    canReact() {
        const chatId = this.getChatId();
        if (chatId === null || chatId === CONFIG.FAVORITES_CHAT_ID) return false;
        return this.isChannel ? Boolean(this.isSubscribed) : true;
    },

    isGroupChat() {
        const chatId = this.getChatId();
        return (
            this.chatType === "group"
            && chatId !== null
            && chatId !== CONFIG.FAVORITES_CHAT_ID
        );
    },

    canInspectReaders() {
        return this.isGroupChat();
    },

    canInspectReactions() {
        return this.isGroupChat();
    },

    // Закреплять сообщения может любой участник чата; в канале — только
    // владелец, потому что остальные там ничего не публикуют.
    canPinMessage(msg) {
        if (!msg || msg.is_deleted) return false;
        const chatId = this.getChatId();
        if (chatId === null || chatId === undefined) return false;
        if (this.isChannel) return this.isOwner;
        return true;
    },

    messageOptions() {
        return {
            classes: this.classes,
            showStatus: !this.isChannel && this.getChatId() !== CONFIG.FAVORITES_CHAT_ID,
            showViews: this.isChannel,
            // Подписи автора зависят от типа чата. Держим их здесь, чтобы
            // перерисовка строки из действий с сообщением не теряла ник.
            showSender: this.chatType === "group" || this.chatType === "channel",
            showSenderForMine: this.chatType === "channel",
            senderClickable: this.chatType === "group",
            groupSenderLabels: this.chatType === "group",
            canReact: this.canReact(),
            canInspectReactions: this.canInspectReactions(),
            onReactionClick: (msg, emoji) => this.toggleReaction(msg, emoji),
            onReactionDetails: (msg, emoji) => this.openReactionsDialog(msg, emoji),
            onReactionPicker: this.mode === "desktop"
                ? (msg, anchor) => this.toggleReactionPicker(msg, anchor)
                : null,
            isSelected: (id) => this.selected.has(id),
            onToggleSelect: (msg) => this.toggleSelection(msg),
            onQuoteClick: (id) => this.jumpToMessage(id),
            findMessage: (id) => this.findMessage(id)
        };
    },

    // Контекст открытого чата: личные/группы/каналы и подписка на канал.
    setChatContext(chatType, subscribed = false, isOwner = false) {
        const prevCanReact = this.canReact();
        const prevCanInspect = this.canInspectReactions();
        this.chatType = chatType || "private";
        this.isChannel = this.chatType === "channel";
        this.isSubscribed = Boolean(subscribed);
        this.isOwner = Boolean(isOwner);
        if (this.isChannel && this.reply) this.clearReply();
        this.closeReactionPicker();
        if (
            prevCanReact !== this.canReact()
            || prevCanInspect !== this.canInspectReactions()
        ) {
            this.refreshVisibleReactionStates();
        }
    },

    refreshVisibleReactionStates() {
        const box = this.box();
        if (!box) return;
        const options = this.messageOptions();
        for (const row of box.querySelectorAll("[data-msg-id]")) {
            if (!row.__message || row.__message.is_deleted) continue;
            row.replaceWith(renderMessage(row.__message, options));
        }
        refreshSenderLabels(box);
    },

    findMessage(messageId) {
        if (messageId === null || messageId === undefined) return null;
        const box = this.box();
        if (!box) return null;
        const row = box.querySelector(`[data-msg-id="${messageId}"]`);
        return row ? row.__message : null;
    },

    jumpToMessage(messageId) {
        const row = this.box()?.querySelector(`[data-msg-id="${messageId}"]`);
        if (!row) {
            UI.toast("Сообщение не загружено");
            return;
        }
        row.scrollIntoView({ behavior: "smooth", block: "center" });
        row.classList.remove("message-jump");
        // Перезапуск анимации, если кликнули по той же цитате дважды
        void row.offsetWidth;
        row.classList.add("message-jump");
        setTimeout(() => row.classList.remove("message-jump"), 1200);
    },

    // ---------- Контекстное меню ----------

    renderEmojiStrip(container, msg) {
        const activeEmoji = (msg.reactions || []).find((item) => item.reacted)?.emoji || null;
        for (const emoji of CONFIG.REACTION_EMOJIS) {
            const btn = UI.el(
                "button",
                "ma-reaction-choice" + (emoji === activeEmoji ? " active" : ""),
                emoji
            );
            btn.type = "button";
            btn.dataset.reactEmoji = emoji;
            btn.setAttribute("aria-label", `Реакция ${emoji}`);
            btn.setAttribute("aria-pressed", emoji === activeEmoji ? "true" : "false");
            container.appendChild(btn);
        }
    },

    positionFloating(node, targetLeft, targetTop) {
        const factor = Preferences.factor();
        const rect = node.getBoundingClientRect();
        const margin = 8;
        const viewWidth = window.innerWidth / factor;
        const viewHeight = window.innerHeight / factor;
        const width = rect.width / factor;
        const height = rect.height / factor;
        const left = Math.min(
            Math.max(margin, targetLeft),
            Math.max(margin, viewWidth - width - margin)
        );
        const top = Math.min(
            Math.max(margin, targetTop),
            Math.max(margin, viewHeight - height - margin)
        );
        node.style.left = `${left}px`;
        node.style.top = `${top}px`;
    },

    ensureMenu() {
        if (this.menu) return;
        const menu = UI.el("div", "ma-menu hidden");
        menu.id = "message-context-menu";
        menu.setAttribute("role", "menu");
        menu.addEventListener("contextmenu", (event) => event.preventDefault());
        menu.addEventListener("click", (event) => {
            const reactBtn = event.target.closest("[data-react-emoji]");
            if (reactBtn) {
                const message = this.menuMessage;
                this.closeMenu();
                this.toggleReaction(message, reactBtn.dataset.reactEmoji);
                return;
            }
            const button = event.target.closest("[data-action]");
            if (!button || button.disabled) return;
            const message = this.menuMessage;
            this.closeMenu();
            this.runAction(button.dataset.action, message);
        });
        // Меню живёт внутри #app-root, чтобы масштаб интерфейса применялся
        // и к нему. Координаты указателя при открытии пересчитываются ниже.
        (document.getElementById("app-root") || document.body).appendChild(menu);
        this.menu = menu;
    },

    openMenu(x, y, msg) {
        if (!msg) return;
        this.closeReactionPicker();
        this.ensureMenu();
        this.menuMessage = msg;
        const menu = this.menu;
        menu.innerHTML = "";

        if (this.canReact() && !msg.is_deleted && msg.status !== "pending") {
            const bar = UI.el("div", "ma-reactions-bar");
            bar.setAttribute("role", "group");
            bar.setAttribute("aria-label", "Реакции");
            this.renderEmojiStrip(bar, msg);
            menu.appendChild(bar);
        }

        const items = this.contextItems(msg);
        for (const item of items) {
            if (item.hidden) continue;
            const button = UI.el(
                "button",
                "ma-menu-item" + (item.danger ? " danger" : "")
            );
            button.type = "button";
            button.dataset.action = item.action;
            button.disabled = Boolean(item.disabled);
            button.appendChild(
                UI.el(
                    "span",
                    "ma-menu-icon" + (item.iconClass ? ` ${item.iconClass}` : ""),
                    item.icon || ""
                )
            );
            const label = UI.el("span", "ma-menu-label", item.label);
            if (item.action === "readers") label.dataset.readersLabel = "1";
            if (item.action === "reactions") label.dataset.reactionsLabel = "1";
            button.appendChild(label);
            menu.appendChild(button);
        }

        menu.classList.remove("hidden");
        menu.style.left = "0px";
        menu.style.top = "0px";

        const factor = Preferences.factor();
        this.positionFloating(menu, x / factor, y / factor);
    },

    ensureReactionPicker() {
        if (this.picker) return;
        const picker = UI.el("div", "ma-reaction-picker hidden");
        picker.id = "message-reaction-picker";
        picker.setAttribute("role", "group");
        picker.setAttribute("aria-label", "Выбрать реакцию");
        picker.addEventListener("click", (event) => {
            const reactBtn = event.target.closest("[data-react-emoji]");
            if (!reactBtn) return;
            const message = this.pickerMessage;
            const emoji = reactBtn.dataset.reactEmoji;
            this.closeReactionPicker();
            this.toggleReaction(message, emoji);
        });
        (document.getElementById("app-root") || document.body).appendChild(picker);
        this.picker = picker;
    },

    toggleReactionPicker(msg, anchor) {
        if (!msg || msg.is_deleted || !this.canReact() || !anchor) return;
        this.closeMenu();
        this.ensureReactionPicker();
        if (
            this.pickerMessageId === msg.id
            && !this.picker.classList.contains("hidden")
        ) {
            this.closeReactionPicker();
            return;
        }

        this.closeReactionPicker();
        this.pickerMessageId = msg.id;
        this.pickerMessage = msg;
        this.picker.innerHTML = "";
        this.renderEmojiStrip(this.picker, msg);

        const row = this.box()?.querySelector(`[data-msg-id="${msg.id}"]`);
        if (row) row.classList.add("picker-open");

        this.picker.classList.remove("hidden");
        this.picker.style.left = "0px";
        this.picker.style.top = "0px";

        const factor = Preferences.factor();
        const anchorRect = anchor.getBoundingClientRect();
        const pickerRect = this.picker.getBoundingClientRect();
        const width = pickerRect.width / factor;
        const height = pickerRect.height / factor;
        const centerX = (anchorRect.left + anchorRect.width / 2) / factor - width / 2;
        const aboveY = anchorRect.top / factor - height - 6;
        const belowY = anchorRect.bottom / factor + 6;
        const targetY = aboveY >= 8 ? aboveY : belowY;
        this.positionFloating(this.picker, centerX, targetY);
    },

    closeReactionPicker() {
        const box = this.box();
        if (box) {
            for (const row of box.querySelectorAll(".picker-open")) {
                row.classList.remove("picker-open");
            }
        }
        if (this.picker) {
            this.picker.classList.add("hidden");
        }
        this.pickerMessageId = null;
        this.pickerMessage = null;
    },

    contextItems(msg) {
        const mine = msg.sender_id === Session.userId();
        if (msg.is_deleted) {
            // У заглушки разрешён только ответ, а в канале ответов нет
            return this.isChannel
                ? [{ action: "select", label: "Выделить", icon: "☑" }]
                : [
                    { action: "reply", label: "Ответить", icon: "↩" },
                    { action: "select", label: "Выделить", icon: "☑" }
                ];
        }

        const items = [
            {
                action: "copy",
                label: "Копировать",
                icon: "⧉",
                disabled: !msg.text
            }
        ];
        if (!this.isChannel) {
            items.push({ action: "reply", label: "Ответить", icon: "↩" });
        }
        items.push({ action: "forward", label: "Переслать", icon: "↪" });
        if (this.canInspectReactions()) {
            const reactionsTotal = (msg.reactions || []).reduce(
                (sum, item) => sum + (Number(item.count) || 0),
                0
            );
            if (reactionsTotal > 0) {
                items.push({
                    action: "reactions",
                    label: `Реакции (${reactionsTotal})`,
                    icon: "☺"
                });
            }
        }
        if (mine) {
            if (this.canInspectReaders()) {
                const readCount = Number(msg.read_by_count) || 0;
                items.push({
                    action: "readers",
                    label: `Прочитали (${readCount})`,
                    icon: "✓✓",
                    iconClass: "ma-menu-icon-checks"
                });
            }
            // Пересланную копию можно удалить, но не изменить; голосовое
            // и видеосообщение тоже не редактируем — у них нет текста.
            if (!msg.forwarded_from_nickname && !msg.audio_url && !msg.video_note_url) {
                items.push({ action: "edit", label: "Редактировать", icon: "✎" });
            }
            items.push({ action: "delete", label: "Удалить", icon: "🗑", danger: true });
        }
        if (this.canPinMessage(msg)) {
            items.push({
                action: msg.is_pinned ? "unpin" : "pin",
                label: msg.is_pinned ? "Открепить" : "Закрепить",
                icon: "📌"
            });
        }
        items.push({ action: "select", label: "Выделить", icon: "☑" });
        return items;
    },

    closeMenu() {
        if (!this.menu) return;
        this.menu.classList.add("hidden");
        this.menuMessage = null;
    },

    runAction(action, msg) {
        if (action === "select") {
            this.enterSelection(msg);
            return;
        }
        if (!msg) return;

        if (action === "copy") this.copyMessages([msg]);
        else if (action === "reply") this.beginReply(msg);
        else if (action === "forward") this.openForwardDialog([msg]);
        else if (action === "reactions") this.openReactionsDialog(msg);
        else if (action === "readers") this.openReadersDialog(msg);
        else if (action === "edit") this.beginEdit(msg);
        else if (action === "delete") this.confirmAndDelete([msg]);
        else if (action === "pin") this.setPinned(msg, true);
        else if (action === "unpin") this.setPinned(msg, false);
    },

    // Закрепление сообщения. Сервер пришлёт событие всем участникам; локальное
    // событие нужно, чтобы полоса обновилась и при отсутствии сокета.
    async setPinned(msg, pinned) {
        if (!this.canPinMessage(msg)) return;
        try {
            const updated = pinned
                ? await API.pinMessage(msg.id)
                : await API.unpinMessage(msg.id);
            UI.toast(pinned ? "Сообщение закреплено" : "Сообщение откреплено");
            const type = pinned ? "message_pinned" : "message_unpinned";
            // В чате закреплено не больше одного сообщения: снимаем значок
            // с предыдущего, не дожидаясь события из сокета.
            this.clearOtherPinnedMarks(msg.id);
            document.dispatchEvent(new CustomEvent(`messenger:${type.replace("_", "-")}`, {
                detail: { ...updated, type }
            }));
        } catch (err) {
            UI.toast(err.message);
        }
    },

    clearOtherPinnedMarks(keepId = null) {
        const box = this.box();
        if (!box) return;
        for (const row of box.querySelectorAll("[data-msg-id]")) {
            if (!row.__message?.is_pinned) continue;
            if (keepId !== null && Number(row.dataset.msgId) === Number(keepId)) continue;
            row.__message.is_pinned = false;
            row.replaceWith(renderMessage(row.__message, this.messageOptions()));
        }
        refreshSenderLabels(box);
    },

    onMessagePinned(detail) {
        if (!detail || Number(detail.chat_id) !== this.getChatId()) return;
        const box = this.box();
        if (detail.type === "message_unpinned") {
            if (box) updateMessageRow(box, detail, this.messageOptions());
            return;
        }
        this.clearOtherPinnedMarks(detail.id);
        if (box) updateMessageRow(box, detail, this.messageOptions());
    },

    async toggleReaction(msg, emoji) {
        if (!msg || msg.is_deleted || !this.canReact()) return;
        const msgId = Number(msg.id);
        if (!Number.isInteger(msgId) || msgId <= 0) return;

        const chatId = this.getChatId();
        const seq = (this.reactionReqSeq.get(msgId) || 0) + 1;
        this.reactionReqSeq.set(msgId, seq);

        try {
            const result = await API.toggleReaction(msgId, emoji);
            if (this.reactionReqSeq.get(msgId) !== seq) return;
            if (this.getChatId() !== chatId) return;
            updateMessageReactions(
                this.box(),
                { message_id: result.message_id, reactions: result.reactions },
                this.messageOptions()
            );
            if (this.reactionsMessageId === msgId) {
                this.refreshReactionsDialog();
            }
        } catch (err) {
            if (this.reactionReqSeq.get(msgId) === seq) {
                UI.toast(err.message);
            }
        }
    },

    // ---------- ПКМ и долгое нажатие ----------

    // Строка сообщения на той же высоте, что и курсор. Благодаря этому ПКМ
    // слева или справа от пузыря открывает меню именно этого сообщения, а
    // клик выше или ниже ленты не делает ничего.
    messageRowAtY(y) {
        const box = this.box();
        if (!box) return null;
        for (const row of box.querySelectorAll("[data-msg-id]")) {
            const rect = row.getBoundingClientRect();
            if (y >= rect.top && y <= rect.bottom) return row;
        }
        return null;
    },

    // Смахивание влево — быстрый ответ. В канале ответов нет, а в режиме
    // выбора жест не должен мешать отмечать сообщения.
    canSwipeReply(row) {
        if (this.mode !== "mobile" || this.selectionMode || this.isChannel) {
            return false;
        }
        return Boolean(row?.__message);
    },

    bindMessagesBox() {
        const box = this.box();
        if (!box) return;

        box.addEventListener("contextmenu", (event) => {
            event.preventDefault();
            if (Date.now() - this.lastLongPressAt < 700) return;
            const row = event.target.closest("[data-msg-id]")
                || this.messageRowAtY(event.clientY);
            if (!row) return;
            this.openMenu(event.clientX, event.clientY, row.__message);
        });

        // В режиме выбора клик по сообщению переключает галочку, а не открывает
        // картинку или цитату.
        box.addEventListener("click", (event) => {
            if (!this.selectionMode) return;
            if (event.target.closest(".message-select")) return;
            const row = event.target.closest("[data-msg-id]");
            if (!row) return;
            event.preventDefault();
            event.stopPropagation();
            this.toggleSelection(row.__message);
        }, true);

        box.addEventListener("dblclick", (event) => {
            if (this.selectionMode || !this.canReact()) return;
            if (!event.target.closest(".message-bubble, .m-bubble")) return;
            if (
                event.target.closest(
                    ".message-reaction-pill, .message-quote.clickable, .message-image, .m-message-image, .message-react-btn, button, a"
                )
            ) {
                return;
            }
            const row = event.target.closest("[data-msg-id]");
            const msg = row?.__message;
            if (!msg || msg.is_deleted || typeof msg.id !== "number") return;
            window.getSelection?.()?.removeAllRanges?.();
            this.toggleReaction(msg, Preferences.quickReaction());
        });

        box.addEventListener("scroll", () => {
            this.closeMenu();
            this.closeReactionPicker();
        }, { passive: true });
        window.addEventListener("resize", () => {
            this.closeMenu();
            this.closeReactionPicker();
        });

        if (this.mode === "mobile") this.bindLongPress(box);
    },

    bindLongPress(box) {
        let timer = null;
        let startX = 0;
        let startY = 0;
        let moved = false;
        let longFired = false;
        let targetRow = null;
        let lastTap = null;
        let swipeRow = null;
        let swipeOffset = 0;
        let swiping = false;

        const cancel = () => {
            if (timer) clearTimeout(timer);
            timer = null;
            targetRow = null;
        };

        // Возвращаем пузырь на место. Во время перетаскивания transform
        // обновляется без анимации, после отпускания — плавно.
        const resetSwipe = (animate = true) => {
            const row = swipeRow;
            swipeRow = null;
            swipeOffset = 0;
            if (!row || !row.isConnected) return;

            row.classList.remove("swipe-active");
            if (!animate) {
                row.classList.remove("swipe-snap");
                row.style.removeProperty("--swipe-x");
                row.style.removeProperty("--swipe-progress");
                return;
            }

            row.classList.add("swipe-snap");
            row.style.setProperty("--swipe-x", "0px");
            row.style.setProperty("--swipe-progress", "0");
            setTimeout(() => {
                if (row.classList.contains("swipe-active")) return;
                row.classList.remove("swipe-snap");
                row.style.removeProperty("--swipe-x");
                row.style.removeProperty("--swipe-progress");
            }, 220);
        };

        box.addEventListener("pointerdown", (event) => {
            if (event.pointerType === "mouse") return;
            if (event.button !== undefined && event.button !== 0) return;
            cancel();
            resetSwipe(false);
            startX = event.clientX;
            startY = event.clientY;
            moved = false;
            longFired = false;
            swiping = false;
            targetRow = event.target.closest("[data-msg-id]")
                || this.messageRowAtY(startY);
            // Долгое нажатие выше или ниже сообщений ничего не открывает.
            if (!targetRow) return;
            timer = setTimeout(() => {
                timer = null;
                longFired = true;
                lastTap = null;
                this.suppressClick = true;
                this.lastLongPressAt = Date.now();
                if (navigator.vibrate) navigator.vibrate(10);
                this.openMenu(
                    startX,
                    startY,
                    targetRow ? targetRow.__message : null
                );
            }, LONG_PRESS_MS);
        }, { passive: true });

        box.addEventListener("pointermove", (event) => {
            const dx = event.clientX - startX;
            const dy = event.clientY - startY;

            if (!swiping) {
                // Горизонтальный жест должен быть заметно «левее» вертикального,
                // иначе это обычная прокрутка ленты.
                if (
                    dx < -SWIPE_START_PX
                    && Math.abs(dx) > Math.abs(dy) * 1.15
                    && this.canSwipeReply(targetRow)
                ) {
                    const row = targetRow;
                    swiping = true;
                    moved = true;
                    if (timer) clearTimeout(timer);
                    timer = null;
                    swipeRow = row;
                    swipeRow.classList.add("swipe-active");
                    try {
                        box.setPointerCapture(event.pointerId);
                    } catch (err) {
                        // Некоторые браузеры не дают захватить указатель
                        // в passive-обработчике — жест всё равно работает.
                    }
                } else {
                    if (Math.abs(dx) > 10 || Math.abs(dy) > 10) {
                        moved = true;
                        // Долгое нажатие отменяем, но строку запоминаем:
                        // палец ещё может уйти в горизонтальный свайп.
                        if (timer) clearTimeout(timer);
                        timer = null;
                    }
                    // Началась именно вертикальная прокрутка — быстрый ответ
                    // больше не запускаем, иначе лента будет «отвечать» сама.
                    if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) {
                        targetRow = null;
                    }
                }
            }

            if (!swiping || !swipeRow) return;
            swipeOffset = Math.max(-SWIPE_MAX_PX, Math.min(0, dx));
            const progress = Math.min(1, Math.abs(swipeOffset) / SWIPE_REPLY_PX);
            swipeRow.style.setProperty("--swipe-x", `${swipeOffset}px`);
            swipeRow.style.setProperty("--swipe-progress", progress.toFixed(3));
        }, { passive: true });

        box.addEventListener("pointerup", (event) => {
            cancel();

            if (swiping) {
                const row = swipeRow;
                const message = row?.__message;
                const trigger = swipeOffset <= -SWIPE_REPLY_PX
                    && this.canSwipeReply(row);

                resetSwipe(true);
                swiping = false;
                lastTap = null;
                // После свайпа браузер может прислать click по картинке —
                // гасим его, как и после долгого нажатия.
                this.suppressClick = true;
                setTimeout(() => {
                    this.suppressClick = false;
                }, 400);

                if (trigger && message) {
                    if (navigator.vibrate) navigator.vibrate(10);
                    this.beginReply(message);
                }
                return;
            }

            if (event.pointerType === "mouse" || moved || longFired) return;
            if (this.selectionMode || !this.canReact()) return;
            if (!event.target.closest(".message-bubble, .m-bubble")) {
                lastTap = null;
                return;
            }
            if (
                event.target.closest(
                    ".message-reaction-pill, .message-quote.clickable, .message-image, .m-message-image, button, a"
                )
            ) {
                lastTap = null;
                return;
            }
            const row = event.target.closest("[data-msg-id]");
            const msg = row?.__message;
            if (!msg || msg.is_deleted || typeof msg.id !== "number") {
                lastTap = null;
                return;
            }
            const now = Date.now();
            if (lastTap && lastTap.msgId === msg.id && now - lastTap.time < 320) {
                lastTap = null;
                this.toggleReaction(msg, Preferences.quickReaction());
            } else {
                lastTap = { msgId: msg.id, time: now };
            }
        }, { passive: true });
        box.addEventListener("pointercancel", () => {
            cancel();
            if (swiping) {
                swiping = false;
                resetSwipe(true);
            }
            lastTap = null;
        }, { passive: true });

        // После долгого нажатия браузер может прислать click — не даём ему
        // открыть картинку или переключить сообщение ещё раз.
        box.addEventListener("click", (event) => {
            if (!this.suppressClick) return;
            this.suppressClick = false;
            event.preventDefault();
            event.stopPropagation();
        }, true);
    },

    // ---------- Выбор нескольких сообщений ----------

    enterSelection(msg = null) {
        this.selectionMode = true;
        this.selected.clear();
        if (msg) this.selected.set(msg.id, msg);
        this.box()?.classList.add("selection-mode");
        this.syncSelectionUI();
    },

    exitSelection() {
        this.selectionMode = false;
        this.selected.clear();
        this.box()?.classList.remove("selection-mode");
        this.syncSelectionUI();
    },

    toggleSelection(msg) {
        if (!msg) return;
        if (!this.selectionMode) {
            this.enterSelection(msg);
            return;
        }
        if (this.selected.has(msg.id)) this.selected.delete(msg.id);
        else this.selected.set(msg.id, msg);
        this.syncSelectionUI();
    },

    selectedMessages() {
        const box = this.box();
        if (!box) return [];
        return [...box.querySelectorAll("[data-msg-id]")]
            .map((row) => row.__message)
            .filter((msg) => msg && this.selected.has(msg.id));
    },

    syncSelectionUI() {
        // Сняли последнюю галочку — режим выделения закрывается сам.
        if (this.selectionMode && this.selected.size === 0) {
            this.exitSelection();
            return;
        }
        const box = this.box();
        if (box) {
            for (const row of box.querySelectorAll("[data-msg-id]")) {
                const selected = this.selected.has(row.__message?.id);
                row.classList.toggle("selected", selected);
                const check = row.querySelector(".message-select");
                if (check) {
                    check.classList.toggle("checked", selected);
                    check.setAttribute("aria-checked", selected ? "true" : "false");
                    check.title = selected ? "Снять выбор" : "Выбрать";
                }
            }
        }
        this.renderSelectionPanel();
    },

    bindSelectionPanel() {
        const panel = document.getElementById("selection-panel");
        if (!panel) return;
        panel.addEventListener("click", (event) => {
            const button = event.target.closest("[data-selection-action]");
            if (!button || button.disabled) return;
            const action = button.dataset.selectionAction;
            const items = this.selectedMessages();
            if (action === "cancel") {
                this.exitSelection();
                return;
            }
            if (action === "copy") {
                this.copyMessages(items);
                this.exitSelection();
            } else if (action === "reply" && items.length === 1) {
                this.exitSelection();
                this.beginReply(items[0]);
            } else if (action === "forward" && items.length) {
                this.openForwardDialog(items);
            } else if (action === "edit" && items.length === 1) {
                this.exitSelection();
                this.beginEdit(items[0]);
            } else if (action === "delete" && items.length) {
                this.confirmAndDelete(items);
            }
        });
    },

    renderSelectionPanel() {
        const panel = document.getElementById("selection-panel");
        if (!panel) return;
        panel.classList.toggle("hidden", !this.selectionMode);
        if (!this.selectionMode) return;

        const items = this.selectedMessages();
        const count = document.getElementById("selection-count");
        if (count) {
            count.textContent = items.length
                ? `Выбрано: ${items.length}`
                : "Выберите сообщения";
        }

        const one = items.length === 1 ? items[0] : null;
        const canCopy = items.some((msg) => msg.text && !msg.is_deleted);
        const canForward = items.length > 0 && items.every((msg) => !msg.is_deleted);
        const canDelete = items.length > 0 && items.every(
            (msg) => msg.sender_id === Session.userId() && !msg.is_deleted
        );
        const canReply = Boolean(one) && !this.isChannel;
        const canEdit = Boolean(
            one
            && one.sender_id === Session.userId()
            && !one.is_deleted
            && !one.forwarded_from_nickname
            && !one.audio_url
            && !one.video_note_url
        );

        const states = {
            copy: canCopy,
            reply: canReply,
            forward: canForward,
            edit: canEdit,
            delete: canDelete
        };
        for (const button of panel.querySelectorAll("[data-selection-action]")) {
            const action = button.dataset.selectionAction;
            if (action in states) button.disabled = !states[action];
        }
    },

    // ---------- Копирование ----------

    async copyMessages(messages) {
        const text = messages
            .filter((msg) => msg && msg.text && !msg.is_deleted)
            .map((msg) => msg.text)
            .join("\n");
        if (!text) {
            UI.toast("Нет текста для копирования");
            return;
        }

        try {
            await navigator.clipboard.writeText(text);
        } catch (err) {
            // На http-стенде Clipboard API может быть недоступен
            const area = document.createElement("textarea");
            area.value = text;
            area.setAttribute("readonly", "");
            area.style.position = "fixed";
            area.style.opacity = "0";
            document.body.appendChild(area);
            area.select();
            document.execCommand("copy");
            area.remove();
        }
        UI.toast("Скопировано");
    },

    // ---------- Ответ и правка в нижнем поле ----------

    banner() {
        return document.getElementById("composer-banner");
    },

    showBanner(kind, label, title, preview) {
        const banner = this.banner();
        if (!banner) return;
        banner.classList.remove("hidden");
        banner.dataset.kind = kind;
        const labelNode = document.getElementById("composer-banner-label");
        const titleNode = document.getElementById("composer-banner-title");
        const previewNode = document.getElementById("composer-banner-preview");
        const fileNode = document.getElementById("composer-banner-file");
        if (labelNode) labelNode.textContent = label;
        if (titleNode) titleNode.textContent = title || "";
        if (previewNode) previewNode.textContent = preview || "";
        if (fileNode) {
            fileNode.textContent = "";
            fileNode.classList.add("hidden");
        }
    },

    hideBannerIfIdle() {
        if (this.reply || this.edit) return;
        const banner = this.banner();
        if (banner) banner.classList.add("hidden");
        const fileNode = document.getElementById("composer-banner-file");
        if (fileNode) {
            fileNode.textContent = "";
            fileNode.classList.add("hidden");
        }
    },

    bindComposerBanner() {
        const cancel = document.getElementById("composer-banner-cancel");
        if (!cancel) return;
        cancel.addEventListener("click", () => {
            if (this.edit) this.cancelEdit();
            else this.clearReply();
        });
    },

    beginReply(msg) {
        if (!msg) return;
        // В канале ответы на посты не предусмотрены
        if (this.isChannel) return;
        if (this.edit) this.cancelEdit();
        this.reply = msg;
        const preview = msg.is_deleted
            ? "Сообщение удалено"
            : (msg.text
                || (msg.video_note_url
                    ? "📹 Видеосообщение"
                    : msg.audio_url
                    ? "🎤 Голосовое сообщение"
                    : messageMediaUrls(msg).length
                    ? "📷 Изображение"
                    : "Сообщение"));
        this.showBanner(
            "reply",
            "Ответ",
            msg.sender_nickname || "Сообщение",
            preview
        );
        this.input()?.focus();
    },

    replyToId() {
        return this.reply ? this.reply.id : null;
    },

    clearReply() {
        this.reply = null;
        this.hideBannerIfIdle();
    },

    beginEdit(msg) {
        if (!msg) return;
        if (
            msg.sender_id !== Session.userId()
            || msg.is_deleted
            || msg.forwarded_from_nickname
            || msg.audio_url
            || msg.video_note_url
        ) return;

        if (this.edit && this.edit.message.id === msg.id) {
            this.input()?.focus();
            return;
        }
        if (this.edit) this.cancelEdit();
        this.reply = null;
        // Неотправленные фото к правке не относятся: иначе Enter отправил бы
        // их отдельным сообщением вместо сохранения изменений.
        this.onBeginEdit?.();

        const input = this.input();
        this.edit = {
            message: msg,
            file: null,
            draftBackup: input ? input.value : ""
        };

        if (input) {
            input.value = msg.text || "";
            this.resizeInput(input);
            input.focus();
            input.setSelectionRange(input.value.length, input.value.length);
        }

        const preview = messageMediaUrls(msg).length && !msg.text
            ? "Подпись к изображению"
            : (msg.text || "Без текста");
        this.showBanner("edit", "Редактирование", "Изменение сообщения", preview);
    },

    setEditImage(file) {
        if (!this.edit || !file) return;
        this.edit.file = file;
        const fileNode = document.getElementById("composer-banner-file");
        if (fileNode) {
            fileNode.textContent = `Новое изображение: ${file.name}`;
            fileNode.classList.remove("hidden");
        }
    },

    resizeInput(input) {
        if (!input) return;
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 240) + "px";
    },

    cancelEdit(restoreDraft = true) {
        if (!this.edit) return;
        const input = this.input();
        const backup = this.edit.draftBackup;
        this.edit = null;
        if (input && restoreDraft) {
            input.value = backup || "";
            this.resizeInput(input);
        }
        this.hideBannerIfIdle();
    },

    isEditing() {
        return Boolean(this.edit);
    },

    canSaveEdit(text) {
        if (!this.edit) return false;
        const hasText = Boolean(text && text.trim());
        const hasImage = Boolean(
            this.edit.file || messageMediaUrls(this.edit.message).length
        );
        if (!hasText && !hasImage) {
            UI.toast("Введите текст или прикрепите изображение");
            return false;
        }
        return true;
    },

    async saveEdit(text) {
        if (!this.edit) return false;
        const { message, file, draftBackup } = this.edit;
        const updated = await API.editMessage(message.id, text, file);

        const box = this.box();
        if (box) updateMessageRow(box, updated, this.messageOptions());
        if (this.selected.has(updated.id)) this.selected.set(updated.id, updated);

        const input = this.input();
        this.edit = null;
        if (input) {
            input.value = draftBackup || "";
            this.resizeInput(input);
        }
        this.hideBannerIfIdle();
        UI.toast("Сообщение изменено");
        await this.changed();
        return true;
    },

    // ---------- Удаление ----------

    async confirmAndDelete(messages) {
        if (!messages.length) return;
        const ok = await this.confirmDelete(messages.length);
        if (!ok) return;

        const ids = messages.map((msg) => msg.id);
        try {
            const response = ids.length === 1
                ? await API.deleteMessage(ids[0])
                : await API.deleteMessages(ids);
            const results = Array.isArray(response) ? response : [response];
            const box = this.box();

            for (const item of results) {
                if (item.removed) removeMessageRow(box, item.id);
                else if (item.message) {
                    updateMessageRow(box, item.message, this.messageOptions());
                }
                this.markQuotesDeleted(box, item.id);
                this.selected.delete(item.id);
            }

            this.exitSelection();
            UI.toast(
                results.length === 1 && results[0].removed
                    ? "Удалено из «Избранного»"
                    : "Сообщение удалено"
            );
            await this.changed();
        } catch (err) {
            UI.toast(err.message);
        }
    },

    markQuotesDeleted(box, messageId) {
        if (!box) return;
        for (const quote of box.querySelectorAll(
            `.message-quote[data-reply-id="${messageId}"]`
        )) {
            const text = quote.querySelector(".message-quote-text");
            if (text) text.textContent = "Сообщение удалено";
            quote.classList.remove("clickable");
            quote.removeAttribute("title");
        }
    },

    // ---------- Обработка событий WebSocket ----------

    onMessageEdited(msg) {
        const chatId = this.getChatId();
        if (Number(msg.chat_id) !== chatId) {
            this.changed();
            return;
        }
        const box = this.box();
        if (box) updateMessageRow(box, msg, this.messageOptions());
        if (this.selected.has(msg.id)) this.selected.set(msg.id, msg);
        this.syncSelectionUI();
        this.changed();
    },

    onMessageDeleted(msg) {
        const chatId = this.getChatId();
        if (Number(msg.chat_id) !== chatId) {
            this.changed();
            return;
        }

        const box = this.box();
        if (msg.removed || chatId === CONFIG.FAVORITES_CHAT_ID) {
            removeMessageRow(box, msg.id);
        } else {
            updateMessageRow(box, msg, this.messageOptions());
        }
        if (Number(msg.id) === this.readersMessageId) {
            this.closeReadersModal();
        }
        if (Number(msg.id) === this.reactionsMessageId) {
            this.closeReactionsModal();
        }
        if (Number(msg.id) === this.pickerMessageId) {
            this.closeReactionPicker();
        }
        this.markQuotesDeleted(box, msg.id);
        this.selected.delete(msg.id);
        this.syncSelectionUI();
        this.changed();
    },

    onReceiptsUpdated(chatId) {
        if (Number(chatId) !== this.getChatId()) return;
        if (this.menu && !this.menu.classList.contains("hidden") && this.menuMessage) {
            const fresh = this.findMessage(this.menuMessage.id);
            const label = this.menu.querySelector("[data-readers-label]");
            if (fresh && label) {
                this.menuMessage = fresh;
                label.textContent = `Прочитали (${Number(fresh.read_by_count) || 0})`;
            }
        }
        if (this.readersMessageId !== null) {
            this.refreshReadersDialog();
        }
    },

    onChatUpdated(chatId) {
        if (Number(chatId) !== this.getChatId()) return;
        if (this.readersMessageId !== null) {
            this.refreshReadersDialog();
        }
    },

    onAccountDeleted() {
        if (this.readersMessageId !== null) {
            this.refreshReadersDialog();
        }
        if (this.reactionsMessageId !== null) {
            this.refreshReactionsDialog();
        }
    },

    onMessageReactions(detail) {
        if (!detail || Number(detail.chat_id) !== this.getChatId()) return;
        const msgId = Number(detail.message_id);
        const box = this.box();
        if (box) {
            updateMessageReactions(box, detail, this.messageOptions());
        }
        if (this.menu && !this.menu.classList.contains("hidden") && this.menuMessage?.id === msgId) {
            const fresh = this.findMessage(msgId);
            if (fresh) {
                this.menuMessage = fresh;
                const activeEmoji = (fresh.reactions || []).find((item) => item.reacted)?.emoji || null;
                for (const btn of this.menu.querySelectorAll("[data-react-emoji]")) {
                    const active = btn.dataset.reactEmoji === activeEmoji;
                    btn.classList.toggle("active", active);
                    btn.setAttribute("aria-pressed", active ? "true" : "false");
                }
                const label = this.menu.querySelector("[data-reactions-label]");
                if (label) {
                    const total = (fresh.reactions || []).reduce(
                        (sum, item) => sum + (Number(item.count) || 0),
                        0
                    );
                    label.textContent = `Реакции (${total})`;
                }
            }
        }
        if (this.reactionsMessageId === msgId) {
            this.refreshReactionsDialog();
        }
    },

    // ---------- Диалог «Прочитали» ----------

    ensureReadersModal() {
        if (document.getElementById("ma-readers-modal")) return;
        const modal = UI.el("div", "ma-modal hidden");
        modal.id = "ma-readers-modal";
        modal.setAttribute("aria-hidden", "true");

        const backdrop = UI.el("div", "ma-modal-backdrop");
        backdrop.addEventListener("click", () => this.closeReadersModal());

        const dialog = UI.el("div", "ma-dialog ma-dialog-small");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        dialog.setAttribute("aria-labelledby", "ma-readers-title");

        const title = UI.el("h2", "ma-dialog-title", "Прочитали");
        title.id = "ma-readers-title";
        const subtitle = UI.el("p", "ma-dialog-subtitle");
        subtitle.id = "ma-readers-subtitle";

        const list = UI.el("div", "ma-readers-list");
        list.id = "ma-readers-list";

        const actions = UI.el("div", "ma-dialog-actions");
        const close = UI.el("button", "ma-btn ma-btn-ghost", "Закрыть");
        close.type = "button";
        close.addEventListener("click", () => this.closeReadersModal());
        actions.appendChild(close);

        dialog.append(title, subtitle, list, actions);
        modal.append(backdrop, dialog);
        document.body.appendChild(modal);
    },

    async openReadersDialog(msg) {
        if (!msg || msg.is_deleted || !this.canInspectReaders()) return;
        this.ensureReadersModal();
        const modal = document.getElementById("ma-readers-modal");
        const subtitle = document.getElementById("ma-readers-subtitle");
        const list = document.getElementById("ma-readers-list");

        this.readersMessageId = msg.id;
        if (subtitle) subtitle.textContent = "";
        if (list) {
            list.innerHTML = "";
            list.appendChild(UI.el("div", "loading", "Загрузка…"));
        }
        modal.classList.remove("hidden");
        modal.setAttribute("aria-hidden", "false");

        await this.refreshReadersDialog({ showError: true });
    },

    async refreshReadersDialog({ showError = false } = {}) {
        const msgId = this.readersMessageId;
        if (msgId === null) return;
        const seq = ++this.readersSeq;
        const subtitle = document.getElementById("ma-readers-subtitle");
        const list = document.getElementById("ma-readers-list");

        try {
            const data = await API.getMessageReaders(msgId);
            if (seq !== this.readersSeq || this.readersMessageId !== msgId) return;

            const readers = Array.isArray(data.readers) ? data.readers : [];
            const total = Number(data.total_eligible) || 0;
            const current = this.findMessage(msgId);
            if (current) current.read_by_count = readers.length;

            if (subtitle) {
                if (total > 1) {
                    subtitle.textContent = `Прочитали ${readers.length} из ${total}`;
                } else if (readers.length > 0) {
                    subtitle.textContent = "Прочитано собеседником";
                } else {
                    subtitle.textContent = "Пока никто не прочитал";
                }
            }

            if (list) {
                list.innerHTML = "";
                if (!readers.length) {
                    list.appendChild(
                        UI.el("div", "ma-readers-empty", "Сообщение ещё никто не прочитал")
                    );
                } else {
                    for (const reader of readers) {
                        const item = UI.el("div", "ma-reader-item");
                        item.appendChild(
                            UI.avatar(
                                reader.nickname,
                                reader.avatar_url,
                                "user-search-avatar ma-reader-avatar"
                            )
                        );
                        const text = UI.el("div", "ma-reader-text");
                        text.appendChild(UI.el("div", "ma-reader-name", reader.nickname));
                        if (reader.username) {
                            text.appendChild(UI.el("div", "ma-reader-username", reader.username));
                        }
                        item.appendChild(text);
                        list.appendChild(item);
                    }
                }
            }
        } catch (err) {
            if (seq !== this.readersSeq || this.readersMessageId !== msgId) return;
            if (showError && list) {
                list.innerHTML = "";
                list.appendChild(UI.el("div", "ma-dialog-error", err.message));
            }
        }
    },

    closeReadersModal() {
        const modal = document.getElementById("ma-readers-modal");
        if (!modal) return;
        modal.classList.add("hidden");
        modal.setAttribute("aria-hidden", "true");
        this.readersMessageId = null;
        this.readersSeq += 1;
    },

    // ---------- Диалог реакций ----------

    ensureReactionsModal() {
        if (document.getElementById("ma-reactions-modal")) return;
        const modal = UI.el("div", "ma-modal hidden");
        modal.id = "ma-reactions-modal";
        modal.setAttribute("aria-hidden", "true");

        const backdrop = UI.el("div", "ma-modal-backdrop");
        backdrop.addEventListener("click", () => this.closeReactionsModal());

        const dialog = UI.el("div", "ma-dialog ma-dialog-small");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        dialog.setAttribute("aria-labelledby", "ma-reactions-title");

        const title = UI.el("h2", "ma-dialog-title", "Реакции");
        title.id = "ma-reactions-title";
        const subtitle = UI.el("p", "ma-dialog-subtitle");
        subtitle.id = "ma-reactions-subtitle";

        const tabs = UI.el("div", "ma-reactions-tabs hidden");
        tabs.id = "ma-reactions-tabs";
        tabs.addEventListener("click", (event) => {
            const tab = event.target.closest("[data-reaction-filter]");
            if (!tab) return;
            this.reactionsFilter = tab.dataset.reactionFilter;
            this.renderReactionsModalContent();
        });

        const list = UI.el("div", "ma-readers-list");
        list.id = "ma-reactions-list";

        const actions = UI.el("div", "ma-dialog-actions");
        const close = UI.el("button", "ma-btn ma-btn-ghost", "Закрыть");
        close.type = "button";
        close.addEventListener("click", () => this.closeReactionsModal());
        actions.appendChild(close);

        dialog.append(title, subtitle, tabs, list, actions);
        modal.append(backdrop, dialog);
        document.body.appendChild(modal);
    },

    async openReactionsDialog(msg, initialEmoji = "all") {
        if (!msg || msg.is_deleted || !this.canInspectReactions()) return;
        this.ensureReactionsModal();
        const modal = document.getElementById("ma-reactions-modal");
        const subtitle = document.getElementById("ma-reactions-subtitle");
        const tabs = document.getElementById("ma-reactions-tabs");
        const list = document.getElementById("ma-reactions-list");

        this.reactionsMessageId = msg.id;
        this.reactionsFilter = initialEmoji || "all";
        this.reactionsData = null;
        if (subtitle) subtitle.textContent = "";
        if (tabs) {
            tabs.innerHTML = "";
            tabs.classList.add("hidden");
        }
        if (list) {
            list.innerHTML = "";
            list.appendChild(UI.el("div", "loading", "Загрузка…"));
        }
        modal.classList.remove("hidden");
        modal.setAttribute("aria-hidden", "false");

        await this.refreshReactionsDialog({ showError: true });
    },

    async refreshReactionsDialog({ showError = false } = {}) {
        const msgId = this.reactionsMessageId;
        if (msgId === null) return;
        const seq = ++this.reactionsSeq;
        const list = document.getElementById("ma-reactions-list");

        try {
            const data = await API.getMessageReactions(msgId);
            if (seq !== this.reactionsSeq || this.reactionsMessageId !== msgId) return;
            this.reactionsData = data;
            this.renderReactionsModalContent();
        } catch (err) {
            if (seq !== this.reactionsSeq || this.reactionsMessageId !== msgId) return;
            if (showError && list) {
                list.innerHTML = "";
                list.appendChild(UI.el("div", "ma-dialog-error", err.message));
            }
        }
    },

    renderReactionsModalContent() {
        const data = this.reactionsData;
        if (!data) return;
        const subtitle = document.getElementById("ma-reactions-subtitle");
        const tabs = document.getElementById("ma-reactions-tabs");
        const list = document.getElementById("ma-reactions-list");
        const authors = Array.isArray(data.authors) ? data.authors : [];
        const summaries = Array.isArray(data.summaries) ? data.summaries : [];
        const total = Number(data.total_count) || authors.length;

        if (
            this.reactionsFilter !== "all"
            && !summaries.some((item) => item.emoji === this.reactionsFilter)
        ) {
            this.reactionsFilter = "all";
        }

        if (subtitle) {
            subtitle.textContent = total > 0
                ? `Всего реакций: ${total}`
                : "Пока никто не поставил реакцию";
        }

        if (tabs) {
            tabs.innerHTML = "";
            if (summaries.length > 1) {
                tabs.classList.remove("hidden");
                const allBtn = UI.el(
                    "button",
                    "ma-reactions-tab" + (this.reactionsFilter === "all" ? " active" : ""),
                    `Все ${total}`
                );
                allBtn.type = "button";
                allBtn.dataset.reactionFilter = "all";
                tabs.appendChild(allBtn);

                for (const item of summaries) {
                    const btn = UI.el(
                        "button",
                        "ma-reactions-tab" + (this.reactionsFilter === item.emoji ? " active" : ""),
                        `${item.emoji} ${item.count}`
                    );
                    btn.type = "button";
                    btn.dataset.reactionFilter = item.emoji;
                    tabs.appendChild(btn);
                }
            } else {
                tabs.classList.add("hidden");
            }
        }

        if (list) {
            list.innerHTML = "";
            const visible = this.reactionsFilter === "all"
                ? authors
                : authors.filter((author) => author.emoji === this.reactionsFilter);
            if (!visible.length) {
                list.appendChild(
                    UI.el("div", "ma-readers-empty", "Реакций пока нет")
                );
                return;
            }
            for (const author of visible) {
                const item = UI.el("div", "ma-reader-item ma-reaction-author-item");
                item.appendChild(
                    UI.avatar(
                        author.nickname,
                        author.avatar_url,
                        "user-search-avatar ma-reader-avatar"
                    )
                );
                const text = UI.el("div", "ma-reader-text");
                text.appendChild(UI.el("div", "ma-reader-name", author.nickname));
                if (author.username) {
                    text.appendChild(UI.el("div", "ma-reader-username", author.username));
                }
                const emoji = UI.el("span", "ma-reaction-author-emoji", author.emoji);
                item.append(text, emoji);
                list.appendChild(item);
            }
        }
    },

    closeReactionsModal() {
        const modal = document.getElementById("ma-reactions-modal");
        if (!modal) return;
        modal.classList.add("hidden");
        modal.setAttribute("aria-hidden", "true");
        this.reactionsMessageId = null;
        this.reactionsData = null;
        this.reactionsFilter = "all";
        this.reactionsSeq += 1;
    },

    // ---------- Диалог пересылки ----------

    ensureForwardModal() {
        if (document.getElementById("ma-forward-modal")) return;
        const modal = UI.el("div", "ma-modal hidden");
        modal.id = "ma-forward-modal";
        modal.setAttribute("aria-hidden", "true");

        const backdrop = UI.el("div", "ma-modal-backdrop");
        backdrop.addEventListener("click", () => this.closeForwardDialog());

        const dialog = UI.el("div", "ma-dialog");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        dialog.setAttribute("aria-labelledby", "ma-forward-title");

        const title = UI.el("h2", "ma-dialog-title", "Переслать сообщение");
        title.id = "ma-forward-title";
        const subtitle = UI.el(
            "p",
            "ma-dialog-subtitle",
            "Выберите один или несколько чатов"
        );
        const list = UI.el("div", "ma-forward-chats");
        list.id = "ma-forward-chats";

        const keepLabel = UI.el("label", "ma-check");
        const keep = document.createElement("input");
        keep.type = "checkbox";
        keep.id = "ma-forward-keep-reply";
        keepLabel.appendChild(keep);
        keepLabel.appendChild(document.createTextNode(" Сохранить ответ"));

        const actions = UI.el("div", "ma-dialog-actions");
        const cancel = UI.el("button", "ma-btn ma-btn-ghost", "Отмена");
        cancel.type = "button";
        cancel.addEventListener("click", () => this.closeForwardDialog());
        const submit = UI.el("button", "ma-btn", "Переслать");
        submit.type = "button";
        submit.id = "ma-forward-submit";
        submit.addEventListener("click", () => this.submitForward());
        actions.append(cancel, submit);

        dialog.append(title, subtitle, list, keepLabel, actions);
        modal.append(backdrop, dialog);
        document.body.appendChild(modal);
    },

    async openForwardDialog(messages) {
        const items = messages.filter((msg) => msg && !msg.is_deleted);
        if (!items.length) {
            UI.toast("Удалённое сообщение нельзя переслать");
            return;
        }

        this.forwardMessages = items;
        this.ensureForwardModal();
        const modal = document.getElementById("ma-forward-modal");
        const list = document.getElementById("ma-forward-chats");
        const title = document.getElementById("ma-forward-title");
        const keep = document.getElementById("ma-forward-keep-reply");
        const submit = document.getElementById("ma-forward-submit");

        title.textContent = items.length === 1
            ? "Переслать сообщение"
            : `Переслать ${items.length} сообщений`;
        if (keep) {
            const hasReply = items.some(
                (msg) => msg.reply_to_id != null || msg.reply_to_text || msg.reply_to_nickname
            );
            keep.checked = false;
            keep.disabled = !hasReply;
            keep.parentElement.title = hasReply
                ? "Сохранить цитату ответа в пересланной копии"
                : "В выбранных сообщениях нет ответов";
        }
        if (submit) {
            submit.disabled = false;
            submit.textContent = "Переслать";
        }

        list.innerHTML = "";
        list.appendChild(UI.el("div", "loading", "Загрузка чатов…"));
        modal.classList.remove("hidden");
        modal.setAttribute("aria-hidden", "false");

        try {
            const { chats } = await API.getChats();
            list.innerHTML = "";
            for (const chat of chats) {
                const label = UI.el("label", "ma-forward-chat");
                const check = document.createElement("input");
                check.type = "checkbox";
                check.value = chat.id;
                check.className = "ma-forward-check";
                const name = UI.el(
                    "span",
                    "ma-forward-chat-title",
                    chat.title
                );
                const type = UI.el(
                    "span",
                    "ma-forward-chat-type",
                    chat.chat_type === "group"
                        ? "группа"
                        : (chat.is_favorites ? "личная папка" : "личный чат")
                );
                const text = UI.el("span", "ma-forward-chat-text");
                text.append(name, type);
                label.append(check, text);
                list.appendChild(label);
            }
        } catch (err) {
            list.innerHTML = "";
            list.appendChild(UI.el("div", "ma-dialog-error", err.message));
        }
    },

    closeForwardDialog() {
        const modal = document.getElementById("ma-forward-modal");
        if (!modal) return;
        modal.classList.add("hidden");
        modal.setAttribute("aria-hidden", "true");
        this.forwardMessages = [];
    },

    async submitForward() {
        const modal = document.getElementById("ma-forward-modal");
        if (!modal || modal.classList.contains("hidden")) return;

        const chatIds = [...modal.querySelectorAll(".ma-forward-check:checked")]
            .map((input) => Number(input.value))
            .filter((id) => Number.isInteger(id));
        if (!chatIds.length) {
            UI.toast("Выберите хотя бы один чат");
            return;
        }

        const ids = this.forwardMessages.map((msg) => msg.id);
        const keep = document.getElementById("ma-forward-keep-reply");
        const submit = document.getElementById("ma-forward-submit");
        if (submit) {
            submit.disabled = true;
            submit.textContent = "Пересылка…";
        }

        try {
            const created = await API.forwardMessages(
                ids,
                chatIds,
                Boolean(keep && keep.checked && !keep.disabled)
            );

            const box = this.box();
            for (const msg of created) {
                if (Number(msg.chat_id) !== this.getChatId()) continue;
                if (appendMessage(box, msg, this.messageOptions())) {
                    UI.scrollToBottom(box);
                }
            }

            this.closeForwardDialog();
            this.exitSelection();
            UI.toast(
                created.length === 1
                    ? "Сообщение переслано"
                    : `Переслано сообщений: ${created.length}`
            );
            await this.changed();
        } catch (err) {
            UI.toast(err.message);
            if (submit) {
                submit.disabled = false;
                submit.textContent = "Переслать";
            }
        }
    },

    // ---------- Модальное подтверждение удаления ----------

    ensureDeleteModal() {
        if (document.getElementById("ma-delete-modal")) return;
        const modal = UI.el("div", "ma-modal hidden");
        modal.id = "ma-delete-modal";
        modal.setAttribute("aria-hidden", "true");

        const backdrop = UI.el("div", "ma-modal-backdrop");
        backdrop.addEventListener("click", () => this.closeDeleteModal(false));

        const dialog = UI.el("div", "ma-dialog ma-dialog-small");
        dialog.setAttribute("role", "dialog");
        dialog.setAttribute("aria-modal", "true");
        dialog.setAttribute("aria-labelledby", "ma-delete-title");

        const title = UI.el("h2", "ma-dialog-title", "Удалить сообщение?");
        title.id = "ma-delete-title";
        const text = UI.el("p", "ma-dialog-text");
        text.id = "ma-delete-text";

        const actions = UI.el("div", "ma-dialog-actions");
        const cancel = UI.el("button", "ma-btn ma-btn-ghost", "Отмена");
        cancel.type = "button";
        cancel.addEventListener("click", () => this.closeDeleteModal(false));
        const confirm = UI.el("button", "ma-btn ma-btn-danger", "Удалить");
        confirm.type = "button";
        confirm.addEventListener("click", () => this.closeDeleteModal(true));
        actions.append(cancel, confirm);

        dialog.append(title, text, actions);
        modal.append(backdrop, dialog);
        document.body.appendChild(modal);
    },

    confirmDelete(count) {
        this.ensureDeleteModal();
        const modal = document.getElementById("ma-delete-modal");
        const title = document.getElementById("ma-delete-title");
        const text = document.getElementById("ma-delete-text");
        title.textContent = count === 1
            ? "Удалить сообщение?"
            : `Удалить ${count} сообщений?`;
        text.textContent = this.getChatId() === CONFIG.FAVORITES_CHAT_ID
            ? "Копии исчезнут из «Избранного». В чатах оригиналы останутся."
            : "В чате появится заглушка «Сообщение удалено».";

        modal.classList.remove("hidden");
        modal.setAttribute("aria-hidden", "false");

        return new Promise((resolve) => {
            this.deleteResolve = resolve;
        });
    },

    closeDeleteModal(result) {
        const modal = document.getElementById("ma-delete-modal");
        if (!modal) return;
        modal.classList.add("hidden");
        modal.setAttribute("aria-hidden", "true");
        const resolve = this.deleteResolve;
        this.deleteResolve = null;
        if (resolve) resolve(Boolean(result));
    },

    // ---------- Клавиатура и сброс при смене чата ----------

    bindKeyboard() {
        document.addEventListener("keydown", (event) => {
            if (event.key !== "Escape") return;
            if (this.menu && !this.menu.classList.contains("hidden")) {
                this.closeMenu();
                return;
            }
            if (this.picker && !this.picker.classList.contains("hidden")) {
                this.closeReactionPicker();
                return;
            }
            if (this.deleteResolve) {
                this.closeDeleteModal(false);
                return;
            }
            const forward = document.getElementById("ma-forward-modal");
            if (forward && !forward.classList.contains("hidden")) {
                this.closeForwardDialog();
                return;
            }
            const readers = document.getElementById("ma-readers-modal");
            if (readers && !readers.classList.contains("hidden")) {
                this.closeReadersModal();
                return;
            }
            const reactions = document.getElementById("ma-reactions-modal");
            if (reactions && !reactions.classList.contains("hidden")) {
                this.closeReactionsModal();
                return;
            }
            if (this.edit) {
                this.cancelEdit();
                return;
            }
            if (this.reply) {
                this.clearReply();
                return;
            }
            if (this.selectionMode) this.exitSelection();
        });

        // Клик вне меню закрывает его
        document.addEventListener("pointerdown", (event) => {
            if (this.menu && !this.menu.classList.contains("hidden")) {
                if (!this.menu.contains(event.target)) this.closeMenu();
            }
            if (this.picker && !this.picker.classList.contains("hidden")) {
                if (
                    !this.picker.contains(event.target)
                    && !event.target.closest(".message-react-btn")
                ) {
                    this.closeReactionPicker();
                }
            }
        });
    },

    reset() {
        this.closeMenu();
        this.closeReactionPicker();
        this.closeForwardDialog();
        this.closeReadersModal();
        this.closeReactionsModal();
        this.closeDeleteModal(false);
        this.exitSelection();
        this.reply = null;
        this.edit = null;
        this.hideBannerIfIdle();
    },

    async changed() {
        if (!this.onChanged) return;
        try {
            await this.onChanged();
        } catch (err) {
            // Список чатов обновится при следующем событии
        }
    }
};
