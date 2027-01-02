// ==========================================
// UNIFIED CONVERSATION PANEL CONTROLLER
// Powers ChatGPT-style conversations for Main PDF Chat and YouTube Learning
// using the single /api/conversations backend.
// ==========================================

(function () {
    const GROUP_CONFIG = [
        { key: "today", label: "Today" },
        { key: "yesterday", label: "Yesterday" },
        { key: "previous_7_days", label: "Previous 7 days" },
        { key: "older", label: "Older" },
    ];

    function mountConversationPanel(config) {
        const {
            prefix,
            chatType,
            assistantLabel,
            welcomeTitle,
            welcomeText,
            navButtonId,
            onConversationLoaded,
            getExtraSendPayload,
            onBeforeSendCheck,
        } = config;

        const ui = window.ChatUI;
        const el = (suffix) => document.getElementById(`${prefix}${suffix}`);

        if (!el("Shell")) return null;

        const state = {
            activeId: null,
            activeTitle: "New Chat",
            activeVideoId: null,
            activeVideoTitle: null,
            conversations: [],
            messages: [],
            isSubmitting: false,
            searchQuery: "",
            searchTimer: null,
            loadedOnce: false,
        };

        function setStatus(message, isError = false) {
            const node = el("Status");
            if (!node) return;
            node.textContent = message || "";
            node.classList.toggle("ws-error", Boolean(isError));
        }

        function isMobileView() {
            return window.matchMedia("(max-width: 960px)").matches;
        }

        function openSidebar() {
            const shell = el("Shell");
            if (!shell) return;
            if (isMobileView()) {
                shell.classList.add("mobile-drawer-open");
                el("Backdrop")?.classList.remove("ws-hidden");
            } else {
                shell.classList.remove("sidebar-collapsed");
            }
        }

        function collapseSidebar() {
            const shell = el("Shell");
            if (!shell) return;
            if (isMobileView()) {
                closeMobileDrawer();
            } else {
                shell.classList.add("sidebar-collapsed");
            }
        }

        function closeMobileDrawer() {
            el("Shell")?.classList.remove("mobile-drawer-open");
            el("Backdrop")?.classList.add("ws-hidden");
        }

        function updateHeader() {
            const titleNode = el("ActiveTitle");
            if (titleNode) {
                titleNode.textContent = state.activeTitle || "New Chat";
            }
            const pillNode = el("ContextPill");
            if (pillNode && chatType === "youtube") {
                if (state.activeVideoTitle) {
                    pillNode.textContent = state.activeVideoTitle;
                    pillNode.classList.remove("ws-hidden");
                } else {
                    pillNode.textContent = "No lecture selected";
                    pillNode.classList.remove("ws-hidden");
                }
            }
            const renameBtn = el("RenameBtn");
            if (renameBtn) renameBtn.disabled = !state.activeId;
            const clearBtn = el("ClearBtn");
            if (clearBtn) clearBtn.disabled = !state.activeId;
        }

        async function loadConversations(query = "") {
            const trimmed = (query || "").trim();
            const qs = new URLSearchParams({ chat_type: chatType });
            if (trimmed) qs.set("q", trimmed);

            try {
                const data = await ui.apiRequest(`/api/conversations?${qs.toString()}`, {
                    method: "GET",
                });
                state.conversations = data.conversations || [];
                renderSidebar(data.grouped);
            } catch (error) {
                setStatus(error.message, true);
            }
        }

        function renderSidebar(grouped) {
            const list = el("ConvList");
            if (!list) return;
            list.innerHTML = "";

            if (!state.conversations.length) {
                const empty = document.createElement("p");
                empty.className = "ws-conv-empty";
                empty.textContent = state.searchQuery
                    ? `No chats matching "${state.searchQuery}".`
                    : "No conversations yet. Click + New Chat to start.";
                list.appendChild(empty);
                return;
            }

            const groupsObj = grouped || {
                today: [],
                yesterday: [],
                previous_7_days: [],
                older: state.conversations,
            };

            GROUP_CONFIG.forEach(({ key, label }) => {
                const items = groupsObj[key] || [];
                if (!items.length) return;

                const heading = document.createElement("div");
                heading.className = "ws-conv-group-label";
                heading.textContent = label;
                list.appendChild(heading);

                items.forEach((conv) => {
                    const row = document.createElement("div");
                    row.className = "ws-conv-item";
                    if (conv.id === state.activeId) row.classList.add("active");
                    row.setAttribute("role", "button");
                    row.tabIndex = 0;

                    const title = document.createElement("span");
                    title.className = "ws-conv-item-title";
                    title.textContent = conv.title || "New Chat";
                    title.title = conv.video_title
                        ? `${conv.title} — ${conv.video_title}`
                        : conv.title || "New Chat";

                    const actions = document.createElement("div");
                    actions.className = "ws-conv-item-actions";

                    const renameBtn = document.createElement("button");
                    renameBtn.type = "button";
                    renameBtn.className = "ws-conv-action-btn";
                    renameBtn.title = "Rename conversation";
                    renameBtn.textContent = "✎";
                    renameBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        renameConversation(conv.id, conv.title);
                    });

                    const deleteBtn = document.createElement("button");
                    deleteBtn.type = "button";
                    deleteBtn.className = "ws-conv-action-btn delete";
                    deleteBtn.title = "Delete conversation";
                    deleteBtn.textContent = "✕";
                    deleteBtn.addEventListener("click", (e) => {
                        e.stopPropagation();
                        deleteConversation(conv.id, conv.title);
                    });

                    actions.append(renameBtn, deleteBtn);
                    row.append(title, actions);

                    row.addEventListener("click", () => {
                        openConversation(conv.id);
                        closeMobileDrawer();
                    });
                    row.addEventListener("keydown", (e) => {
                        if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            openConversation(conv.id);
                            closeMobileDrawer();
                        }
                    });
                    list.appendChild(row);
                });
            });
        }

        function renderMessages() {
            const chatBox = el("ChatBox");
            if (!chatBox) return;
            chatBox.innerHTML = "";

            if (!state.messages.length) {
                const welcome = document.createElement("div");
                welcome.className = "ws-welcome";
                const h3 = document.createElement("h3");
                h3.textContent = welcomeTitle;
                const p = document.createElement("p");
                p.textContent = welcomeText;
                welcome.append(h3, p);
                chatBox.appendChild(welcome);
                return;
            }

            let lastAssistantIdx = -1;
            for (let i = state.messages.length - 1; i >= 0; i -= 1) {
                if (state.messages[i].role === "assistant") {
                    lastAssistantIdx = i;
                    break;
                }
            }

            state.messages.forEach((msg, index) => {
                if (msg.role === "user") {
                    const userNode = document.createElement("div");
                    userNode.className = "user-message";
                    userNode.textContent = msg.content || "";
                    chatBox.appendChild(userNode);
                } else {
                    const card = document.createElement("div");
                    card.className = "ai-message";

                    const header = document.createElement("div");
                    header.className = "ws-ai-header";
                    const heading = document.createElement("b");
                    heading.textContent = assistantLabel;
                    header.appendChild(heading);

                    const content = document.createElement("div");
                    content.className = "markdown-content";
                    const rendered = ui.renderSafeMarkdown(msg.content);
                    if (rendered !== null) {
                        content.innerHTML = rendered;
                    } else {
                        content.textContent = msg.content || "";
                    }
                    ui.enhanceCodeBlocks(content);
                    ui.renderMathIfAvailable(content);

                    card.append(header, content);

                    const citations = ui.buildCitationsSection(msg.sources);
                    if (citations) card.appendChild(citations);

                    const actionBar = document.createElement("div");
                    actionBar.className = "ws-ai-actions";

                    const copyBtn = document.createElement("button");
                    copyBtn.type = "button";
                    copyBtn.className = "ws-action-chip";
                    copyBtn.textContent = "Copy answer";
                    copyBtn.addEventListener("click", () =>
                        ui.copyText(msg.content || "", copyBtn, "Copy answer")
                    );
                    actionBar.appendChild(copyBtn);

                    if (index === lastAssistantIdx && state.activeId) {
                        const regenBtn = document.createElement("button");
                        regenBtn.type = "button";
                        regenBtn.className = "ws-action-chip";
                        regenBtn.textContent = "↻ Regenerate";
                        regenBtn.disabled = state.isSubmitting;
                        regenBtn.addEventListener("click", handleRegenerate);
                        actionBar.appendChild(regenBtn);
                    }

                    card.appendChild(actionBar);
                    chatBox.appendChild(card);
                }
            });

            chatBox.scrollTop = chatBox.scrollHeight;
        }

        function appendThinking(text) {
            const chatBox = el("ChatBox");
            if (!chatBox) return null;
            const node = document.createElement("div");
            node.className = "ws-thinking";
            const spinner = document.createElement("span");
            spinner.className = "ws-spinner";
            const label = document.createElement("span");
            label.textContent = text;
            node.append(spinner, label);
            chatBox.appendChild(node);
            chatBox.scrollTop = chatBox.scrollHeight;
            return node;
        }

        function setBusy(busy) {
            state.isSubmitting = busy;
            const sendBtn = el("SendBtn");
            const newBtn = el("NewChatBtn");
            if (sendBtn) {
                sendBtn.disabled = busy;
                sendBtn.textContent = busy ? "..." : "Send";
            }
            if (newBtn) newBtn.disabled = busy;
        }

        async function createNewChat(extra = {}) {
            if (state.isSubmitting) return null;
            setStatus("");

            const payload = { chat_type: chatType, ...extra };
            if (chatType === "youtube" && !payload.video_id && state.activeVideoId) {
                payload.video_id = state.activeVideoId;
                payload.video_title = state.activeVideoTitle;
            }

            try {
                const data = await ui.apiRequest("/api/conversations", {
                    method: "POST",
                    body: JSON.stringify(payload),
                });
                const conv = data.conversation;
                state.activeId = conv.id;
                state.activeTitle = conv.title || "New Chat";
                if (chatType === "youtube") {
                    state.activeVideoId = conv.video_id || state.activeVideoId;
                    state.activeVideoTitle = conv.video_title || state.activeVideoTitle;
                }
                state.messages = [];
                updateHeader();
                renderMessages();
                await loadConversations(state.searchQuery);
                closeMobileDrawer();
                el("Input")?.focus();
                return conv;
            } catch (error) {
                setStatus(error.message, true);
                return null;
            }
        }

        async function openConversation(conversationId) {
            if (!conversationId) return;
            setStatus("");
            try {
                const data = await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(conversationId)}`,
                    { method: "GET" }
                );
                const conv = data.conversation;
                state.activeId = conv.id;
                state.activeTitle = conv.title || "New Chat";
                if (chatType === "youtube") {
                    state.activeVideoId = conv.video_id || null;
                    state.activeVideoTitle = conv.video_title || null;
                }
                state.messages = data.messages || [];
                updateHeader();
                renderMessages();
                if (typeof onConversationLoaded === "function") {
                    onConversationLoaded(conv);
                }
                await loadConversations(state.searchQuery);
            } catch (error) {
                setStatus(error.message, true);
            }
        }

        async function renameConversation(conversationId, currentTitle) {
            const nextTitle = window.prompt(
                "Enter a new conversation title:",
                currentTitle || "New Chat"
            );
            if (nextTitle === null) return;
            const trimmed = nextTitle.trim();
            if (!trimmed) {
                setStatus("Conversation title cannot be empty.", true);
                return;
            }
            try {
                const data = await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(conversationId)}`,
                    {
                        method: "PATCH",
                        body: JSON.stringify({ title: trimmed }),
                    }
                );
                if (conversationId === state.activeId) {
                    state.activeTitle = data.conversation?.title || trimmed;
                    updateHeader();
                }
                await loadConversations(state.searchQuery);
            } catch (error) {
                setStatus(error.message, true);
            }
        }

        async function deleteConversation(conversationId, title) {
            const confirmed = window.confirm(
                `Delete conversation "${title || "New Chat"}"?\n\nYour uploaded PDFs and YouTube transcripts will NOT be deleted.`
            );
            if (!confirmed) return;
            try {
                await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(conversationId)}`,
                    { method: "DELETE" }
                );
                const wasActive = conversationId === state.activeId;
                await loadConversations(state.searchQuery);
                if (wasActive) {
                    if (state.conversations.length > 0) {
                        await openConversation(state.conversations[0].id);
                    } else {
                        state.activeId = null;
                        state.activeTitle = "New Chat";
                        state.messages = [];
                        updateHeader();
                        renderMessages();
                    }
                }
            } catch (error) {
                setStatus(error.message, true);
            }
        }

        async function handleClear() {
            if (!state.activeId || state.isSubmitting) return;
            if (!window.confirm("Clear all messages in this conversation?")) return;
            try {
                await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(state.activeId)}/clear`,
                    { method: "POST" }
                );
                state.messages = [];
                renderMessages();
                setStatus("Conversation cleared.");
                await loadConversations(state.searchQuery);
            } catch (error) {
                setStatus(error.message, true);
            }
        }

        async function handleSend() {
            if (state.isSubmitting) return;
            const input = el("Input");
            const question = (input?.value || "").trim();
            if (!question) {
                setStatus("Please enter a question.", true);
                return;
            }
            if (typeof onBeforeSendCheck === "function") {
                const err = onBeforeSendCheck(state);
                if (err) {
                    setStatus(err, true);
                    return;
                }
            }

            setBusy(true);
            setStatus("");
            const thinking = appendThinking("Searching and generating answer...");

            try {
                const extra = typeof getExtraSendPayload === "function"
                    ? getExtraSendPayload(state)
                    : {};

                if (!state.activeId) {
                    const created = await ui.apiRequest("/api/conversations", {
                        method: "POST",
                        body: JSON.stringify({ chat_type: chatType, ...extra }),
                    });
                    state.activeId = created.conversation.id;
                    state.activeTitle = created.conversation.title || "New Chat";
                }

                const data = await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(state.activeId)}/messages`,
                    {
                        method: "POST",
                        body: JSON.stringify({ question, ...extra }),
                    }
                );

                input.value = "";
                ui.autoResizeTextarea(input);

                state.activeTitle = data.conversation?.title || state.activeTitle;
                if (chatType === "youtube" && data.conversation?.video_id) {
                    state.activeVideoId = data.conversation.video_id;
                    state.activeVideoTitle = data.conversation.video_title;
                }
                state.messages.push(data.user_message, data.assistant_message);
                updateHeader();
                renderMessages();
                await loadConversations(state.searchQuery);
            } catch (error) {
                if (thinking) thinking.remove();
                setStatus(error.message, true);
            } finally {
                setBusy(false);
                el("ChatBox")
                    ?.querySelectorAll(".ws-action-chip")
                    .forEach((btn) => {
                        btn.disabled = false;
                    });
                input?.focus();
            }
        }

        async function handleRegenerate() {
            if (!state.activeId || state.isSubmitting) return;
            setBusy(true);
            setStatus("");
            const thinking = appendThinking("Regenerating answer...");

            try {
                const data = await ui.apiRequest(
                    `/api/conversations/${encodeURIComponent(state.activeId)}/regenerate`,
                    { method: "POST", body: JSON.stringify({}) }
                );
                let replaced = false;
                for (let i = state.messages.length - 1; i >= 0; i -= 1) {
                    if (state.messages[i].role === "assistant") {
                        state.messages[i] = data.assistant_message;
                        replaced = true;
                        break;
                    }
                }
                if (!replaced) state.messages.push(data.assistant_message);
                state.activeTitle = data.conversation?.title || state.activeTitle;
                updateHeader();
                renderMessages();
                await loadConversations(state.searchQuery);
            } catch (error) {
                if (thinking) thinking.remove();
                setStatus(error.message, true);
            } finally {
                setBusy(false);
                el("ChatBox")
                    ?.querySelectorAll(".ws-action-chip")
                    .forEach((btn) => {
                        btn.disabled = false;
                    });
            }
        }

        async function initializeList() {
            await loadConversations(state.searchQuery);
            if (!state.loadedOnce) {
                state.loadedOnce = true;
                if (state.conversations.length > 0 && !state.activeId) {
                    await openConversation(state.conversations[0].id);
                } else {
                    updateHeader();
                    renderMessages();
                }
            }
        }

        async function bindYouTubeVideo(videoId, videoTitle) {
            state.activeVideoId = videoId;
            state.activeVideoTitle = videoTitle || `YouTube Lecture (${videoId})`;
            // Keep instant-learning intuitive: if active thread is empty, attach to it;
            // if active thread already belongs to a different video, open a fresh chat.
            if (state.activeId && state.messages.length === 0) {
                try {
                    await ui.apiRequest(
                        `/api/conversations/${encodeURIComponent(state.activeId)}`,
                        {
                            method: "PATCH",
                            body: JSON.stringify({
                                video_id: state.activeVideoId,
                                video_title: state.activeVideoTitle,
                            }),
                        }
                    );
                    updateHeader();
                    await loadConversations(state.searchQuery);
                    return;
                } catch (_) {
                    // Fall through to create a fresh chat.
                }
            }
            await createNewChat({
                video_id: state.activeVideoId,
                video_title: state.activeVideoTitle,
            });
        }

        // Bind DOM listeners
        el("CollapseBtn")?.addEventListener("click", collapseSidebar);
        el("OpenBtn")?.addEventListener("click", openSidebar);
        el("Backdrop")?.addEventListener("click", closeMobileDrawer);
        el("NewChatBtn")?.addEventListener("click", () => createNewChat());
        el("RenameBtn")?.addEventListener("click", () => {
            if (state.activeId) renameConversation(state.activeId, state.activeTitle);
        });
        el("ClearBtn")?.addEventListener("click", handleClear);
        el("Search")?.addEventListener("input", (e) => {
            state.searchQuery = e.target.value;
            window.clearTimeout(state.searchTimer);
            state.searchTimer = window.setTimeout(
                () => loadConversations(state.searchQuery),
                220
            );
        });

        const input = el("Input");
        el("SendBtn")?.addEventListener("click", handleSend);
        input?.addEventListener("input", () => ui.autoResizeTextarea(input));
        input?.addEventListener("keydown", (e) => {
            if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
            }
        });

        if (navButtonId) {
            document.getElementById(navButtonId)?.addEventListener("click", initializeList);
        }

        return {
            state,
            initializeList,
            bindYouTubeVideo,
            updateHeader,
            setStatus,
        };
    }

    document.addEventListener("DOMContentLoaded", () => {
        // 1. Main AI Study Assistant (PDF & Assignment Chat)
        const pdfPanel = mountConversationPanel({
            prefix: "pdf",
            chatType: "pdf",
            assistantLabel: "AI PDF Tutor",
            welcomeTitle: "Main AI Study Assistant",
            welcomeText:
                "Ask questions across your uploaded PDFs and assignments. Every answer cites exact PDF filenames and page numbers.",
            navButtonId: "assignmentNavButton",
        });

        // 2. YouTube Learning (Instant URL loader + ChatGPT-style history)
        const ytPanel = mountConversationPanel({
            prefix: "yt",
            chatType: "youtube",
            assistantLabel: "AI Lecture Tutor",
            welcomeTitle: "YouTube Learning Assistant",
            welcomeText:
                "Paste a YouTube lecture URL above and click Process Video. Ask questions and get timestamped citations saved permanently in MongoDB.",
            navButtonId: "youtubeNavButton",
            onBeforeSendCheck: (st) =>
                st.activeVideoId
                    ? null
                    : "Please paste and process a YouTube video URL above first.",
            getExtraSendPayload: (st) =>
                st.activeVideoId ? { video_id: st.activeVideoId } : {},
            onConversationLoaded: (conv) => {
                const info = document.getElementById("ytLoadedInfo");
                if (!info) return;
                if (conv.video_id) {
                    info.textContent = `Active lecture: ${conv.video_title || conv.video_id}`;
                    info.classList.remove("ws-hidden");
                } else {
                    info.classList.add("ws-hidden");
                }
            },
        });

        // Hook the YouTube instant-learning URL processor bar.
        const ytForm = document.getElementById("ytUrlLoadForm");
        if (ytForm && ytPanel) {
            ytForm.addEventListener("submit", async (event) => {
                event.preventDefault();
                const urlInput = document.getElementById("ytLoadUrlInput");
                const btn = document.getElementById("ytLoadUrlBtn");
                const status = document.getElementById("ytLoadStatus");
                const info = document.getElementById("ytLoadedInfo");
                const url = (urlInput?.value || "").trim();

                if (!url) {
                    if (status) {
                        status.textContent = "Please enter a YouTube video URL.";
                        status.classList.add("ws-error");
                    }
                    return;
                }

                btn.disabled = true;
                if (status) {
                    status.textContent = "Processing YouTube transcript...";
                    status.classList.remove("ws-error");
                }

                try {
                    const data = await window.ChatUI.apiRequest("/youtube/load", {
                        method: "POST",
                        body: JSON.stringify({ url }),
                    });
                    const title = data.title || `YouTube Lecture (${data.video_id})`;
                    if (status) {
                        status.textContent = `✅ Ready! ${data.chunks} sections indexed (${data.language || "Unknown"}).`;
                    }
                    if (info) {
                        info.textContent = `Active lecture: ${title}`;
                        info.classList.remove("ws-hidden");
                    }
                    if (urlInput) urlInput.value = "";
                    await ytPanel.bindYouTubeVideo(data.video_id, title);
                } catch (error) {
                    if (status) {
                        status.textContent = error.message;
                        status.classList.add("ws-error");
                    }
                } finally {
                    btn.disabled = false;
                }
            });
        }

        // Preload both panels cleanly so switching tabs feels instant.
        pdfPanel?.initializeList();
        ytPanel?.initializeList();
    });
})();
