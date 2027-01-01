
function showPage(pageId) {

    document.querySelectorAll(".page").forEach(page => {
        page.classList.remove("active");
    });

    document.getElementById(pageId).classList.add("active");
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
            throw new Error(data.error);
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

        status.textContent = error.message;

    }
}

async function askAI() {

    const questionInput = document.getElementById("question");
    const chatBox = document.getElementById("chatBox");
    const status = document.getElementById("aiStatus");

    const question = questionInput.value.trim();

    if (!question) {
        status.textContent = "Enter a question.";
        return;
    }

    const userMessage = document.createElement("p");
    userMessage.textContent = "You: " + question;
    chatBox.appendChild(userMessage);

    questionInput.value = "";
    status.textContent = "Searching your documents and asking AI...";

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
            throw new Error(data.error);
        }

        const answer = document.createElement("div");
        answer.className = "ai-message";

        const heading = document.createElement("b");
        heading.textContent = "AI Assistant";

        const content = document.createElement("p");
        content.textContent = data.answer;

        const sources = document.createElement("small");
        sources.textContent =
            "Sources: " + data.sources.join(", ");

        answer.append(heading, content, sources);
        chatBox.appendChild(answer);

        status.textContent = "";

    } catch (error) {

        status.textContent = error.message;

    }
}