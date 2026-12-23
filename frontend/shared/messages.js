// Общий рендер сообщений и загрузка истории для десктопной и мобильной версий.

import { API } from "./api.js";
import { CONFIG } from "./config.js";
import { openImageLightbox } from "./lightbox.js";
import { Session } from "./session.js";
import { UI } from "./ui.js";
import { createVoicePlayer, stopAllVoicePlayback, stopVoiceIn } from "./voice-player.js";
import {
    createVideoNotePlayer,
    stopAllVideoPlayback,
    stopVideoIn
} from "./video-note-player.js";

// Классы отличаются только оформлением, структура DOM у обеих версий одинаковая.
export const MESSAGE_CLASSES = {
    desktop: {
        row: "message",
        bubble: "message-bubble",
        sender: "message-sender",
        text: "message-text",
        image: "message-image",
        media: "message-media-grid",
        mediaItem: "message-media-item",
        time: "message-time",
        select: "message-select",
        views: "message-views"
    },
    mobile: {
        row: "m-message",
        bubble: "m-bubble",
        sender: "m-message-sender",
        text: "m-message-text",
        image: "m-message-image",
        media: "m-message-media-grid",
        mediaItem: "m-message-media-item",
        time: "m-message-time",
        select: "message-select",
        views: "message-views"
    }
};

const STATUS_LABELS = {
    pending: "Отправляется",
    sent: "Отправлено",
    delivered: "Доставлено",
    read: "Прочитано"
};

function normalizeStatus(status) {
    return STATUS_LABELS[status] ? status : "sent";
}

// Одна галочка — отправлено, две — доставлено, две синие — прочитано.
function createStatusIcon(status) {
    const normalized = normalizeStatus(status);
    const icon = UI.el("span", "message-status " + normalized);
    icon.dataset.status = normalized;
    icon.title = STATUS_LABELS[normalized];
    icon.setAttribute("aria-label", STATUS_LABELS[normalized]);

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 16 12");
    svg.setAttribute("aria-hidden", "true");

    // Ещё не подтверждено сервером — часики вместо галочки
    if (normalized === "pending") {
        const clock = document.createElementNS("http://www.w3.org/2000/svg", "path");
        clock.setAttribute("d", "M8,1.5 A4.5,4.5 0 1,0 8,10.5 A4.5,4.5 0 1,0 8,1.5 M8,3.5 L8,6 L9.8,7.2");
        svg.appendChild(clock);
        icon.appendChild(svg);
        return icon;
    }

    const addCheck = (pathData) => {
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", pathData);
        svg.appendChild(path);
    };
    addCheck("M1,6.5 L4.5,10 L10.5,2");
    if (normalized !== "sent") {
        addCheck("M6,6.5 L9.5,10 L15.5,2");
    }

    icon.appendChild(svg);
    return icon;
}

function createReactIcon() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.9");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");

    const face = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    face.setAttribute("cx", "12");
    face.setAttribute("cy", "12");
    face.setAttribute("r", "9");

    const smile = document.createElementNS("http://www.w3.org/2000/svg", "path");
    smile.setAttribute("d", "M8.5 14.5c1 1.4 2.2 2 3.5 2s2.5-.6 3.5-2");

    const leftEye = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    leftEye.setAttribute("cx", "9");
    leftEye.setAttribute("cy", "10");
    leftEye.setAttribute("r", "0.9");
    leftEye.setAttribute("fill", "currentColor");

    const rightEye = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    rightEye.setAttribute("cx", "15");
    rightEye.setAttribute("cy", "10");
    rightEye.setAttribute("r", "0.9");
    rightEye.setAttribute("fill", "currentColor");

    svg.append(face, smile, leftEye, rightEye);
    return svg;
}

function normalizeIncomingReactions(incoming, previous = []) {
    const prevReacted = new Map(
        (previous || []).map((item) => [item.emoji, Boolean(item.reacted)])
    );
    return (incoming || [])
        .filter((item) => item && Number(item.count) > 0)
        .map((item) => ({
            emoji: item.emoji,
            count: Number(item.count),
            reacted: typeof item.reacted === "boolean"
                ? item.reacted
                : Boolean(prevReacted.get(item.emoji))
        }));
}

