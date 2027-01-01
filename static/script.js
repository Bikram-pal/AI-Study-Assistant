
function showPage(pageId) {

    document.querySelectorAll(".page").forEach(page => {
        page.classList.remove("active");
    });

    const selectedPage = document.getElementById(pageId);

    if (selectedPage) {
        selectedPage.classList.add("active");
    }
}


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

    // Display the user's question.
    const userMessage = document.createElement("p");
    userMessage.className = "user-message";
    userMessage.textContent = "You: " + question;

    chatBox.appendChild(userMessage);

    questionInput.value = "";
    status.textContent = "Searching documents and generating answer...";

    if (askButton) {
        askButton.disabled = true;
    }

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

        // Check for empty AI responses.
        if (!data.answer || !data.answer.trim()) {
            throw new Error(
                "Groq returned an empty answer. Check the Flask terminal for details."
            );
        }

        // Create AI response.
        const answer = document.createElement("div");
        answer.className = "ai-message";

        const heading = document.createElement("b");
        heading.textContent = "🤖 AI Assistant";

        const content = document.createElement("p");
        content.textContent = data.answer;

        answer.append(heading, content);

        // Display detailed PDF sources.
        const sources = document.createElement("small");

        if (
            data.source_details &&
            data.source_details.length > 0
        ) {

            sources.textContent =
                "Sources: " +
                data.source_details.map(source =>
                    `${source.filename} (PDF page ${source.page})`
                ).join(", ");

        } else if (
            data.sources &&
            data.sources.length > 0
        ) {

            sources.textContent =
                "Sources: " + data.sources.join(", ");

        } else {

            sources.textContent = "No source references available.";

        }

        answer.appendChild(sources);

        chatBox.appendChild(answer);

        status.textContent = "";

    } catch (error) {

        status.textContent = "Error: " + error.message;

    } finally {

        if (askButton) {
            askButton.disabled = false;
        }

        chatBox.scrollTop = chatBox.scrollHeight;

    }
}
