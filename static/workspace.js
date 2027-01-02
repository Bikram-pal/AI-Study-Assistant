// ==========================================
// STUDY WORKSPACE — CHATGPT-STYLE FRONTEND
// Separate from script.js so existing flows remain untouched.
// ==========================================

(function () {
    const MODE_HINTS = {
        assignment: "Answering using ONLY PDFs and assignments inside this folder.",
        youtube: "Answering using ONLY YouTube transcripts inside this folder.",
        both: "Answering from both PDFs and YouTube transcripts inside this folder.",
    };

    const MODE_LABELS = {
        assignment: "Assignment only",
        youtube: "YouTube only",
        both: "Both",
    };

    const GROUP_CONFIG = [
        { key: "today", label: "Today" },
        { key: "yesterday", label: "Yesterday" },
        { key: "previous_7_days", label: "Previous 7 days" },
        { key: "older", label: "Older" },
    ];

    const state = {
        activeFolderId: null,
        activeFolderName: "",
        activeConversationId: null,
        activeConversationTitle: "New Chat",
        activeMode: "both",
        conversations: [],
        messages: [],
        folderPdfs: [],
        folderVideos: [],
        allDocuments: [],
        allFolders: [],
        folderSearchQuery: "",
        isSubmitting: false,
        searchQuery: "",
        searchTimer: null,
    };

    function subjectIconName(folderName) {
        const lower = (folderName || "").toLowerCase();
        if (/dbms|sql|database|data\s*base/.test(lower)) return "database";
        if (/dsa|data\s*struct|algo|code|python|java|c\+\+|cpp|leetcode/.test(lower)) return "code-2";
        if (/network|cn\b|tcp|http|socket/.test(lower)) return "network";
        if (/\bos\b|operating|coa|arch|hardware|micro/.test(lower)) return "cpu";
        if (/ai\b|ml\b|machine|deep|neural|nlp|llm/.test(lower)) return "brain-circuit";
        if (/math|calc|prob|stat|discrete|algebra/.test(lower)) return "sigma";
        if (/web|html|css|react|mern|flask|backend|frontend/.test(lower)) return "globe";
        return "folder-kanban";
    }

    function el(id) {
        return document.getElementById(id);
    }

    function setStatus(elementId, message, isError = false) {
        const node = el(elementId);
        if (!node) return;
        node.textContent = message || "";
        node.classList.toggle("ws-error", Boolean(isError));
    }

    function isSafeYouTubeUrl(url) {
        return (
            typeof url === "string" &&
            (url.startsWith("https://www.youtube.com/") ||
                url.startsWith("https://youtu.be/"))
        );
    }

    function buildPdfViewUrl(documentId, page) {
        if (!documentId) return null;
        const base = `/documents/${encodeURIComponent(documentId)}/view`;
        const pageNum = Number(page);
        if (Number.isInteger(pageNum) && pageNum > 0) {
            return `${base}#page=${pageNum}`;
        }
        return base;
    }

    function renderSafeMarkdown(text) {
        if (typeof marked !== "undefined" && typeof DOMPurify !== "undefined") {
            return DOMPurify.sanitize(marked.parse(text || ""));
        }
        return null;
    }

    function renderMathIfAvailable(container) {
        if (typeof renderMathInElement === "function" && container) {
            try {
                renderMathInElement(container, {
                    delimiters: [
                        { left: "$$", right: "$$", display: true },
                        { left: "\\[", right: "\\]", display: true },
                        { left: "$", right: "$", display: false },
                        { left: "\\(", right: "\\)", display: false },
                    ],
                    throwOnError: false,
                });
            } catch (_) {
                // Gracefully ignore math rendering issues.
            }
        }
    }

    function enhanceCodeBlocks(container) {
        if (!container) return;
        container.querySelectorAll("pre").forEach((pre) => {
            if (pre.parentElement?.classList.contains("ws-code-wrapper")) return;
            const code = pre.querySelector("code");
            const langMatch = code?.className?.match(/language-([a-zA-Z0-9_+-]+)/);
            const langLabel = langMatch ? langMatch[1] : "code";

            const wrapper = document.createElement("div");
            wrapper.className = "ws-code-wrapper";

            const header = document.createElement("div");
            header.className = "ws-code-header";

            const lang = document.createElement("span");
            lang.textContent = langLabel;

            const copyBtn = document.createElement("button");
            copyBtn.type = "button";
            copyBtn.className = "ws-code-copy-btn";
            copyBtn.textContent = "Copy";
            copyBtn.addEventListener("click", () => {
                copyText(code ? code.textContent : pre.textContent, copyBtn, "Copy");
            });

            if (code && window.hljs && typeof window.hljs.highlightElement === "function") {
                try {
                    window.hljs.highlightElement(code);
                } catch (_) {
                    // Gracefully skip highlighting on unknown languages.
                }
            }

            header.append(lang, copyBtn);
            pre.parentNode.insertBefore(wrapper, pre);
            wrapper.append(header, pre);
        });
    }

    async function copyText(text, button, defaultLabel) {
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(text || "");
            } else {
                const temp = document.createElement("textarea");
                temp.value = text || "";
                document.body.appendChild(temp);
                temp.select();
                document.execCommand("copy");
                temp.remove();
            }
            if (button) {
                button.textContent = "Copied!";
                window.setTimeout(() => {
                    button.textContent = defaultLabel;
                }, 1500);
            }
        } catch (_) {
            if (button) {
                button.textContent = "Copy failed";
                window.setTimeout(() => {
                    button.textContent = defaultLabel;
                }, 1500);
            }
        }
    }

    async function apiRequest(url, options = {}) {
        const response = await fetch(url, {
            ...options,
            headers: {
                "Content-Type": "application/json",
                ...(options.headers || {}),
            },
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            throw new Error(data.error || `Request failed (${response.status}).`);
        }
        return data;
    }

    function autoResizeTextarea(textarea) {
        if (!textarea) return;
        textarea.style.height = "auto";
        textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
    }

    // ==========================================
    // VIEW SWITCHING & SIDEBAR DRAWER
    // ==========================================

    function showDashboardView() {
        state.activeFolderId = null;
        state.activeFolderName = "";
        state.activeConversationId = null;
        state.activeConversationTitle = "New Chat";
        state.conversations = [];
        state.messages = [];
        state.searchQuery = "";
        const searchInput = el("wsSearchInput");
        if (searchInput) searchInput.value = "";

        closeMobileDrawer();
        el("workspace")?.classList.remove("ws-in-folder");
        el("workspaceFolderView")?.classList.add("ws-hidden");
        el("workspaceDashboardView")?.classList.remove("ws-hidden");
        setStatus("wsDashboardStatus", "");
        loadFolders();
    }

    function showFolderView() {
        el("workspace")?.classList.add("ws-in-folder");
        el("workspaceDashboardView")?.classList.add("ws-hidden");
        el("workspaceFolderView")?.classList.remove("ws-hidden");
    }

    function isMobileView() {
        return window.matchMedia("(max-width: 960px)").matches;
    }

    function openSidebar() {
        const shell = el("wsShell");
        if (!shell) return;
        if (isMobileView()) {
            shell.classList.add("mobile-drawer-open");
            el("wsSidebarBackdrop")?.classList.remove("ws-hidden");
        } else {
            shell.classList.remove("sidebar-collapsed");
        }
    }

    function collapseSidebar() {
        const shell = el("wsShell");
        if (!shell) return;
        if (isMobileView()) {
            closeMobileDrawer();
        } else {
            shell.classList.add("sidebar-collapsed");
        }
    }

    function closeMobileDrawer() {
        el("wsShell")?.classList.remove("mobile-drawer-open");
        el("wsSidebarBackdrop")?.classList.add("ws-hidden");
    }

    function setMaterialsDrawerOpen(open) {
        const drawer = el("wsMaterialsDrawer");
        const toggleBtn = el("wsToggleMaterialsBtn");
        if (!drawer || !toggleBtn) return;
        drawer.classList.toggle("ws-hidden", !open);
        toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }

    // ==========================================
    // FOLDER DASHBOARD (LIST, CREATE, RENAME, DELETE)
    // ==========================================

    async function loadFolders() {
        const grid = el("wsFolderGrid");
        if (!grid) return;

        grid.innerHTML = "";
        const loading = document.createElement("p");
        loading.className = "ws-empty";
        loading.textContent = "Loading your folders...";
        grid.appendChild(loading);

        try {
            const data = await apiRequest("/api/workspace/folders", {
                method: "GET",
            });
            state.allFolders = data.folders || [];
            renderFolderGrid(filterFolders(state.allFolders, state.folderSearchQuery));
        } catch (error) {
            grid.innerHTML = "";
            setStatus("wsDashboardStatus", error.message, true);
        }
    }

    function filterFolders(folders, query) {
        const trimmed = (query || "").trim().toLowerCase();
        if (!trimmed) return folders;
        return folders.filter((f) => (f.name || "").toLowerCase().includes(trimmed));
    }

    function renderFolderGrid(folders) {
        const grid = el("wsFolderGrid");
        if (!grid) return;
        grid.innerHTML = "";

        if (!folders.length) {
            const empty = document.createElement("p");
            empty.className = "ws-empty";
            empty.textContent = state.folderSearchQuery
                ? `No folders matching "${state.folderSearchQuery}".`
                : "No subject folders yet. Create one above (for example, DBMS or Data Structures).";
            grid.appendChild(empty);
            return;
        }

        const newestId = state.allFolders[0]?.id;

        folders.forEach((folder) => {
            const card = document.createElement("article");
            card.className = "ws-folder-card";

            const top = document.createElement("div");

            const iconWrap = document.createElement("div");
            iconWrap.className = "ws-folder-icon-wrap";
            const iconEl = document.createElement("i");
            iconEl.setAttribute("data-lucide", subjectIconName(folder.name));
            iconWrap.appendChild(iconEl);

            const titleRow = document.createElement("div");
            titleRow.className = "ws-folder-title-row";

            const title = document.createElement("div");
            title.className = "ws-folder-card-title";
            title.textContent = folder.name;
            titleRow.appendChild(title);

            if (folder.id === newestId && state.allFolders.length > 0) {
                const recentTag = document.createElement("span");
                recentTag.className = "ws-recent-tag";
                recentTag.textContent = "Recent";
                titleRow.appendChild(recentTag);
            }

            const badges = document.createElement("div");
            badges.className = "ws-badges";

            const pdfBadge = document.createElement("span");
            pdfBadge.className = "ws-badge";
            pdfBadge.textContent = `${folder.pdf_count || 0} PDF${folder.pdf_count === 1 ? "" : "s"}`;

            const ytBadge = document.createElement("span");
            ytBadge.className = "ws-badge ws-badge-yt";
            ytBadge.textContent = `${folder.youtube_count || 0} Video${folder.youtube_count === 1 ? "" : "s"}`;

            badges.append(pdfBadge, ytBadge);
            top.append(iconWrap, titleRow, badges);

            const actions = document.createElement("div");
            actions.className = "ws-card-actions";

            const openBtn = document.createElement("button");
            openBtn.type = "button";
            openBtn.textContent = "Open";
            openBtn.addEventListener("click", () => openFolder(folder.id));

            const renameBtn = document.createElement("button");
            renameBtn.type = "button";
            renameBtn.className = "ws-btn-secondary";
            renameBtn.textContent = "Rename";
            renameBtn.addEventListener("click", () =>
                renameFolder(folder.id, folder.name, false)
            );

            const deleteBtn = document.createElement("button");
            deleteBtn.type = "button";
            deleteBtn.className = "ws-btn-danger";
            deleteBtn.textContent = "Delete";
            deleteBtn.addEventListener("click", () =>
                deleteFolder(folder.id, folder.name, false)
            );

            actions.append(openBtn, renameBtn, deleteBtn);
            card.append(top, actions);
            grid.appendChild(card);
        });

        window.refreshIcons?.();
    }

    async function handleCreateFolder(event) {
        event.preventDefault();
        const input = el("wsNewFolderName");
        const button = el("wsCreateFolderBtn");
        const name = (input?.value || "").trim();

        if (!name) {
            setStatus("wsDashboardStatus", "Please enter a folder name.", true);
            return;
        }

        button.disabled = true;
        setStatus("wsDashboardStatus", "Creating folder...");

        try {
            await apiRequest("/api/workspace/folders", {
                method: "POST",
                body: JSON.stringify({ name }),
            });
            input.value = "";
            setStatus("wsDashboardStatus", `Created folder "${name}".`);
            await loadFolders();
        } catch (error) {
            setStatus("wsDashboardStatus", error.message, true);
        } finally {
            button.disabled = false;
        }
    }

    async function renameFolder(folderId, currentName, insideFolder) {
        const nextName = window.prompt("Enter a new folder name:", currentName);
        if (nextName === null) return;
        const trimmed = nextName.trim();
        if (!trimmed) {
            setStatus(
                insideFolder ? "wsMaterialsStatus" : "wsDashboardStatus",
                "Folder name cannot be empty.",
                true
            );
            return;
        }

        try {
            const data = await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(folderId)}`,
                {
                    method: "PATCH",
                    body: JSON.stringify({ name: trimmed }),
                }
            );
            const updatedName = data.folder?.name || trimmed;
            if (insideFolder) {
                state.activeFolderName = updatedName;
                el("wsActiveFolderTitle").textContent = updatedName;
                setStatus("wsMaterialsStatus", `Renamed folder to "${updatedName}".`);
            } else {
                setStatus("wsDashboardStatus", `Renamed folder to "${updatedName}".`);
                await loadFolders();
            }
        } catch (error) {
            setStatus(
                insideFolder ? "wsMaterialsStatus" : "wsDashboardStatus",
                error.message,
                true
            );
        }
    }

    async function deleteFolder(folderId, folderName, insideFolder) {
        const confirmed = window.confirm(
            `Delete folder "${folderName}"?\n\nYour original uploaded PDFs and YouTube transcripts will NOT be deleted.`
        );
        if (!confirmed) return;

        try {
            await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(folderId)}`,
                { method: "DELETE" }
            );
            if (insideFolder) {
                showDashboardView();
            } else {
                await loadFolders();
            }
            setStatus("wsDashboardStatus", `Deleted folder "${folderName}".`);
        } catch (error) {
            setStatus(
                insideFolder ? "wsMaterialsStatus" : "wsDashboardStatus",
                error.message,
                true
            );
        }
    }

    // ==========================================
    // FOLDER DETAILS & MATERIALS
    // ==========================================

    async function openFolder(folderId) {
        state.activeFolderId = folderId;
        state.activeConversationId = null;
        state.activeConversationTitle = "New Chat";
        state.messages = [];
        state.searchQuery = "";
        const searchInput = el("wsSearchInput");
        if (searchInput) searchInput.value = "";

        showFolderView();
        setStatus("wsMaterialsStatus", "");
        setStatus("wsChatStatus", "");
        setMode("both");
        updateActiveHeader();
        renderMessages();

        try {
            const [detailData, docsData, convData] = await Promise.all([
                apiRequest(`/api/workspace/folders/${encodeURIComponent(folderId)}`, {
                    method: "GET",
                }),
                apiRequest("/documents", { method: "GET" }),
                apiRequest(
                    `/api/workspace/folders/${encodeURIComponent(folderId)}/conversations`,
                    { method: "GET" }
                ),
            ]);

            state.activeFolderName = detailData.folder?.name || "Folder";
            state.folderPdfs = detailData.pdfs || [];
            state.folderVideos = detailData.youtube_videos || [];
            state.allDocuments = docsData.documents || [];
            state.conversations = convData.conversations || [];

            el("wsActiveFolderTitle").textContent = state.activeFolderName;
            updateFolderCountMeta();
            renderPdfList();
            renderPdfDropdown();
            renderYoutubeList();

            // Automatically open materials drawer if folder is empty.
            setMaterialsDrawerOpen(
                state.folderPdfs.length === 0 && state.folderVideos.length === 0
            );

            renderConversationSidebar(convData.grouped);

            if (state.conversations.length > 0) {
                await openConversation(state.conversations[0].id);
            } else {
                updateActiveHeader();
                renderMessages();
            }
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    function updateFolderCountMeta() {
        const badge = el("wsActiveFolderCounts");
        if (!badge) return;
        badge.textContent = String(state.folderPdfs.length + state.folderVideos.length);
    }

    function updateActiveHeader() {
        const titleNode = el("wsActiveConvTitle");
        if (titleNode) {
            titleNode.textContent = state.activeConversationTitle || "New Chat";
        }
        const folderPill = el("wsActiveFolderTitle");
        if (folderPill && state.activeFolderName) {
            folderPill.textContent = state.activeFolderName;
        }
        const renameBtn = el("wsRenameConvBtn");
        if (renameBtn) renameBtn.disabled = !state.activeConversationId;
        const clearBtn = el("wsClearChatBtn");
        if (clearBtn) clearBtn.disabled = !state.activeConversationId;
    }

    async function refreshFolderMaterials() {
        if (!state.activeFolderId) return;
        const [detailData, docsData] = await Promise.all([
            apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}`,
                { method: "GET" }
            ),
            apiRequest("/documents", { method: "GET" }),
        ]);
        state.folderPdfs = detailData.pdfs || [];
        state.folderVideos = detailData.youtube_videos || [];
        state.allDocuments = docsData.documents || [];
        updateFolderCountMeta();
        renderPdfList();
        renderPdfDropdown();
        renderYoutubeList();
    }

    function renderPdfList() {
        const container = el("wsPdfList");
        if (!container) return;
        container.innerHTML = "";

        if (!state.folderPdfs.length) {
            const empty = document.createElement("p");
            empty.className = "ws-empty";
            empty.textContent = "No PDFs added yet.";
            container.appendChild(empty);
            return;
        }

        state.folderPdfs.forEach((pdf) => {
            const item = document.createElement("div");
            item.className = "ws-material-item";

            const info = document.createElement("div");
            info.className = "ws-material-info";

            const pdfUrl = buildPdfViewUrl(pdf.document_id);
            let name;
            if (pdfUrl) {
                name = document.createElement("a");
                name.href = pdfUrl;
                name.target = "_blank";
                name.rel = "noopener noreferrer";
            } else {
                name = document.createElement("span");
            }
            name.className = "ws-material-name";
            name.textContent = `📄 ${pdf.filename}`;

            const meta = document.createElement("span");
            meta.className = "ws-material-meta";
            meta.textContent = `${pdf.chunks || 0} indexed sections`;

            info.append(name, meta);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "ws-btn-danger ws-btn-small";
            removeBtn.textContent = "Remove";
            removeBtn.addEventListener("click", () =>
                removeMaterial(pdf.material_id, pdf.filename)
            );

            item.append(info, removeBtn);
            container.appendChild(item);
        });
    }

    function renderPdfDropdown() {
        const select = el("wsPdfSelect");
        if (!select) return;
        const existingIds = new Set(state.folderPdfs.map((p) => p.document_id));

        select.innerHTML = "";
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = state.allDocuments.length
            ? "Select an uploaded PDF..."
            : "Upload PDFs in Study Materials first";
        select.appendChild(placeholder);

        state.allDocuments.forEach((doc) => {
            const option = document.createElement("option");
            option.value = doc.id;
            const alreadyAdded = existingIds.has(doc.id);
            option.textContent = alreadyAdded
                ? `${doc.filename} (added)`
                : doc.filename;
            option.disabled = alreadyAdded;
            select.appendChild(option);
        });
    }

    function renderYoutubeList() {
        const container = el("wsYoutubeList");
        if (!container) return;
        container.innerHTML = "";

        if (!state.folderVideos.length) {
            const empty = document.createElement("p");
            empty.className = "ws-empty";
            empty.textContent = "No YouTube lectures added yet.";
            container.appendChild(empty);
            return;
        }

        state.folderVideos.forEach((video) => {
            const item = document.createElement("div");
            item.className = "ws-material-item";

            const info = document.createElement("div");
            info.className = "ws-material-info";

            let titleNode;
            if (isSafeYouTubeUrl(video.url)) {
                titleNode = document.createElement("a");
                titleNode.href = video.url;
                titleNode.target = "_blank";
                titleNode.rel = "noopener noreferrer";
            } else {
                titleNode = document.createElement("span");
            }
            titleNode.className = "ws-material-name";
            titleNode.textContent = `🎥 ${video.title}`;

            const meta = document.createElement("span");
            meta.className = "ws-material-meta";
            const transcriptText = video.has_transcript
                ? `${video.chunks || 0} sections`
                : "Transcript missing";
            const langText = video.language ? ` · ${video.language}` : "";
            meta.textContent = `${transcriptText}${langText}`;

            info.append(titleNode, meta);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "ws-btn-danger ws-btn-small";
            removeBtn.textContent = "Remove";
            removeBtn.addEventListener("click", () =>
                removeMaterial(video.material_id, video.title)
            );

            item.append(info, removeBtn);
            container.appendChild(item);
        });
    }

    async function handleAddPdf() {
        const select = el("wsPdfSelect");
        const button = el("wsAddPdfBtn");
        const documentId = select?.value || "";

        if (!state.activeFolderId) return;
        if (!documentId) {
            setStatus("wsMaterialsStatus", "Please select a PDF to add.", true);
            return;
        }

        button.disabled = true;
        setStatus("wsMaterialsStatus", "Adding PDF to folder...");

        try {
            await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/materials/pdf`,
                {
                    method: "POST",
                    body: JSON.stringify({ document_id: documentId }),
                }
            );
            await refreshFolderMaterials();
            setStatus("wsMaterialsStatus", "PDF added to folder.");
        } catch (error) {
            setStatus("wsMaterialsStatus", error.message, true);
        } finally {
            button.disabled = false;
        }
    }

    async function handleAddYoutube(event) {
        event.preventDefault();
        if (!state.activeFolderId) return;

        const urlInput = el("wsYoutubeUrl");
        const titleInput = el("wsYoutubeTitle");
        const button = el("wsAddYoutubeBtn");
        const url = (urlInput?.value || "").trim();
        const title = (titleInput?.value || "").trim();

        if (!url) {
            setStatus("wsMaterialsStatus", "Please enter a YouTube URL.", true);
            return;
        }

        button.disabled = true;
        setStatus("wsMaterialsStatus", "Fetching and saving YouTube transcript...");

        try {
            const payload = { url };
            if (title) payload.title = title;

            const data = await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/materials/youtube`,
                {
                    method: "POST",
                    body: JSON.stringify(payload),
                }
            );
            urlInput.value = "";
            titleInput.value = "";
            await refreshFolderMaterials();
            setStatus(
                "wsMaterialsStatus",
                data.reused_video
                    ? "Linked saved YouTube lecture to this folder."
                    : "YouTube lecture transcript saved and added."
            );
        } catch (error) {
            setStatus("wsMaterialsStatus", error.message, true);
        } finally {
            button.disabled = false;
        }
    }

    async function removeMaterial(materialId, label) {
        if (!state.activeFolderId) return;
        const confirmed = window.confirm(
            `Remove "${label}" from this folder?\n\nThe original file or video transcript will be kept.`
        );
        if (!confirmed) return;

        setStatus("wsMaterialsStatus", "Removing material link...");
        try {
            await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/materials/${encodeURIComponent(materialId)}`,
                { method: "DELETE" }
            );
            await refreshFolderMaterials();
            setStatus("wsMaterialsStatus", `Removed "${label}" from this folder.`);
        } catch (error) {
            setStatus("wsMaterialsStatus", error.message, true);
        }
    }

    // ==========================================
    // CONVERSATIONS SIDEBAR (NEW CHAT, SEARCH, RENAME, DELETE)
    // ==========================================

    async function loadConversations(query = "") {
        if (!state.activeFolderId) return;
        const trimmed = (query || "").trim();
        const qs = trimmed ? `?q=${encodeURIComponent(trimmed)}` : "";

        try {
            const data = await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/conversations${qs}`,
                { method: "GET" }
            );
            state.conversations = data.conversations || [];
            renderConversationSidebar(data.grouped);
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    function renderConversationSidebar(grouped) {
        const list = el("wsConversationList");
        if (!list) return;
        list.innerHTML = "";

        const hasAny = state.conversations.length > 0;
        if (!hasAny) {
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

            const groupHeading = document.createElement("div");
            groupHeading.className = "ws-conv-group-label";
            groupHeading.textContent = label;
            list.appendChild(groupHeading);

            items.forEach((conv) => {
                const row = document.createElement("div");
                row.className = "ws-conv-item";
                if (conv.id === state.activeConversationId) {
                    row.classList.add("active");
                }
                row.setAttribute("role", "button");
                row.tabIndex = 0;

                const title = document.createElement("span");
                title.className = "ws-conv-item-title";
                title.textContent = conv.title || "New Chat";
                title.title = conv.title || "New Chat";

                const actions = document.createElement("div");
                actions.className = "ws-conv-item-actions";

                const renameBtn = document.createElement("button");
                renameBtn.type = "button";
                renameBtn.className = "ws-conv-action-btn";
                renameBtn.title = "Rename conversation";
                renameBtn.setAttribute("aria-label", "Rename conversation");
                renameBtn.textContent = "✎";
                renameBtn.addEventListener("click", (event) => {
                    event.stopPropagation();
                    renameConversation(conv.id, conv.title);
                });

                const deleteBtn = document.createElement("button");
                deleteBtn.type = "button";
                deleteBtn.className = "ws-conv-action-btn delete";
                deleteBtn.title = "Delete conversation";
                deleteBtn.setAttribute("aria-label", "Delete conversation");
                deleteBtn.textContent = "✕";
                deleteBtn.addEventListener("click", (event) => {
                    event.stopPropagation();
                    deleteConversation(conv.id, conv.title);
                });

                actions.append(renameBtn, deleteBtn);
                row.append(title, actions);

                row.addEventListener("click", () => {
                    openConversation(conv.id);
                    closeMobileDrawer();
                });
                row.addEventListener("keydown", (event) => {
                    if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        openConversation(conv.id);
                        closeMobileDrawer();
                    }
                });

                list.appendChild(row);
            });
        });
    }

    async function handleNewChat() {
        if (!state.activeFolderId || state.isSubmitting) return;

        setStatus("wsChatStatus", "");
        setMode("both");

        try {
            const data = await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/conversations`,
                {
                    method: "POST",
                    body: JSON.stringify({ context_mode: "both" }),
                }
            );
            const conv = data.conversation;
            state.activeConversationId = conv.id;
            state.activeConversationTitle = conv.title || "New Chat";
            state.messages = [];
            updateActiveHeader();
            renderMessages();
            await loadConversations(state.searchQuery);
            closeMobileDrawer();
            el("wsQuestionInput")?.focus();
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    async function openConversation(conversationId) {
        if (!conversationId) return;
        setStatus("wsChatStatus", "");

        try {
            const data = await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(conversationId)}`,
                { method: "GET" }
            );
            const conv = data.conversation;
            state.activeConversationId = conv.id;
            state.activeConversationTitle = conv.title || "New Chat";
            state.messages = data.messages || [];
            setMode(conv.context_mode || "both");
            updateActiveHeader();
            renderMessages();
            highlightActiveConversation();
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    function highlightActiveConversation() {
        loadConversations(state.searchQuery);
    }

    async function renameConversation(conversationId, currentTitle) {
        const nextTitle = window.prompt(
            "Enter a new conversation title:",
            currentTitle || "New Chat"
        );
        if (nextTitle === null) return;
        const trimmed = nextTitle.trim();
        if (!trimmed) {
            setStatus("wsChatStatus", "Conversation title cannot be empty.", true);
            return;
        }

        try {
            const data = await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(conversationId)}`,
                {
                    method: "PATCH",
                    body: JSON.stringify({ title: trimmed }),
                }
            );
            if (conversationId === state.activeConversationId) {
                state.activeConversationTitle = data.conversation?.title || trimmed;
                updateActiveHeader();
            }
            await loadConversations(state.searchQuery);
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    async function deleteConversation(conversationId, title) {
        const confirmed = window.confirm(
            `Delete conversation "${title || "New Chat"}"?\n\nYour folder, PDFs, and YouTube lectures will NOT be deleted.`
        );
        if (!confirmed) return;

        try {
            await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(conversationId)}`,
                { method: "DELETE" }
            );
            const wasActive = conversationId === state.activeConversationId;
            await loadConversations(state.searchQuery);

            if (wasActive) {
                if (state.conversations.length > 0) {
                    await openConversation(state.conversations[0].id);
                } else {
                    state.activeConversationId = null;
                    state.activeConversationTitle = "New Chat";
                    state.messages = [];
                    setMode("both");
                    updateActiveHeader();
                    renderMessages();
                }
            }
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    async function handleClearConversation() {
        if (!state.activeConversationId || state.isSubmitting) return;
        if (!window.confirm("Clear all messages in this conversation?")) return;

        try {
            await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(state.activeConversationId)}/clear`,
                { method: "POST" }
            );
            state.messages = [];
            renderMessages();
            setStatus("wsChatStatus", "Conversation cleared.");
            await loadConversations(state.searchQuery);
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        }
    }

    // ==========================================
    // CONTEXT MODE & MESSAGE RENDERING
    // ==========================================

    function setMode(mode) {
        state.activeMode = MODE_HINTS[mode] ? mode : "both";
        document.querySelectorAll(".ws-mode-btn").forEach((btn) => {
            btn.classList.toggle("active", btn.dataset.mode === state.activeMode);
        });
        const hint = el("wsModeHint");
        if (hint) {
            hint.textContent = MODE_HINTS[state.activeMode];
        }
    }

    function buildCitationsSection(sources) {
        const pdfSources = Array.isArray(sources?.pdf_sources)
            ? sources.pdf_sources
            : [];
        const ytSources = Array.isArray(sources?.youtube_sources)
            ? sources.youtube_sources
            : [];

        if (!pdfSources.length && !ytSources.length) {
            return null;
        }

        const section = document.createElement("div");
        section.className = "ws-citations";

        const heading = document.createElement("div");
        heading.className = "ws-citations-heading";
        heading.textContent = "Source References";
        section.appendChild(heading);

        pdfSources.forEach((src) => {
            const details = document.createElement("details");
            details.className = "ws-citation-item";

            const summary = document.createElement("summary");
            summary.textContent =
                src.label || `${src.filename || "PDF"} — Page ${src.page ?? "Unknown"}`;
            details.appendChild(summary);

            const pdfUrl = buildPdfViewUrl(src.document_id, src.page);
            if (pdfUrl) {
                const link = document.createElement("a");
                link.className = "ws-citation-link";
                link.href = pdfUrl;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.textContent = src.page
                    ? `Open page ${src.page} in PDF ↗`
                    : "Open PDF ↗";
                details.appendChild(link);
            }

            if (src.preview) {
                const preview = document.createElement("p");
                preview.className = "ws-citation-preview";
                preview.textContent = src.preview;
                details.appendChild(preview);
            }
            section.appendChild(details);
        });

        ytSources.forEach((src) => {
            const details = document.createElement("details");
            details.className = "ws-citation-item ws-citation-yt";

            const summary = document.createElement("summary");
            summary.textContent =
                src.label ||
                (src.timestamp ? `${src.title} — ${src.timestamp}` : src.title);
            details.appendChild(summary);

            if (isSafeYouTubeUrl(src.url)) {
                const link = document.createElement("a");
                link.className = "ws-citation-link";
                link.href = src.url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.textContent = src.timestamp
                    ? `Jump to ${src.timestamp} on YouTube ↗`
                    : "Open on YouTube ↗";
                details.appendChild(link);
            }

            if (src.preview) {
                const preview = document.createElement("p");
                preview.className = "ws-citation-preview";
                preview.textContent = src.preview;
                details.appendChild(preview);
            }
            section.appendChild(details);
        });

        return section;
    }

    function renderMessages() {
        const chatBox = el("wsChatBox");
        if (!chatBox) return;
        chatBox.innerHTML = "";

        if (!state.messages.length) {
            const welcome = document.createElement("div");
            welcome.className = "ws-welcome";
            const h3 = document.createElement("h3");
            h3.textContent = state.activeFolderName
                ? `Study ${state.activeFolderName}`
                : "Start a Study Conversation";
            const p = document.createElement("p");
            p.textContent =
                "Ask a question using Assignment only, YouTube only, or Both. Every answer is grounded in this folder's materials with page and timestamp citations.";
            welcome.append(h3, p);
            chatBox.appendChild(welcome);
            return;
        }

        // Track index of the last assistant message for the Regenerate button.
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

                const tag = document.createElement("span");
                tag.className = "ws-mode-tag";
                tag.textContent = MODE_LABELS[msg.context_mode] || MODE_LABELS.both;
                userNode.appendChild(tag);

                chatBox.appendChild(userNode);
            } else {
                const card = document.createElement("div");
                card.className = "ai-message";

                const header = document.createElement("div");
                header.className = "ws-ai-header";
                const heading = document.createElement("b");
                heading.textContent = "AI Workspace Tutor";
                const modeTag = document.createElement("span");
                modeTag.className = "ws-mode-tag";
                modeTag.textContent = MODE_LABELS[msg.context_mode] || MODE_LABELS.both;
                header.append(heading, modeTag);

                const content = document.createElement("div");
                content.className = "markdown-content";
                const rendered = renderSafeMarkdown(msg.content);
                if (rendered !== null) {
                    content.innerHTML = rendered;
                } else {
                    content.textContent = msg.content || "";
                }
                enhanceCodeBlocks(content);
                renderMathIfAvailable(content);

                card.append(header, content);

                const citations = buildCitationsSection(msg.sources);
                if (citations) {
                    card.appendChild(citations);
                }

                const actionBar = document.createElement("div");
                actionBar.className = "ws-ai-actions";

                const copyBtn = document.createElement("button");
                copyBtn.type = "button";
                copyBtn.className = "ws-action-chip";
                copyBtn.textContent = "Copy answer";
                copyBtn.addEventListener("click", () =>
                    copyText(msg.content || "", copyBtn, "Copy answer")
                );
                actionBar.appendChild(copyBtn);

                if (index === lastAssistantIdx && state.activeConversationId) {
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

    function appendThinkingIndicator(labelText) {
        const chatBox = el("wsChatBox");
        if (!chatBox) return null;
        const box = document.createElement("div");
        box.className = "ws-thinking";
        const spinner = document.createElement("span");
        spinner.className = "ws-spinner";
        const text = document.createElement("span");
        text.textContent = labelText || "Searching folder materials and thinking...";
        box.append(spinner, text);
        chatBox.appendChild(box);
        chatBox.scrollTop = chatBox.scrollHeight;
        return box;
    }

    function setComposerBusy(busy) {
        state.isSubmitting = busy;
        const sendBtn = el("wsAskBtn");
        const newChatBtn = el("wsNewChatBtn");
        if (sendBtn) {
            sendBtn.disabled = busy;
            sendBtn.textContent = busy ? "..." : "Send";
        }
        if (newChatBtn) newChatBtn.disabled = busy;
    }

    async function handleSendMessage() {
        if (!state.activeFolderId || state.isSubmitting) return;

        const input = el("wsQuestionInput");
        const question = (input?.value || "").trim();
        if (!question) {
            setStatus("wsChatStatus", "Please enter a question.", true);
            return;
        }

        const mode = state.activeMode;
        setComposerBusy(true);
        setStatus("wsChatStatus", "");

        // Keep typed question safely so errors never erase what the student wrote.
        const thinkingNode = appendThinkingIndicator(
            "Searching folder materials and generating answer..."
        );

        try {
            // Auto-create a conversation if the student starts typing right away.
            if (!state.activeConversationId) {
                const created = await apiRequest(
                    `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/conversations`,
                    {
                        method: "POST",
                        body: JSON.stringify({ context_mode: mode }),
                    }
                );
                state.activeConversationId = created.conversation.id;
                state.activeConversationTitle = created.conversation.title || "New Chat";
            }

            const data = await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(state.activeConversationId)}/messages`,
                {
                    method: "POST",
                    body: JSON.stringify({ question, mode }),
                }
            );

            input.value = "";
            autoResizeTextarea(input);

            state.activeConversationTitle =
                data.conversation?.title || state.activeConversationTitle;
            state.messages.push(data.user_message, data.assistant_message);
            updateActiveHeader();
            renderMessages();
            await loadConversations(state.searchQuery);
        } catch (error) {
            if (thinkingNode) thinkingNode.remove();
            setStatus("wsChatStatus", error.message, true);
        } finally {
            setComposerBusy(false);
            // Re-enable Regenerate button after state settles.
            const chatBox = el("wsChatBox");
            chatBox?.querySelectorAll(".ws-action-chip").forEach((btn) => {
                btn.disabled = false;
            });
            el("wsQuestionInput")?.focus();
        }
    }

    async function handleRegenerate() {
        if (!state.activeConversationId || state.isSubmitting) return;

        setComposerBusy(true);
        setStatus("wsChatStatus", "");
        const thinkingNode = appendThinkingIndicator("Regenerating answer...");

        try {
            const data = await apiRequest(
                `/api/workspace/conversations/${encodeURIComponent(state.activeConversationId)}/regenerate`,
                {
                    method: "POST",
                    body: JSON.stringify({ mode: state.activeMode }),
                }
            );

            // Replace the last assistant message in place (never duplicates user prompt).
            let replaced = false;
            for (let i = state.messages.length - 1; i >= 0; i -= 1) {
                if (state.messages[i].role === "assistant") {
                    state.messages[i] = data.assistant_message;
                    replaced = true;
                    break;
                }
            }
            if (!replaced) {
                state.messages.push(data.assistant_message);
            }

            state.activeConversationTitle =
                data.conversation?.title || state.activeConversationTitle;
            updateActiveHeader();
            renderMessages();
            await loadConversations(state.searchQuery);
        } catch (error) {
            if (thinkingNode) thinkingNode.remove();
            setStatus("wsChatStatus", error.message, true);
        } finally {
            setComposerBusy(false);
            el("wsChatBox")
                ?.querySelectorAll(".ws-action-chip")
                .forEach((btn) => {
                    btn.disabled = false;
                });
        }
    }

    // ==========================================
    // INITIALIZE EVENT LISTENERS
    // ==========================================

    document.addEventListener("DOMContentLoaded", () => {
        el("workspaceNavButton")?.addEventListener("click", () => {
            if (!state.activeFolderId) {
                loadFolders();
            } else {
                refreshFolderMaterials().catch(() => {});
                loadConversations(state.searchQuery).catch(() => {});
            }
        });

        el("wsCreateFolderForm")?.addEventListener("submit", handleCreateFolder);
        el("wsFolderSearch")?.addEventListener("input", (event) => {
            state.folderSearchQuery = event.target.value;
            renderFolderGrid(filterFolders(state.allFolders, state.folderSearchQuery));
        });
        el("wsBackButton")?.addEventListener("click", showDashboardView);
        el("wsSidebarCollapseBtn")?.addEventListener("click", collapseSidebar);
        el("wsSidebarOpenBtn")?.addEventListener("click", openSidebar);
        el("wsSidebarBackdrop")?.addEventListener("click", closeMobileDrawer);

        el("wsNewChatBtn")?.addEventListener("click", handleNewChat);
        el("wsRenameConvBtn")?.addEventListener("click", () => {
            if (state.activeConversationId) {
                renameConversation(
                    state.activeConversationId,
                    state.activeConversationTitle
                );
            }
        });
        el("wsClearChatBtn")?.addEventListener("click", handleClearConversation);

        el("wsSearchInput")?.addEventListener("input", (event) => {
            state.searchQuery = event.target.value;
            window.clearTimeout(state.searchTimer);
            state.searchTimer = window.setTimeout(() => {
                loadConversations(state.searchQuery);
            }, 220);
        });

        el("wsToggleMaterialsBtn")?.addEventListener("click", () => {
            const drawer = el("wsMaterialsDrawer");
            setMaterialsDrawerOpen(drawer?.classList.contains("ws-hidden"));
        });

        el("wsRenameFolderBtn")?.addEventListener("click", () => {
            if (state.activeFolderId) {
                renameFolder(state.activeFolderId, state.activeFolderName, true);
            }
        });
        el("wsDeleteFolderBtn")?.addEventListener("click", () => {
            if (state.activeFolderId) {
                deleteFolder(state.activeFolderId, state.activeFolderName, true);
            }
        });

        el("wsAddPdfBtn")?.addEventListener("click", handleAddPdf);
        el("wsAddYoutubeForm")?.addEventListener("submit", handleAddYoutube);

        document.querySelectorAll(".ws-mode-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                setMode(btn.dataset.mode);
                if (state.activeConversationId) {
                    apiRequest(
                        `/api/workspace/conversations/${encodeURIComponent(state.activeConversationId)}`,
                        {
                            method: "PATCH",
                            body: JSON.stringify({ context_mode: state.activeMode }),
                        }
                    ).catch(() => {});
                }
            });
        });

        const questionInput = el("wsQuestionInput");
        el("wsAskBtn")?.addEventListener("click", handleSendMessage);
        questionInput?.addEventListener("input", () => autoResizeTextarea(questionInput));
        questionInput?.addEventListener("keydown", (event) => {
            if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                handleSendMessage();
            }
        });

        const logoutBtn = el("sidebarLogoutButton");
        logoutBtn?.addEventListener("click", async () => {
            if (!window.confirm("Log out of AI Study Assistant?")) return;
            logoutBtn.disabled = true;
            try {
                const data = await apiRequest("/logout", { method: "POST" });
                window.location.href = data.redirect || "/login";
            } catch (error) {
                window.alert("Logout failed: " + error.message);
                logoutBtn.disabled = false;
            }
        });

        loadFolders();
    });
})();