function createReactionsBar(msg, options = {}) {
    if (!msg || msg.is_deleted) return null;
    const items = Array.isArray(msg.reactions)
        ? msg.reactions.filter((item) => item && Number(item.count) > 0)
        : [];
    if (!items.length) return null;

    const wrap = UI.el("div", "message-reactions");
    for (const item of items) {
        const pill = UI.el(
            "button",
            "message-reaction-pill" + (item.reacted ? " reacted" : "")
        );
        pill.type = "button";
        pill.dataset.emoji = item.emoji;
        pill.setAttribute("aria-pressed", item.reacted ? "true" : "false");
        if (options.canReact) {
            pill.title = options.canInspectReactions
                ? `${item.emoji} · клик — реакция, ПКМ — кто поставил`
                : `${item.emoji} · нажать для реакции`;
            pill.addEventListener("click", (event) => {
                event.stopPropagation();
                options.onReactionClick?.(msg, item.emoji);
            });
        } else {
            pill.disabled = true;
            pill.title = "Подпишитесь на канал, чтобы ставить реакции";
        }
        if (options.canInspectReactions && options.onReactionDetails) {
            pill.addEventListener("contextmenu", (event) => {
                event.preventDefault();
                event.stopPropagation();
                options.onReactionDetails(msg, item.emoji);
            });
        }
        pill.append(
            UI.el("span", "message-reaction-emoji", item.emoji),
            UI.el("span", "message-reaction-count", String(item.count))
        );
        wrap.appendChild(pill);
    }
    return wrap;
}

const STATUS_RANK = { pending: -1, sent: 0, delivered: 1, read: 2 };

function computeRowReceipt(msgId, senderId, receipts) {
    let deliveredCount = 0;
    let readCount = 0;
    for (const member of receipts) {
        if (Number(member.user_id) === senderId) continue;
        if (msgId <= (Number(member.last_read_message_id) || 0)) {
            readCount += 1;
            deliveredCount += 1;
        } else if (msgId <= (Number(member.last_delivered_message_id) || 0)) {
            deliveredCount += 1;
        }
    }
    const status = readCount > 0
        ? "read"
        : deliveredCount > 0
            ? "delivered"
            : "sent";
    return { status, readByCount: readCount };
}

function applyStatusToRow(row, lastDeliveredId, lastReadId, receipts = null) {
    if (!row.classList.contains("mine") || row.dataset.deleted === "true") return;

    const id = Number(row.dataset.msgId) || 0;
    const msg = row.__message;
    const icon = row.querySelector(".message-status");

    if (Array.isArray(receipts)) {
        const senderId = msg ? Number(msg.sender_id) : Session.userId();
        const { status, readByCount } = computeRowReceipt(id, senderId, receipts);
        if (msg) {
            msg.status = status;
            msg.read_by_count = readByCount;
        }
        if (icon && icon.dataset.status !== status) {
            icon.replaceWith(createStatusIcon(status));
        }
        return;
    }

    const status = id <= lastReadId
        ? "read"
        : id <= lastDeliveredId
            ? "delivered"
            : "sent";

    if (!icon) return;
    // Статус только растёт. Это защищает от запоздавшего события или кэша,
    // пришедшего раньше, чем более свежая история из API.
    if (STATUS_RANK[status] <= STATUS_RANK[icon.dataset.status || "sent"]) return;
    if (msg) msg.status = status;
    icon.replaceWith(createStatusIcon(status));
}

// Обновляет галочки и счётчики прочтения своих сообщений по событию от участников.
export function updateMessageStatuses(box, lastDeliveredId, lastReadId, receipts = null) {
    const delivered = lastDeliveredId || 0;
    const read = lastReadId || 0;
    for (const row of box.querySelectorAll("[data-msg-id]")) {
        applyStatusToRow(row, delivered, read, receipts);
    }
}

