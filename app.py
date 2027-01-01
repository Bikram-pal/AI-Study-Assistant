
from flask import Flask, render_template, request, jsonify
from groq import Groq
from dotenv import load_dotenv
from rag import document_store

import os

load_dotenv()

app = Flask(__name__)

client = Groq(
    api_key=os.getenv("GROQ_API_KEY")
)


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/upload", methods=["POST"])
def upload_file():

    files = request.files.getlist("files")

    if not files:
        return jsonify({
            "error": "Select at least one PDF."
        }), 400

    uploaded = []

    for file in files:

        if not file.filename:
            continue

        if not file.filename.lower().endswith(".pdf"):
            continue

        try:

            pdf_data = file.read()

            chunk_count = document_store.add_pdf(
                pdf_data,
                file.filename
            )

            uploaded.append({
                "filename": file.filename,
                "chunks": chunk_count
            })

        except Exception as error:

            uploaded.append({
                "filename": file.filename,
                "error": str(error)
            })

    return jsonify({
        "uploaded": uploaded
    })


@app.route("/ask", methods=["POST"])
def ask_ai():

    data = request.get_json() or {}

    question = data.get("question", "").strip()

    if not question:
        return jsonify({
            "error": "Please enter a question."
        }), 400

    results = document_store.search(
        question,
        top_k=3
    )

    if not results:
        return jsonify({
            "error": "Upload a readable PDF first."
        }), 400

    context = "\n\n".join(
      f"Source: {item['filename']}\n"
      f"{item['text'][:1800]}"
      for item in results
    )

    context = context[:6000]

    prompt = f"""
You are an expert AI Study Assistant.

Answer the student's question using the supplied
study material.

Rules:
1. Explain in simple language.
2. Give step-by-step solutions.
3. Include examples where useful.
4. Do not invent facts.
5. If information is missing, say so.
6. Mention which document supports the answer.

STUDY MATERIAL:
{context}

STUDENT QUESTION:
{question}
"""

    try:

        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a helpful academic tutor. "
                        "Use the provided context carefully."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.5,
            max_completion_tokens=1000
        )

        answer = completion.choices[0].message.content

        sources = list(dict.fromkeys(
            item["filename"] for item in results
        ))

        return jsonify({
            "answer": answer,
            "sources": sources
        })

    except Exception as error:

        return jsonify({
            "error": f"AI request failed: {str(error)}"
        }), 500


if __name__ == "__main__":
    app.run(
        debug=True,
        port=5000
    )
