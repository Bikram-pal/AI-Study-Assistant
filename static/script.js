// ==========================================
// MARKDOWN RENDERING
// ==========================================

function renderMarkdown(text) {
    if (typeof marked === "undefined" ||
        typeof DOMPurify === "undefined") {
        return null;
    }

    return DOMPurify.sanitize(marked.parse(text));
}

function addAIAnswer(chatBox, answerText, sourceText, sourceDetails = []) {
    const answer = document.createElement("div");
    answer.className = "ai-message";

    const heading = document.createElement("b");
    heading.textContent = "🤖 AI Assistant";

    const content = document.createElement("div");
    content.className = "markdown-content";

    const renderedHTML = renderMarkdown(answerText);

    if (renderedHTML !== null) {
        content.innerHTML = renderedHTML;
    } else {
        content.textContent = answerText;
    }

    answer.append(heading, content);

    if (Array.isArray(sourceDetails) && sourceDetails.length > 0) {
        const sourceSection = document.createElement("div");
        sourceSection.className = "answer-source-previews";

        const sourceHeading = document.createElement("strong");
        sourceHeading.textContent = "📚 PDF sources";
        sourceSection.appendChild(sourceHeading);

        sourceDetails.forEach(source => {
            const details = document.createElement("details");
            details.className = "source-preview";

            const summary = document.createElement("summary");
            const filename = source.filename || "Study document";
            const page = source.page ?? "Unknown";
            summary.textContent = `${filename} — PDF page ${page}`;

            const preview = document.createElement("p");
            preview.className = "source-preview-text";
            preview.textContent = source.preview || "No text preview was returned.";

            details.append(summary, preview);

            if (source.preview_truncated) {
                const note = document.createElement("small");
                note.className = "source-preview-note";
                note.textContent = "Preview shortened. Open the PDF to read the full passage.";
                details.appendChild(note);
            }

            sourceSection.appendChild(details);
        });

        answer.appendChild(sourceSection);
    } else if (sourceText) {
        const sources = document.createElement("small");
        sources.className = "answer-sources";
        sources.textContent = sourceText;
        answer.appendChild(sources);
    }

    chatBox.appendChild(answer);
    chatBox.scrollTop = chatBox.scrollHeight;
}


// ==========================================
// CHECK WHETHER PDF SOURCES SHOULD BE SHOWN
// ==========================================

function shouldShowPDFSources(answerText, data) {
    if (typeof data.source_used === "boolean") {
        return data.source_used;
    }

    if (typeof data.grounded === "boolean") {
        return data.grounded;
    }

    const answer = answerText.toLowerCase();

    const generalKnowledgeIndicators = [
        "general knowledge",
        "not from your pdf",
        "not from the pdf",
        "not supported by your pdf",
        "not supported by the pdf",
        "your pdf does not contain",
        "the pdf does not contain",
        "the retrieved passages do not",
        "retrieved passages are not relevant",
        "these passages are not relevant",
        "cannot cite these pages",
        "can't cite these pages",
        "cannot be verified from the pdf",
        "not found in the uploaded document",
        "not found in your uploaded document",
        "not sourced from your pdf",
        "not from your pdfs",
        "not from the pdfs",
        "not from the retrieved study material",
        "not drawn from your pdf",
        "not drawn from the pdf",
        "not contained in your pdf",
        "not contained in the pdf",
        "not in the supplied pdf",
        "not in the supplied pdfs",
        "not from the PDFs you supplied",
        "not from the pdfs you supplied",
        "not sourced from the supplied pdfs",
        "not sourced from supplied pdfs",
        "cannot cite any dbms-specific content"
    ];

    return !generalKnowledgeIndicators.some(
        phrase => answer.includes(phrase)
    );
}


// ==========================================
// RESTORE CHAT HISTORY
// ==========================================

async function restoreChatHistory(chatType, chatBoxId, statusId) {
    const chatBox = document.getElementById(chatBoxId);
    const status = document.getElementById(statusId);

    if (!chatBox) return;

    try {
        const response = await fetch(`/history/${chatType}`);
        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not restore conversation.");
        }

        chatBox.innerHTML = "";

        (data.history || []).forEach(item => {
            const userMessage = document.createElement("p");
            userMessage.className = "user-message";
            userMessage.textContent = "You: " + item.question;
            chatBox.appendChild(userMessage);

            addAIAnswer(chatBox, item.answer, null);
        });

        chatBox.scrollTop = chatBox.scrollHeight;

    } catch (error) {
        if (status) {
            status.textContent = "Could not restore chat: " + error.message;
        }
    }
}


// ==========================================
// PAGE NAVIGATION
// ==========================================

function showPage(pageId) {
    document.querySelectorAll(".page").forEach(page => {
        page.classList.remove("active");
    });

    const selectedPage = document.getElementById(pageId);

    if (selectedPage) {
        selectedPage.classList.add("active");
    }
}