// Отметки о доставке/прочтении не критичны для работы чата: если запрос не
// прошёл из-за сети, сообщение просто останется с прежней галочкой.
export const Receipts = {
    async markDelivered(chatId, messageId) {
        if (!chatId || chatId === CONFIG.FAVORITES_CHAT_ID || !messageId) return;
        try {
            await API.markDelivered(chatId, messageId);
        } catch (err) {
            // повторится при следующем открытии чата или новом сообщении
        }
    },

    async markRead(chatId, messageId) {
        if (!chatId || chatId === CONFIG.FAVORITES_CHAT_ID || !messageId) return;
        try {
            await API.markRead(chatId, messageId);
        } catch (err) {
            // см. markDelivered
        }
    },

    // Новое сообщение пришло по сокету. Если чат открыт и вкладка видима —
    // сразу прочитано, иначе достаточно доставки.
    async acknowledgeMessage(chatId, messageId, isOpen) {
        if (isOpen && document.visibilityState === "visible") {
            return this.markRead(chatId, messageId);
        }
        return this.markDelivered(chatId, messageId);
    },

    // После загрузки истории отмечаем последнее входящее сообщение: всё,
    // что ниже него, пользователь уже получил, а в видимой вкладке — прочитал.
    async acknowledgeHistory(box, chatId) {
        if (!chatId || chatId === CONFIG.FAVORITES_CHAT_ID) return;

        let latest = 0;
        for (const row of box.querySelectorAll("[data-msg-id]")) {
            if (row.classList.contains("mine")) continue;
            // Заглушка удалённого сообщения не требует отметки о прочтении
            if (row.dataset.deleted === "true") continue;
            const id = Number(row.dataset.msgId) || 0;
            if (id > latest) latest = id;
        }
        if (!latest) return;

        if (document.visibilityState === "visible") {
            return this.markRead(chatId, latest);
        }
        return this.markDelivered(chatId, latest);
    }
};

// Все картинки сообщения: новый сервер присылает media_urls, старый — только
// media_url. Пустой media_urls у старых записей не должен скрывать картинку.
export function messageMediaUrls(msg) {
    if (!msg || msg.is_deleted) return [];
    const list = Array.isArray(msg.media_urls)
        ? msg.media_urls.filter((url) => typeof url === "string" && url)
        : [];
    if (list.length) return list;
    return msg.media_url ? [msg.media_url] : [];
}

export function messageMediaItems(msg) {
    if (!msg || msg.is_deleted || !Array.isArray(msg.media_items)) return [];
    return msg.media_items.filter((item) =>
        item && (item.type === "image" || item.type === "video")
        && typeof item.url === "string" && item.url
    );
}

function createMixedMediaView(items, options) {
    const grid = UI.el("div", options.classes.media);
    grid.dataset.count = String(items.length);
    items.forEach((item, index) => {
        const cell = UI.el("div", options.classes.mediaItem);
        if (item.type === "video") {
            const video = UI.el("video", "message-video");
            video.controls = true;
            video.playsInline = true;
            video.preload = "metadata";
            video.src = CONFIG.API_BASE + item.url;
            if (item.thumbnail_url) video.poster = CONFIG.API_BASE + item.thumbnail_url;
            video.setAttribute("aria-label", item.name || "Видео");
            video.addEventListener("click", (event) => event.stopPropagation());
            cell.appendChild(video);
        } else {
            cell.appendChild(createImageView(
                item.url, "", `Изображение ${index + 1} из ${items.length}`
            ));
        }
        grid.appendChild(cell);
    });
    return grid;
}

function quotePreview(msg, options) {
    // У пересланной копии может не быть reply_to_id, но снимок цитаты есть.
    if (
        msg.reply_to_id == null
        && !msg.reply_to_nickname
        && !msg.reply_to_text
    ) {
        return null;
    }

    const target = options.findMessage ? options.findMessage(msg.reply_to_id) : null;
    let text = msg.reply_to_text || "";
    if (target && target.is_deleted) {
        text = "Сообщение удалено";
    } else if (!text && target) {
        text = target.text
            || (target.video_note_url
                ? "📹 Видеосообщение"
                : target.audio_url
                ? "🎤 Голосовое сообщение"
                : target.music_url
                ? `🎵 ${target.music_name || "Музыка"}`
                : target.video_url
                ? `📹 ${target.video_name || "Видео"}`
                : messageMediaUrls(target).length
                ? "📷 Изображение"
                : "Сообщение");
    } else if (!text) {
        text = "Сообщение";
    }

    const nickname = msg.reply_to_nickname
        || (target && target.sender_nickname)
        || "Сообщение";
    return {
        id: msg.reply_to_id,
        nickname,
        text,
        clickable: Boolean(target && msg.reply_to_id)
    };
}

