// ==========================================
// MARKDOWN RENDERING
// Used by BOTH PDF and YouTube AI answers
// ==========================================

function renderMarkdown(text) {

    if (typeof marked === "undefined" ||
        typeof DOMPurify === "undefined") {

        return null;
    }

    const html = marked.parse(text);

    return DOMPurify.sanitize(html);
}


function addAIAnswer(chatBox, answerText, sourceText) {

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

    if (sourceText) {

        const sources = document.createElement("small");
        sources.className = "answer-sources";
        sources.textContent = sourceText;

        answer.appendChild(sources);
    }

    chatBox.appendChild(answer);

    chatBox.scrollTop = chatBox.scrollHeight;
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

            const item = document.createElement("p");

            item.textContent = file.error
                ? `❌ ${file.filename}: ${file.error}`
                : `✅ ${file.filename} (${file.chunks} chunks)`;

            documentList.appendChild(item);

        });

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

    status.textContent =
        "Searching documents and generating answer...";

    askButton.disabled = true;

    try {

        const response = await fetch("/ask", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                question: question
            })

        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "AI request failed.");
        }

        if (!data.answer || !data.answer.trim()) {
            throw new Error(
                "Groq returned an empty answer. Check the Flask terminal."
            );
        }

        let sourceText = "No source references available.";

        if (
            data.source_details &&
            data.source_details.length > 0
        ) {

            sourceText = "Sources: " +
                data.source_details.map(source =>
                    `${source.filename} (PDF page ${source.page})`
                ).join(", ");

        } else if (
            data.sources &&
            data.sources.length > 0
        ) {

            sourceText = "Sources: " + data.sources.join(", ");

        }

        addAIAnswer(chatBox, data.answer, sourceText);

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

    status.textContent =
        "Processing video transcript. This may take a moment...";

    loadButton.disabled = true;

    try {

        const response = await fetch("/youtube/load", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                url: url
            })

        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.error || "Could not process YouTube video."
            );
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

        status.textContent =
            "YouTube processing error: " + error.message;

    } finally {

        loadButton.disabled = false;

    }
}


// ==========================================
// YOUTUBE QUESTION ANSWERING
// ==========================================

async function askYouTube() {

    const questionInput =
        document.getElementById("youtubeQuestion");

    const chatBox =
        document.getElementById("youtubeChatBox");

    const status =
        document.getElementById("youtubeStatus");

    const askButton =
        document.getElementById("youtubeAskButton");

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

    status.textContent =
        "AI is analysing the lecture and preparing your answer...";

    askButton.disabled = true;

    try {

        const response = await fetch("/youtube/ask", {

            method: "POST",

            headers: {
                "Content-Type": "application/json"
            },

            body: JSON.stringify({
                question: question
            })

        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.error || "YouTube AI request failed."
            );
        }

        if (!data.answer || !data.answer.trim()) {
            throw new Error(
                "AI returned an empty answer. Check the Flask terminal."
            );
        }

        // Correctly display the source passage objects.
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

        status.textContent =
            "YouTube AI error: " + error.message;

    } finally {

        askButton.disabled = false;

        chatBox.scrollTop = chatBox.scrollHeight;

    }
}


// ==========================================
// CLEAR PDF CONVERSATION
// ==========================================

async function clearPDFChat() {

    const chatBox = document.getElementById("chatBox");
    const questionInput = document.getElementById("question");
    const status = document.getElementById("aiStatus");
    const clearButton = document.getElementById("clearPDFButton");

    if (!confirm("Are you sure you want to clear your PDF conversation?")) {
        return;
    }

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
// CLEAR YOUTUBE CONVERSATION
// ==========================================

async function clearYouTubeChat() {

    const chatBox = document.getElementById("youtubeChatBox");
    const questionInput = document.getElementById("youtubeQuestion");
    const status = document.getElementById("youtubeStatus");
    const clearButton = document.getElementById("clearYouTubeButton");

    if (!confirm("Are you sure you want to clear your YouTube conversation?")) {
        return;
    }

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