// ==========================================
// LOAD UPLOADED DOCUMENTS
// ==========================================

async function loadDocuments() {
    const documentList = document.getElementById("documentList");

    if (!documentList) return;

    documentList.innerHTML = "<p>Loading your documents...</p>";

    try {
        const response = await fetch("/documents");
        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not load documents.");
        }

        documentList.innerHTML = "";

        if (!data.documents || data.documents.length === 0) {
            documentList.textContent =
                "You have not uploaded any PDFs yet.";
            return;
        }

        data.documents.forEach(doc => {
            const card = document.createElement("div");
            card.className = "document-card";

            const details = document.createElement("div");
            details.className = "document-details";

            const name = document.createElement("strong");
            name.textContent = "📄 " + doc.filename;

            const meta = document.createElement("small");

            const date = doc.uploaded_at
                ? new Date(doc.uploaded_at).toLocaleString()
                : "Date unavailable";

            meta.textContent =
                `${doc.chunks} text sections · Uploaded ${date}`;

            const removeButton = document.createElement("button");
            removeButton.type = "button";
            removeButton.className = "delete-document-button";
            removeButton.textContent = "🗑️ Delete";

            removeButton.addEventListener("click", () => {
                deleteDocument(doc.id, doc.filename);
            });

            details.append(name, meta);
            card.append(details, removeButton);

            documentList.appendChild(card);
        });

    } catch (error) {
        documentList.textContent =
            "Could not load documents: " + error.message;
    }
}


// ==========================================
// DELETE UPLOADED DOCUMENT
// ==========================================

async function deleteDocument(documentId, filename) {
    if (!confirm(
        `Are you sure you want to delete "${filename}"?`
    )) {
        return;
    }

    try {
        const response = await fetch(
            `/documents/${encodeURIComponent(documentId)}`,
            { method: "DELETE" }
        );

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not delete PDF.");
        }

        await loadDocuments();

        const status = document.getElementById("uploadStatus");

        if (status) {
            status.textContent = `"${filename}" was deleted.`;
        }

    } catch (error) {
        alert("Delete failed: " + error.message);
    }
}


// ==========================================
// PDF UPLOAD
// ==========================================

async function uploadPDF() {
    const input = document.getElementById("pdfFile");
    const status = document.getElementById("uploadStatus");
    const documentList = document.getElementById("documentList");

    if (!input.files.length) {
        status.textContent = "Please select PDFs.";
        return;
    }

    const formData = new FormData();

    for (const file of input.files) {
        formData.append("files", file);
    }

    status.textContent = "Processing your documents...";

    try {
        const response = await fetch("/upload", {
            method: "POST",
            body: formData
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Upload failed.");
        }

        data.uploaded.forEach(file => {
            if (file.error) {
                const item = document.createElement("p");
                item.textContent =
                    `❌ ${file.filename}: ${file.error}`;
                documentList.appendChild(item);
            }
        });

        await loadDocuments();

        status.textContent = "Document processing completed!";
        input.value = "";

    } catch (error) {
        status.textContent = "Upload error: " + error.message;
    }
}


// ==========================================
// PDF QUESTION ANSWERING
// ==========================================

async function askAI() {
    const questionInput = document.getElementById("question");
    const chatBox = document.getElementById("chatBox");
    const status = document.getElementById("aiStatus");
    const askButton = document.getElementById("askButton");

    const question = questionInput.value.trim();

    if (!question) {
        status.textContent = "Enter a question.";
        return;
    }

    const userMessage = document.createElement("p");
    userMessage.className = "user-message";
    userMessage.textContent = "You: " + question;

    chatBox.appendChild(userMessage);
    questionInput.value = "";

    status.textContent = "Searching documents and generating answer...";
    askButton.disabled = true;

    try {
        const response = await fetch("/ask", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ question })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "AI request failed.");
        }

        if (!data.answer || !data.answer.trim()) {
            throw new Error("AI returned an empty answer.");
        }

        let sourceText = null;
        let sourceDetails = [];

        const showSources = shouldShowPDFSources(data.answer, data);

        if (showSources) {
            if (Array.isArray(data.source_details) && data.source_details.length > 0) {
                sourceDetails = data.source_details;
            } else if (data.sources && data.sources.length > 0) {
                sourceText = "Sources: " + data.sources.join(", ");
            }
        }

        addAIAnswer(chatBox, data.answer, sourceText, sourceDetails);
        status.textContent = "";

    } catch (error) {
        status.textContent = "Error: " + error.message;

    } finally {
        askButton.disabled = false;
        chatBox.scrollTop = chatBox.scrollHeight;
    }
}


// ==========================================
// YOUTUBE VIDEO PROCESSING
// ==========================================

let youtubeVideoLoaded = false;