function createImageView(url, className, alt = "Изображение") {
    const image = UI.el("img", className);
    image.src = CONFIG.API_BASE + url;
    image.alt = alt;
    image.loading = "lazy";
    image.draggable = false;
    image.tabIndex = 0;
    image.title = "Открыть изображение";
    image.setAttribute("role", "button");
    image.setAttribute("aria-label", "Открыть изображение");
    image.addEventListener("click", (event) => {
        event.stopPropagation();
        openImageLightbox(image.currentSrc || image.src, image.alt);
    });
    image.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        openImageLightbox(image.currentSrc || image.src, image.alt);
    });
    return image;
}

// Ник автора в группе: кнопка открывает профиль, обычный div — в остальных
// случаях. Клик не должен всплывать до пузыря и открывать меню сообщения.
function createSenderLabel(msg, options) {
    const nickname = msg.sender_nickname || "Пользователь";
    let label;
    if (!options.senderClickable) {
        label = UI.el("div", options.classes.sender, nickname);
    } else {
        const button = UI.el("button", options.classes.sender + " message-sender-link", nickname);
        button.type = "button";
        button.title = "Открыть профиль";
        button.setAttribute("aria-label", `Открыть профиль ${nickname}`);
        button.addEventListener("click", (event) => {
            event.stopPropagation();
            document.dispatchEvent(new CustomEvent("messenger:open-sender", {
                detail: {
                    user_id: msg.sender_id,
                    nickname
                }
            }));
        });
        label = button;
    }
    label.dataset.senderLabel = "1";
    if (options.groupSenderLabels) label.dataset.senderGroup = "1";
    return label;
}

