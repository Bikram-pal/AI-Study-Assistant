// ==========================================
// SHARED CHAT UI UTILITIES
// Reused across Main PDF Chat, YouTube Learning, and Study Workspace.
// ==========================================

(function () {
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
                // Gracefully ignore math rendering errors.
            }
        }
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

    function autoResizeTextarea(textarea) {
        if (!textarea) return;
        textarea.style.height = "auto";
        textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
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

    window.ChatUI = {
        isSafeYouTubeUrl,
        buildPdfViewUrl,
        renderSafeMarkdown,
        renderMathIfAvailable,
        copyText,
        enhanceCodeBlocks,
        buildCitationsSection,
        autoResizeTextarea,
        apiRequest,
    };
})();
