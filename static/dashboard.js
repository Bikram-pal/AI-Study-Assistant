// ==========================================
// HOME DASHBOARD & PROFILE (REAL MONGODB DATA)
// ==========================================

(function () {
    function el(id) {
        return document.getElementById(id);
    }

    function formatDate(iso) {
        if (!iso) return "";
        try {
            return new Date(iso).toLocaleDateString(undefined, {
                month: "short",
                day: "numeric",
            });
        } catch (_) {
            return "";
        }
    }

    function initials(name) {
        const parts = (name || "S").trim().split(/\s+/);
        return (parts[0]?.[0] || "S").toUpperCase();
    }

    function iconForChatType(chatType) {
        if (chatType === "pdf") return "file-text";
        if (chatType === "youtube") return "youtube";
        return "folder-kanban";
    }

    function labelForChatType(conv) {
        if (conv.chat_type === "pdf") return "PDF Chat";
        if (conv.chat_type === "youtube") return conv.video_title || "YouTube Learning";
        return conv.folder_name ? `Workspace · ${conv.folder_name}` : "Study Workspace";
    }

    function createListRow({ icon, title, subtitle, onClick, href }) {
        const tag = href ? "a" : "button";
        const row = document.createElement(tag);
        row.className = "dash-list-item";
        if (href) {
            row.href = href;
            row.target = "_blank";
            row.rel = "noopener noreferrer";
        } else {
            row.type = "button";
            if (typeof onClick === "function") row.addEventListener("click", onClick);
        }

        const left = document.createElement("div");
        left.className = "dash-list-left";

        const iconEl = document.createElement("i");
        iconEl.setAttribute("data-lucide", icon);

        const textWrap = document.createElement("div");
        textWrap.className = "dash-list-text";

        const strong = document.createElement("strong");
        strong.textContent = title;

        const small = document.createElement("small");
        small.textContent = subtitle;

        textWrap.append(strong, small);
        left.append(iconEl, textWrap);

        const arrow = document.createElement("i");
        arrow.setAttribute("data-lucide", href ? "external-link" : "chevron-right");
        arrow.style.width = "16px";
        arrow.style.height = "16px";
        arrow.style.color = "#9aa7bf";

        row.append(left, arrow);
        return row;
    }

    function renderDashboard(data) {
        const user = data.user || {};
        const stats = data.stats || {};
        const fullName = user.full_name || "Student";
        const email = user.email || "";

        // Hero + Profile chip
        const firstName = fullName.split(/\s+/)[0] || "Student";
        if (el("dashWelcomeHeading")) {
            el("dashWelcomeHeading").textContent = `Welcome back, ${firstName}`;
        }
        if (el("dashHeroDate")) {
            el("dashHeroDate").textContent = new Date().toLocaleDateString(undefined, {
                weekday: "short",
                month: "short",
                day: "numeric",
            });
        }
        if (el("dashAvatar")) el("dashAvatar").textContent = initials(fullName);
        if (el("dashProfileName")) el("dashProfileName").textContent = fullName;
        if (el("dashProfileEmail")) el("dashProfileEmail").textContent = email;

        // Profile page fields
        if (el("profileAvatarLg")) el("profileAvatarLg").textContent = initials(fullName);
        if (el("profileFullName")) el("profileFullName").textContent = fullName;
        if (el("profileEmail")) el("profileEmail").textContent = email || "—";
        if (el("profileRole")) el("profileRole").textContent = user.role || "student";
        if (el("profileStatPdfs")) el("profileStatPdfs").textContent = String(stats.pdfs ?? 0);
        if (el("profileStatVideos")) el("profileStatVideos").textContent = String(stats.youtube_videos ?? 0);
        if (el("profileStatChats")) el("profileStatChats").textContent = String(stats.conversations ?? 0);

        // Real KPI stats
        if (el("statTotalPdfs")) el("statTotalPdfs").textContent = String(stats.pdfs ?? 0);
        if (el("statTotalVideos")) el("statTotalVideos").textContent = String(stats.youtube_videos ?? 0);
        if (el("statTotalChats")) el("statTotalChats").textContent = String(stats.conversations ?? 0);
        if (el("statTotalFolders")) el("statTotalFolders").textContent = String(stats.folders ?? 0);

        // Continue Learning card
        const continueCard = el("dashContinueCard");
        const recentConvs = data.recent_conversations || [];
        if (continueCard) {
            if (recentConvs.length > 0) {
                const latest = recentConvs[0];
                continueCard.classList.remove("ws-hidden");
                el("dashContinueTitle").textContent = latest.title || "New Chat";
                el("dashContinueMeta").textContent = labelForChatType(latest);
                el("dashContinueBtn").onclick = () => {
                    if (latest.chat_type === "pdf") {
                        window.navigateToPage("assignment");
                    } else if (latest.chat_type === "youtube") {
                        window.navigateToPage("youtube");
                    } else {
                        window.navigateToPage("workspace");
                    }
                };
            } else {
                continueCard.classList.add("ws-hidden");
            }
        }

        // Recently studied materials (PDFs + YouTube lectures)
        const materialsList = el("dashRecentMaterials");
        if (materialsList) {
            materialsList.innerHTML = "";
            const combined = [];
            (data.recent_pdfs || []).forEach((pdf) => {
                combined.push({
                    icon: "file-text",
                    title: pdf.filename,
                    subtitle: `PDF · ${pdf.chunks || 0} sections · ${formatDate(pdf.uploaded_at)}`,
                    href: `/documents/${encodeURIComponent(pdf.id)}/view`,
                    sortKey: pdf.uploaded_at || "",
                });
            });
            (data.recent_videos || []).forEach((video) => {
                combined.push({
                    icon: "youtube",
                    title: video.title,
                    subtitle: `Lecture · ${video.chunks || 0} sections · ${formatDate(video.updated_at)}`,
                    href: video.url,
                    sortKey: video.updated_at || "",
                });
            });
            combined.sort((a, b) => (b.sortKey || "").localeCompare(a.sortKey || ""));

            if (!combined.length) {
                const empty = document.createElement("p");
                empty.className = "dash-empty";
                empty.textContent = "No study materials yet. Upload a PDF or process a YouTube lecture.";
                materialsList.appendChild(empty);
            } else {
                combined.slice(0, 5).forEach((item) => {
                    materialsList.appendChild(createListRow(item));
                });
            }
        }

        // Recent conversations
        const convList = el("dashRecentConversations");
        if (convList) {
            convList.innerHTML = "";
            if (!recentConvs.length) {
                const empty = document.createElement("p");
                empty.className = "dash-empty";
                empty.textContent = "No conversations yet. Start a chat in PDF, YouTube, or Study Workspace.";
                convList.appendChild(empty);
            } else {
                recentConvs.forEach((conv) => {
                    convList.appendChild(
                        createListRow({
                            icon: iconForChatType(conv.chat_type),
                            title: conv.title || "New Chat",
                            subtitle: `${labelForChatType(conv)} · ${formatDate(conv.updated_at)}`,
                            onClick: () => {
                                if (conv.chat_type === "pdf") {
                                    window.navigateToPage("assignment");
                                } else if (conv.chat_type === "youtube") {
                                    window.navigateToPage("youtube");
                                } else {
                                    window.navigateToPage("workspace");
                                }
                            },
                        })
                    );
                });
            }
        }

        window.refreshIcons?.();
    }

    async function loadDashboardSummary() {
        try {
            const response = await fetch("/api/dashboard/summary");
            if (!response.ok) return;
            const data = await response.json();
            renderDashboard(data);
        } catch (_) {
            // Keep UI clean if request fails transiently.
        }
    }

    window.loadDashboardSummary = loadDashboardSummary;

    document.addEventListener("DOMContentLoaded", () => {
        loadDashboardSummary();
    });
})();