export function renderMessage(msg, options) {
    const mine = msg.sender_id === Session.userId();
    const row = UI.el("div", options.classes.row + (mine ? " mine" : ""));
    row.dataset.msgId = msg.id;
    row.dataset.senderId = msg.sender_id;
    row.dataset.deleted = msg.is_deleted ? "true" : "false";
    // Контекстное меню и выбор работают по исходным данным строки
    row.__message = msg;
    row.__messageOptions = options;
    if (msg.is_deleted) row.classList.add("deleted");

    const mediaItems = messageMediaItems(msg);
    const mediaUrls = messageMediaUrls(msg);
    const bubble = UI.el(
        "div",
        options.classes.bubble
            + (mediaItems.length || mediaUrls.length ? " has-image" : "")
            + (msg.audio_url ? " has-audio" : "")
            + (msg.video_note_url ? " has-video-note" : "")
            + (msg.music_url ? " has-music" : "")
            + (msg.video_url ? " has-video" : "")
            + (msg.is_deleted ? " is-deleted" : "")
    );

    if (msg.is_deleted) {
        // Заглушка: автор и время остаются, содержимое недоступно
        const author = UI.el(
            "div",
            "message-author",
            msg.sender_nickname || "Пользователь"
        );
        author.dataset.senderLabel = "1";
        if (options.groupSenderLabels) author.dataset.senderGroup = "1";
        bubble.appendChild(author);
        bubble.appendChild(
            UI.el("div", "message-deleted-text", "Сообщение удалено")
        );
    } else {
        // В группе по нику видно, кто написал. Свои сообщения не подписываем:
        // их и так выделяет сторона и цвет пузыря. В канале подпись — это
        // название канала, и она нужна даже под постами владельца.
        if (
            options.showSender
            && msg.sender_nickname
            && (!mine || options.showSenderForMine)
        ) {
            bubble.appendChild(createSenderLabel(msg, options));
        }

        if (msg.forwarded_from_nickname) {
            bubble.appendChild(
                UI.el(
                    "div",
                    "message-forwarded",
                    `Переслано от ${msg.forwarded_from_nickname}`
                )
            );
        }

        const quote = quotePreview(msg, options);
        if (quote) {
            const quoteNode = UI.el(
                "div",
                "message-quote" + (quote.clickable ? " clickable" : "")
            );
            if (quote.id !== null && quote.id !== undefined) {
                quoteNode.dataset.replyId = quote.id;
            }
            quoteNode.appendChild(
                UI.el("div", "message-quote-name", quote.nickname)
            );
            quoteNode.appendChild(
                UI.el("div", "message-quote-text", quote.text)
            );
            if (quote.clickable) {
                quoteNode.title = "Перейти к сообщению";
                quoteNode.addEventListener("click", (event) => {
                    event.stopPropagation();
                    options.onQuoteClick?.(quote.id);
                });
            }
            bubble.appendChild(quoteNode);
        }

        // Смешанный альбом сохраняет порядок изображений и видео.
        if (mediaItems.length) {
            bubble.appendChild(createMixedMediaView(mediaItems, options));
        // Старые фотоальбомы продолжают отображаться прежним способом.
        } else if (mediaUrls.length === 1) {
            bubble.appendChild(
                createImageView(mediaUrls[0], options.classes.image)
            );
        } else if (mediaUrls.length > 1) {
            const grid = UI.el("div", options.classes.media);
            grid.dataset.count = String(mediaUrls.length);
            mediaUrls.forEach((url, index) => {
                const cell = UI.el("div", options.classes.mediaItem);
                cell.appendChild(
                    createImageView(
                        url,
                        "",
                        `Изображение ${index + 1} из ${mediaUrls.length}`
                    )
                );
                grid.appendChild(cell);
            });
            bubble.appendChild(grid);
        }

        // Видеосообщение-кружок: круглый плеер, звук включается по клику
        if (msg.video_note_url) {
            bubble.appendChild(createVideoNotePlayer(msg));
        }

        // Голосовое сообщение: собственный плеер с прогрессом и длительностью
        if (msg.audio_url) {
            bubble.appendChild(createVoicePlayer(msg));
        }

        // Обычное видео: кадр-превью остаётся виден до запуска воспроизведения.
        if (msg.video_url) {
            const video = UI.el("video", "message-video");
            video.controls = true;
            video.playsInline = true;
            video.preload = "metadata";
            video.src = CONFIG.API_BASE + msg.video_url;
            if (msg.video_thumbnail_url) {
                video.poster = CONFIG.API_BASE + msg.video_thumbnail_url;
            }
            video.setAttribute("aria-label", msg.video_name || "Видео");
            video.addEventListener("click", (event) => event.stopPropagation());
            bubble.appendChild(video);
        }

        // Музыкальный файл: стандартный компактный аудиоплеер браузера.
        if (msg.music_url) {
            const audioWrap = UI.el("div", "message-music");
            audioWrap.appendChild(UI.el("div", "message-music-name", msg.music_name || "Аудиофайл"));
            const audio = UI.el("audio", "message-music-player");
            audio.controls = true;
            audio.preload = "none";
            audio.src = CONFIG.API_BASE + msg.music_url;
            audio.addEventListener("click", (event) => event.stopPropagation());
            audioWrap.appendChild(audio);
            bubble.appendChild(audioWrap);
        }

        // Имя файла уже показано в карточке плеера — не дублируем его под ним.
        const hasDedicatedMediaName =
            (msg.music_url && msg.text === msg.music_name)
            || (msg.video_url && msg.text === msg.video_name);
        if (msg.text && !hasDedicatedMediaName) {
            bubble.appendChild(UI.el("div", options.classes.text, msg.text));
        }
    }

    const reactionsBar = createReactionsBar(msg, options);
    if (reactionsBar) {
        bubble.appendChild(reactionsBar);
    }

    const meta = UI.el("div", options.classes.time);
    meta.appendChild(UI.el("span", "message-time-text", UI.formatClock(msg.created_at)));
    if (mine && options.showStatus && !msg.is_deleted) {
        meta.appendChild(createStatusIcon(msg.status));
    }
    if (msg.edited_at && !msg.is_deleted) {
        meta.appendChild(UI.el("span", "message-edited", "изменено"));
    }
    // Закрепление видно и в ленте: маленький значок рядом со временем.
    if (msg.is_pinned && !msg.is_deleted) {
        const pin = UI.el("span", "message-pinned-mark", "📌");
        pin.title = "Закреплённое сообщение";
        meta.appendChild(pin);
    }
    // У поста канала под временем показываем уникальные просмотры.
    // У ещё не подтверждённого черновика счётчика нет.
    if (options.showViews && !msg.is_deleted && msg.status !== "pending") {
        const views = UI.el(
            "span",
            options.classes.views,
            UI.viewsLabel(msg.views_count)
        );
        views.dataset.views = String(Number(msg.views_count) || 0);
        views.title = "Уникальные просмотры";
        meta.appendChild(views);
    }
    bubble.appendChild(meta);

    if (options.showComments && !msg.is_deleted && msg.status !== "pending") {
        const comments = UI.el(
            "button",
            "message-comments-button",
            msg.comments_count > 0
                ? `Комментарии · ${msg.comments_count}`
                : "Комментарии"
        );
        comments.type = "button";
        comments.title = "Открыть комментарии к публикации";
        comments.setAttribute("aria-label", comments.textContent);
        comments.addEventListener("click", (event) => {
            event.stopPropagation();
            options.onOpenComments?.(msg, comments);
        });
        bubble.appendChild(comments);
    }

    row.appendChild(bubble);

    if (options.onReactionPicker && options.canReact && !msg.is_deleted && msg.status !== "pending") {
        const reactBtn = UI.el("button", "message-react-btn");
        reactBtn.type = "button";
        reactBtn.setAttribute("aria-label", "Добавить реакцию");
        reactBtn.title = "Добавить реакцию";
        reactBtn.appendChild(createReactIcon());
        reactBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            options.onReactionPicker(msg, reactBtn);
        });
        row.appendChild(reactBtn);
    }

    // Чекбокс всегда в DOM: на десктопе появляется при наведении, на телефоне
    // и в режиме выбора — постоянно.
    if (options.onToggleSelect) {
        const selected = options.isSelected ? options.isSelected(msg.id) : false;
        const check = UI.el("button", options.classes.select + (selected ? " checked" : ""));
        check.type = "button";
        check.setAttribute("role", "checkbox");
        check.setAttribute("aria-checked", selected ? "true" : "false");
        check.setAttribute("aria-label", "Выбрать сообщение");
        check.title = "Выбрать";
        check.addEventListener("click", (event) => {
            event.stopPropagation();
            options.onToggleSelect(msg);
        });
        row.classList.toggle("selected", selected);
        row.appendChild(check);
    }

    return row;
}

