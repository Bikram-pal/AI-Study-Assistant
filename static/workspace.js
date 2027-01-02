// ==========================================
// STUDY WORKSPACE FRONTEND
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

    const state = {
        activeFolderId: null,
        activeFolderName: "",
        activeMode: "both",
        folderPdfs: [],
        folderVideos: [],
        allDocuments: [],
    };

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

    // ==========================================
    // VIEW SWITCHING
    // ==========================================

    function showDashboardView() {
        state.activeFolderId = null;
        state.activeFolderName = "";
        el("workspaceFolderView")?.classList.add("ws-hidden");
        el("workspaceDashboardView")?.classList.remove("ws-hidden");
        setStatus("wsDashboardStatus", "");
        loadFolders();
    }

    function showFolderView() {
        el("workspaceDashboardView")?.classList.add("ws-hidden");
        el("workspaceFolderView")?.classList.remove("ws-hidden");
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
            renderFolderGrid(data.folders || []);
        } catch (error) {
            grid.innerHTML = "";
            setStatus("wsDashboardStatus", error.message, true);
        }
    }

    function renderFolderGrid(folders) {
        const grid = el("wsFolderGrid");
        if (!grid) return;
        grid.innerHTML = "";

        if (!folders.length) {
            const empty = document.createElement("p");
            empty.className = "ws-empty";
            empty.textContent =
                "No subject folders yet. Create one above (for example, DBMS or Data Structures).";
            grid.appendChild(empty);
            return;
        }

        folders.forEach((folder) => {
            const card = document.createElement("article");
            card.className = "ws-folder-card";

            const top = document.createElement("div");
            const title = document.createElement("div");
            title.className = "ws-folder-card-title";
            title.textContent = folder.name;

            const badges = document.createElement("div");
            badges.className = "ws-badges";

            const pdfBadge = document.createElement("span");
            pdfBadge.className = "ws-badge";
            pdfBadge.textContent = `${folder.pdf_count || 0} PDF${folder.pdf_count === 1 ? "" : "s"}`;

            const ytBadge = document.createElement("span");
            ytBadge.className = "ws-badge ws-badge-yt";
            ytBadge.textContent = `${folder.youtube_count || 0} Video${folder.youtube_count === 1 ? "" : "s"}`;

            badges.append(pdfBadge, ytBadge);
            top.append(title, badges);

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
        showFolderView();
        setStatus("wsMaterialsStatus", "Loading folder materials...");
        setStatus("wsChatStatus", "");
        setMode("both");

        try {
            const [detailData, docsData, historyData] = await Promise.all([
                apiRequest(`/api/workspace/folders/${encodeURIComponent(folderId)}`, {
                    method: "GET",
                }),
                apiRequest("/documents", { method: "GET" }),
                apiRequest(
                    `/api/workspace/folders/${encodeURIComponent(folderId)}/chat/history`,
                    { method: "GET" }
                ),
            ]);

            state.activeFolderName = detailData.folder?.name || "Folder";
            state.folderPdfs = detailData.pdfs || [];
            state.folderVideos = detailData.youtube_videos || [];
            state.allDocuments = docsData.documents || [];

            el("wsActiveFolderTitle").textContent = state.activeFolderName;
            updateFolderCountMeta();
            renderPdfList();
            renderPdfDropdown();
            renderYoutubeList();
            renderChatHistory(historyData.history || []);
            setStatus("wsMaterialsStatus", "");
        } catch (error) {
            setStatus("wsMaterialsStatus", error.message, true);
        }
    }

    function updateFolderCountMeta() {
        const meta = el("wsActiveFolderCounts");
        if (!meta) return;
        const pCount = state.folderPdfs.length;
        const yCount = state.folderVideos.length;
        meta.textContent = `${pCount} PDF${pCount === 1 ? "" : "s"} · ${yCount} YouTube lecture${yCount === 1 ? "" : "s"}`;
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
            empty.textContent = "No PDFs added to this folder yet.";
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
            : "No uploaded PDFs yet (upload in Study Materials)";
        select.appendChild(placeholder);

        state.allDocuments.forEach((doc) => {
            const option = document.createElement("option");
            option.value = doc.id;
            const alreadyAdded = existingIds.has(doc.id);
            option.textContent = alreadyAdded
                ? `${doc.filename} (already in folder)`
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
            empty.textContent = "No YouTube lectures added to this folder yet.";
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
                ? `${video.chunks || 0} transcript sections`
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
        setStatus(
            "wsMaterialsStatus",
            "Fetching and saving YouTube transcript..."
        );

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
    // WORKSPACE CHATBOT & CITATIONS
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

    function appendUserMessage(chatBox, question, mode) {
        const msg = document.createElement("p");
        msg.className = "user-message";
        msg.textContent = `You: ${question}`;

        const tag = document.createElement("span");
        tag.className = "ws-mode-tag";
        tag.textContent = MODE_LABELS[mode] || MODE_LABELS.both;
        msg.appendChild(tag);

        chatBox.appendChild(msg);
        chatBox.scrollTop = chatBox.scrollHeight;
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

    function appendAIMessage(chatBox, answerText, sources) {
        const card = document.createElement("div");
        card.className = "ai-message";

        const heading = document.createElement("b");
        heading.textContent = "AI Workspace Tutor";

        const content = document.createElement("div");
        content.className = "markdown-content";
        const rendered = renderSafeMarkdown(answerText);
        if (rendered !== null) {
            content.innerHTML = rendered;
        } else {
            content.textContent = answerText;
        }

        card.append(heading, content);

        const citations = buildCitationsSection(sources);
        if (citations) {
            card.appendChild(citations);
        }

        chatBox.appendChild(card);
        chatBox.scrollTop = chatBox.scrollHeight;
    }

    function renderChatHistory(history) {
        const chatBox = el("wsChatBox");
        if (!chatBox) return;
        chatBox.innerHTML = "";

        if (!history.length) {
            const empty = document.createElement("p");
            empty.className = "ws-empty";
            empty.textContent =
                "Ask a question about this folder's PDFs, YouTube lectures, or compare both.";
            chatBox.appendChild(empty);
            return;
        }

        history.forEach((turn) => {
            appendUserMessage(chatBox, turn.question, turn.mode || "both");
            appendAIMessage(chatBox, turn.answer, turn.sources);
        });
    }

    async function handleAskQuestion() {
        if (!state.activeFolderId) return;

        const input = el("wsQuestionInput");
        const button = el("wsAskBtn");
        const chatBox = el("wsChatBox");
        const question = (input?.value || "").trim();

        if (!question) {
            setStatus("wsChatStatus", "Please enter a question.", true);
            return;
        }

        // Remove empty placeholder if present
        const emptyNode = chatBox.querySelector(".ws-empty");
        if (emptyNode) emptyNode.remove();

        const mode = state.activeMode;
        appendUserMessage(chatBox, question, mode);
        input.value = "";

        button.disabled = true;
        setStatus("wsChatStatus", "Searching folder materials and generating answer...");

        try {
            const data = await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/chat`,
                {
                    method: "POST",
                    body: JSON.stringify({ question, mode }),
                }
            );
            appendAIMessage(chatBox, data.answer, data.sources);
            setStatus("wsChatStatus", "");
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        } finally {
            button.disabled = false;
            chatBox.scrollTop = chatBox.scrollHeight;
        }
    }

    async function handleClearChat() {
        if (!state.activeFolderId) return;
        if (!window.confirm("Clear this folder's chat history?")) return;

        const button = el("wsClearChatBtn");
        button.disabled = true;
        setStatus("wsChatStatus", "Clearing chat...");

        try {
            await apiRequest(
                `/api/workspace/folders/${encodeURIComponent(state.activeFolderId)}/chat/clear`,
                { method: "POST" }
            );
            renderChatHistory([]);
            setStatus("wsChatStatus", "Folder chat cleared.");
        } catch (error) {
            setStatus("wsChatStatus", error.message, true);
        } finally {
            button.disabled = false;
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
            }
        });

        el("wsCreateFolderForm")?.addEventListener("submit", handleCreateFolder);
        el("wsBackButton")?.addEventListener("click", showDashboardView);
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
            btn.addEventListener("click", () => setMode(btn.dataset.mode));
        });

        el("wsAskBtn")?.addEventListener("click", handleAskQuestion);
        el("wsQuestionInput")?.addEventListener("keydown", (event) => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                handleAskQuestion();
            }
        });
        el("wsClearChatBtn")?.addEventListener("click", handleClearChat);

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