async function loadYouTube() {
    const urlInput = document.getElementById("youtubeUrl");
    const status = document.getElementById("youtubeStatus");
    const info = document.getElementById("youtubeInfo");
    const loadButton = document.getElementById("loadYouTubeButton");
    const askButton = document.getElementById("youtubeAskButton");
    const chatBox = document.getElementById("youtubeChatBox");

    const url = urlInput.value.trim();

    if (!url) {
        status.textContent = "Please enter a YouTube video URL.";
        return;
    }

    youtubeVideoLoaded = false;
    askButton.disabled = true;

    info.textContent = "";
    chatBox.innerHTML = "";

    status.textContent = "Processing video transcript...";
    loadButton.disabled = true;

    try {
        const response = await fetch("/youtube/load", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ url })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not process YouTube video.");
        }

        youtubeVideoLoaded = true;
        askButton.disabled = false;

        status.textContent = "✅ Video processed successfully!";

        const videoId = document.createElement("p");
        videoId.textContent = "Video ID: " + data.video_id;

        const language = document.createElement("p");
        language.textContent =
            "Transcript language: " + (data.language || "Unknown");

        const chunks = document.createElement("p");
        chunks.textContent =
            "Transcript sections indexed: " + data.chunks;

        info.append(videoId, language, chunks);

    } catch (error) {
        youtubeVideoLoaded = false;
        status.textContent = "YouTube processing error: " + error.message;

    } finally {
        loadButton.disabled = false;
    }
}


// ==========================================
// YOUTUBE QUESTION ANSWERING
// ==========================================

async function askYouTube() {
    const questionInput = document.getElementById("youtubeQuestion");
    const chatBox = document.getElementById("youtubeChatBox");
    const status = document.getElementById("youtubeStatus");
    const askButton = document.getElementById("youtubeAskButton");

    const question = questionInput.value.trim();

    if (!youtubeVideoLoaded) {
        status.textContent = "Please process a YouTube video first.";
        return;
    }

    if (!question) {
        status.textContent = "Please enter a question.";
        return;
    }

    const userMessage = document.createElement("p");
    userMessage.className = "user-message";
    userMessage.textContent = "You: " + question;

    chatBox.appendChild(userMessage);
    questionInput.value = "";

    status.textContent = "AI is analysing the lecture...";
    askButton.disabled = true;

    try {
        const response = await fetch("/youtube/ask", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ question })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "YouTube AI request failed.");
        }

        if (!data.answer || !data.answer.trim()) {
            throw new Error("AI returned an empty answer.");
        }

        let sourceText = "Answer generated using the processed lecture.";

        if (data.sources && data.sources.length > 0) {
            sourceText = "Transcript sections used: " +
                data.sources.map(source =>
                    `Passage ${source.passage}`
                ).join(", ");
        }

        addAIAnswer(chatBox, data.answer, sourceText);
        status.textContent = "";

    } catch (error) {
        status.textContent = "YouTube AI error: " + error.message;

    } finally {
        askButton.disabled = false;
        chatBox.scrollTop = chatBox.scrollHeight;
    }
}


// ==========================================
// CLEAR PDF CHAT
// ==========================================

async function clearPDFChat() {
    const chatBox = document.getElementById("chatBox");
    const questionInput = document.getElementById("question");
    const status = document.getElementById("aiStatus");
    const clearButton = document.getElementById("clearPDFButton");

    if (!confirm("Clear your PDF conversation?")) return;

    clearButton.disabled = true;
    status.textContent = "Clearing conversation...";

    try {
        const response = await fetch("/clear/pdf", {
            method: "POST"
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not clear conversation.");
        }

        chatBox.innerHTML = "";
        questionInput.value = "";
        status.textContent = "PDF conversation cleared successfully!";

    } catch (error) {
        status.textContent = "Error: " + error.message;

    } finally {
        clearButton.disabled = false;
    }
}


// ==========================================
// CLEAR YOUTUBE CHAT
// ==========================================

async function clearYouTubeChat() {
    const chatBox = document.getElementById("youtubeChatBox");
    const questionInput = document.getElementById("youtubeQuestion");
    const status = document.getElementById("youtubeStatus");
    const clearButton = document.getElementById("clearYouTubeButton");

    if (!confirm("Clear your YouTube conversation?")) return;

    clearButton.disabled = true;
    status.textContent = "Clearing conversation...";

    try {
        const response = await fetch("/clear/youtube", {
            method: "POST"
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Could not clear conversation.");
        }

        chatBox.innerHTML = "";
        questionInput.value = "";
        status.textContent = "YouTube conversation cleared successfully!";

    } catch (error) {
        status.textContent = "Error: " + error.message;

    } finally {
        clearButton.disabled = false;
    }
}


// ==========================================
// INITIALIZE PAGE
// ==========================================

document.addEventListener("DOMContentLoaded", () => {
    restoreChatHistory("pdf", "chatBox", "aiStatus");
    restoreChatHistory("youtube", "youtubeChatBox", "youtubeStatus");
    loadDocuments();
});