// В групповом чате ник показывается только над первым сообщением в серии
// подряд идущих сообщений одного отправителя. Пометка data-sender-group есть
// только у подписей группы: в канале название повторяется у каждого поста,
// а в личном чате и «Избранном» подписи не сворачиваются.
export function refreshSenderLabels(box) {
    if (!box) return;
    let prevSenderId = null;
    for (const row of box.querySelectorAll("[data-msg-id], [data-pending-id]")) {
        const rawSenderId = row.dataset.senderId;
        // Без надёжного id не скрываем ник: иначе сообщения разных людей
        // с пустым или нулевым sender_id выглядели бы серией одного автора.
        const senderId = rawSenderId
            && rawSenderId !== "0"
            && rawSenderId !== "undefined"
            && rawSenderId !== "null"
            ? rawSenderId
            : null;
        const label = row.querySelector("[data-sender-label]");
        if (label) {
            const sameSender = Boolean(senderId) && senderId === prevSenderId;
            const collapsed = label.dataset.senderGroup === "1" && sameSender;
            label.classList.toggle("hidden", collapsed);
        }
        prevSenderId = senderId;
    }
}

// Единственное место, где сообщение попадает в ленту. Ответ на отправку и
// событие из сокета несут одно и то же сообщение, и какой из них придёт
// первым — неизвестно, поэтому сверяемся по id и второй раз не добавляем.
export function appendMessage(box, msg, options) {
    if (box.querySelector(`[data-msg-id="${msg.id}"]`)) return false;
    // Своё сообщение могло прийти по сокету раньше ответа на отправку:
    // тогда занимаем место его черновика, а не добавляем второй пузырь.
    const pending = findPendingRow(box, msg);
    if (pending) {
        pending.replaceWith(renderMessage(msg, options));
    } else {
        box.appendChild(renderMessage(msg, options));
    }
    refreshSenderLabels(box);
    return true;
}

// ==========================================
// Мгновенная отправка
// ==========================================
// Сообщение появляется в ленте сразу после Enter, с часиками вместо галочки,
// и не ждёт ответа сервера. У черновика нет настоящего id, поэтому вместо
// data-msg-id у него data-pending-id: меню, выбор, галочки и подгрузка истории
// работают только с подтверждёнными сообщениями и черновик не трогают.

let pendingSeq = 0;

function findPendingRow(box, msg) {
    if (msg.sender_id !== Session.userId() || messageMediaUrls(msg).length) return null;
    for (const row of box.querySelectorAll("[data-pending-id]")) {
        if (row.dataset.pendingText === msg.text) return row;
    }
    return null;
}

