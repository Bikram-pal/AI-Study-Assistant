
from flask import Flask, render_template, request, jsonify
from groq import Groq
from dotenv import load_dotenv
from rag import document_store

import os
import re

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
        top_k=5
    )

    if not results:
        return jsonify({
            "error": "No relevant study material found."
        }), 400

    # Detect exercise number.
    exercise_match = re.search(
        r"\b(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
        question,
        re.IGNORECASE
    )

    if not exercise_match:
        exercise_match = re.search(
            r"\b(\d+\.\d+)\b",
            question
        )

    exercise_number = (
        exercise_match.group(1)
        if exercise_match else None
    )

    # For exercise questions, select chunks containing
    # an exercise heading, not merely a reference to it.
    if exercise_number:

        heading_pattern = re.compile(
            r"(?<!\d)"
            + re.escape(exercise_number)
            + r"\s*[.,]",
            re.IGNORECASE
        )

        exact_results = [
            item for item in results
            if heading_pattern.search(item["text"])
        ]

        if not exact_results:

            return jsonify({
                "error": (
                    f"The heading for Exercise {exercise_number} "
                    "was not found in the retrieved passages."
                )
            }), 404

        # Use only the exact exercise passage.
        results = exact_results[:2]

    # Build a compact context.
    context_parts = []

    for item in results:

        context_parts.append(
            f"""
DOCUMENT: {item['filename']}
PDF PAGE: {item['page']}

EXTRACTED TEXT:
{item['text'][:2500]}
"""
        )

    context = "\n\n".join(context_parts)

    prompt = f"""
You are an expert Database Management Systems tutor.

Answer the student's question using the supplied PDF text.

Instructions:
1. Read the complete supplied exercise carefully.
2. Solve the exact exercise asked.
3. Show the reasoning step by step.
4. Calculate candidate keys using attribute closures.
5. Explain 2NF and 3NF decomposition clearly.
6. Do not invent functional dependencies.
7. Distinguish assumptions from dependencies explicitly stated.
8. Do not say the exercise is missing when its statement is supplied.
9. Include the source document and PDF page in your answer.

STUDY MATERIAL:

{context}

STUDENT QUESTION:

{question}

Give a complete, clearly structured academic answer.
"""

    try:

        print("\n========== GROQ REQUEST ==========")
        print("Question:", question)
        print("Exercise:", exercise_number)
        print("Selected passages:", len(results))
        print("Context characters:", len(context))
        print("==================================\n")

        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a precise and helpful DBMS tutor. "
                        "Provide complete academic explanations."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.3,
            max_completion_tokens=3000
        )

        choice = completion.choices[0]
        answer = choice.message.content or ""

        print("\n========== GROQ RESPONSE DEBUG ==========")
        print("Finish reason:", choice.finish_reason)
        print("Response content:", repr(answer))
        print("=========================================\n")

        if not answer.strip():

            return jsonify({
                "error": (
                    "Groq returned an empty answer. "
                    "Finish reason: "
                    + str(choice.finish_reason)
                )
            }), 502

        source_details = []

        for item in results:

            source = {
                "filename": item["filename"],
                "page": item["page"]
            }

            if source not in source_details:
                source_details.append(source)

        sources = list(dict.fromkeys(
            item["filename"] for item in results
        ))

        return jsonify({
            "answer": answer,
            "sources": sources,
            "source_details": source_details
        })

    except Exception as error:

        print("GROQ ERROR:", repr(error))

        return jsonify({
            "error": f"AI request failed: {str(error)}"
        }), 500


if __name__ == "__main__":

    app.run(
        debug=True,
        port=5000
    )