function replySnapshotText(reply) {
    if (!reply) return null;
    if (reply.is_deleted) return "Сообщение удалено";
    return reply.text
        || (reply.video_note_url
            ? "📹 Видеосообщение"
            : reply.audio_url
            ? "🎤 Голосовое сообщение"
            : messageMediaUrls(reply).length
            ? "📷 Изображение"
            : "Сообщение");
}

// draft: { chatId, text, replyTo } — replyTo это сообщение, на которое отвечаем.
// send() отправляет на сервер и возвращает сохранённое сообщение.
export async function sendWithPreview(box, draft, options, send) {
    const reply = draft.replyTo || null;
    const preview = {
        id: `pending-${++pendingSeq}`,
        chat_id: draft.chatId,
        sender_id: Session.userId(),
        // В канале подпись поста — название канала, а не ник владельца
        sender_nickname: draft.senderNickname || Session.nickname(),
        text: draft.text,
        media_url: null,
        media_urls: [],
        created_at: new Date().toISOString(),
        reply_to_id: reply ? reply.id : null,
        reply_to_nickname: reply ? reply.sender_nickname || null : null,
        reply_to_text: replySnapshotText(reply),
        edited_at: null,
        forwarded_from_nickname: null,
        is_deleted: false,
        status: "pending",
        read_by_count: 0
    };

    const hint = box.querySelector(".empty-hint");
    if (hint) hint.remove();
    const row = renderMessage(preview, { ...options, onToggleSelect: null });
    delete row.dataset.msgId;
    row.dataset.pendingId = preview.id;
    row.dataset.pendingText = draft.text;
    row.classList.add("pending");
    box.appendChild(row);
    refreshSenderLabels(box);
    UI.scrollToBottom(box);

    try {
        const msg = await send();
        // Черновик мог уже замениться событием из сокета, а пользователь —
        // уйти в другой чат. Тогда в ленте ничего делать не нужно.
        if (row.isConnected) {
            if (box.querySelector(`[data-msg-id="${msg.id}"]`)) {
                row.remove();
            } else {
                row.replaceWith(renderMessage(msg, options));
            }
            refreshSenderLabels(box);
        }
        return msg;
    } catch (err) {
        row.remove();
        refreshSenderLabels(box);
        throw err;
    }
}

// Убирает заглушку, добавляет сообщение и держит ленту внизу, если пользователь
// уже был внизу. Если он читает выше, прокрутку не трогаем.
export function appendIncoming(box, msg, options) {
    const hint = box.querySelector(".empty-hint");
    if (hint) hint.remove();
    appendMessage(box, msg, options);
    const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
    if (nearBottom) UI.scrollToBottom(box);
}

// Заменяет строку после правки или удаления. Сообщение может быть не в текущей
// ленте (например, правка пришла из другой вкладки) — тогда ничего не делаем.
export function updateMessageRow(box, msg, options) {
    const row = box.querySelector(`[data-msg-id="${msg.id}"]`);
    if (!row) return false;
    let nextMsg = msg;
    if (row.__message && Array.isArray(msg.reactions) && !msg.is_deleted) {
        nextMsg = {
            ...msg,
            reactions: normalizeIncomingReactions(msg.reactions, row.__message.reactions)
        };
    }
    stopVoiceIn(row);
    stopVideoIn(row);
    row.replaceWith(renderMessage(nextMsg, options));
    refreshSenderLabels(box);
    return true;
}

export function updateMessageReactions(box, detail, options = null) {
    if (!box || !detail) return false;
    const msgId = detail.message_id ?? detail.id;
    const row = box.querySelector(`[data-msg-id="${msgId}"]`);
    if (!row || !row.__message) return false;

    const msg = row.__message;
    msg.reactions = msg.is_deleted
        ? []
        : normalizeIncomingReactions(detail.reactions, msg.reactions);

    const bubble = row.querySelector(".message-bubble, .m-bubble");
    if (!bubble) return false;
    const oldBar = bubble.querySelector(".message-reactions");
    if (oldBar) oldBar.remove();

    const resolvedOptions = options || row.__messageOptions || {};
    const nextBar = createReactionsBar(msg, resolvedOptions);
    if (nextBar) {
        const meta = bubble.querySelector(".message-time, .m-message-time");
        if (meta) bubble.insertBefore(nextBar, meta);
        else bubble.appendChild(nextBar);
    }
    return true;
}

export function removeMessageRow(box, messageId) {
    const row = box.querySelector(`[data-msg-id="${messageId}"]`);
    if (!row) return false;
    stopVoiceIn(row);
    row.remove();
    refreshSenderLabels(box);
    return true;
}

// Счётчик просмотров поста канала обновился после отметки просмотра.
export function updateMessageViews(box, messageId, count) {
    const row = box.querySelector(`[data-msg-id="${messageId}"]`);
    if (!row) return false;
    const node = row.querySelector(".message-views");
    if (!node) return false;
    const value = Number(count) || 0;
    node.textContent = UI.viewsLabel(value);
    node.dataset.views = String(value);
    return true;
}

const HISTORY_PAGE_SIZE = 50;
// За сколько пикселей до верха ленты начинать подгружать старые сообщения.
const HISTORY_PRELOAD_PX = 200;

// Состояние подгрузки для каждой ленты. Лента одна на страницу, но чат в ней
// меняется, поэтому состояние пересоздаётся при каждом открытии чата.
const historyState = new WeakMap();

function oldestMessageId(box) {
    for (const row of box.querySelectorAll("[data-msg-id]")) {
        const id = Number(row.dataset.msgId);
        if (Number.isFinite(id)) return id;
    }
    return null;
}

// Подгружает страницу сообщений старше самого верхнего в ленте и вставляет их
// сверху, не сдвигая то, что пользователь сейчас видит.
async function loadOlderMessages(box) {
    const state = historyState.get(box);
    if (!state || state.loading || !state.hasMore) return;

    const beforeId = oldestMessageId(box);
    if (beforeId === null) return;

    state.loading = true;
    const chatId = state.chatId;
    try {
        const items = await API.getMessages(chatId, {
            limit: HISTORY_PAGE_SIZE,
            beforeId
        });
        // Пока ждали ответ, пользователь мог открыть другой чат.
        if (historyState.get(box) !== state) return;

        state.hasMore = items.length === HISTORY_PAGE_SIZE;
        if (!items.length) return;

        const fragment = document.createDocumentFragment();
        for (const msg of items) {
            if (box.querySelector(`[data-msg-id="${msg.id}"]`)) continue;
            fragment.appendChild(renderMessage(msg, state.options));
        }
        const previousHeight = box.scrollHeight;
        box.insertBefore(fragment, box.firstChild);
        refreshSenderLabels(box);
        // Компенсируем выросшую высоту: видимая часть ленты остаётся на месте.
        box.scrollTop += box.scrollHeight - previousHeight;
    } catch (err) {
        // Не получилось — попробуем снова при следующей прокрутке.
        console.warn("Не удалось загрузить старые сообщения", err);
    } finally {
        state.loading = false;
    }
}

function watchHistoryScroll(box) {
    if (box.dataset.historyScroll) return;
    box.dataset.historyScroll = "1";
    box.addEventListener("scroll", () => {
        if (box.scrollTop < HISTORY_PRELOAD_PX) loadOlderMessages(box);
    }, { passive: true });
}

export async function loadMessageHistory(box, chatId, options) {
    const state = { chatId, options, hasMore: false, loading: false };
    historyState.set(box, state);
    watchHistoryScroll(box);

    stopAllVoicePlayback();
    stopAllVideoPlayback();
    box.innerHTML = "";
    box.appendChild(UI.el("div", "loading", "Загрузка…"));

    try {
        const items = await API.getMessages(chatId, { limit: HISTORY_PAGE_SIZE });
        if (historyState.get(box) !== state) return items;
        stopAllVoicePlayback();
        stopAllVideoPlayback();
        box.innerHTML = "";
        if (!items.length) {
            box.appendChild(UI.el("div", "empty-hint", "Сообщений пока нет"));
        }
        for (const msg of items) {
            box.appendChild(renderMessage(msg, options));
        }
        refreshSenderLabels(box);
        // Полная страница — значит, выше могут быть ещё сообщения.
        state.hasMore = items.length === HISTORY_PAGE_SIZE;
        UI.scrollToBottom(box);
        return items;
    } catch (err) {
        if (historyState.get(box) !== state) return [];
        box.innerHTML = "";
        box.appendChild(UI.el("div", "empty-hint", err.message));
        return [];
    }
}
