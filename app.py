from flask import Flask, render_template, request, jsonify, session
from groq import Groq
from dotenv import load_dotenv

from rag import document_store
from youtube_handler import get_transcript
from youtube_store import youtube_store

import os
import re


# ==========================================
# ENVIRONMENT SETUP
# ==========================================

load_dotenv()

app = Flask(__name__)

app.secret_key = os.getenv("FLASK_SECRET_KEY")

if not app.secret_key:
    raise RuntimeError("FLASK_SECRET_KEY is missing from .env")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False,
    PERMANENT_SESSION_LIFETIME=3600
)

client = Groq(
    api_key=os.getenv("GROQ_API_KEY")
)

# Currently loaded YouTube video
active_youtube_video = None

# Maximum previous conversation turns
MAX_HISTORY = 8


# ==========================================
# CONVERSATION MEMORY HELPERS
# ==========================================

def get_history(key):
    """Retrieve conversation history from Flask session."""
    return session.get(key, [])


def save_history(key, history):
    """Save only the most recent conversation turns."""
    session[key] = history[-MAX_HISTORY:]
    session.modified = True


def build_history_messages(history):
    """Convert saved history into Groq chat messages."""

    messages = []

    for item in history:
        messages.append({
            "role": "user",
            "content": item["question"]
        })

        messages.append({
            "role": "assistant",
            "content": item["answer"]
        })

    return messages


def clear_history(key):
    """Clear a particular conversation history."""
    session.pop(key, None)
    session.modified = True


# ==========================================
# HOME PAGE
# ==========================================

@app.route("/")
def home():
    return render_template("index.html")


# ==========================================
# PDF UPLOAD
# ==========================================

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


# ==========================================
# PDF QUESTION ANSWERING
# ==========================================

@app.route("/ask", methods=["POST"])
def ask_ai():

    data = request.get_json() or {}

    question = data.get("question", "").strip()

    if not question:
        return jsonify({
            "error": "Please enter a question."
        }), 400

    history = get_history("pdf_history")

    # Retrieve relevant PDF passages.
    results = document_store.search(
        question,
        top_k=5
    )

    if not results:
        return jsonify({
            "error": "No relevant study material found."
        }), 400

    # Exercise number matching.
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
                    f"Exercise {exercise_number} "
                    "was not found in the retrieved passages."
                )
            }), 404

        results = exact_results[:2]

    context_parts = []

    for item in results:

        context_parts.append(
            f"""
DOCUMENT: {item['filename']}
PDF PAGE: {item['page']}

CONTENT:
{item['text'][:2500]}
"""
        )

    context = "\n\n".join(context_parts)

    prompt = f"""
You are an expert Database Management Systems tutor.

Answer the student's question using the supplied study material.

Instructions:
1. Explain concepts in simple language.
2. Solve exercises step by step.
3. Calculate candidate keys using attribute closures.
4. Explain normalization clearly.
5. Do not invent functional dependencies.
6. Clearly identify assumptions.
7. Include document filename and PDF page references.
8. Use previous conversation context when answering follow-up questions.
9. If the current question refers to an earlier answer, explain that topic using the relevant PDF content.

PREVIOUS CONVERSATION:

{build_history_messages(history)}

STUDY MATERIAL:

{context}

STUDENT QUESTION:

{question}

Provide a complete and accurate answer.
"""

    try:

        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert study tutor. "
                        "Give accurate explanations with clear steps. "
                        "Use Markdown formatting for headings, "
                        "lists, tables and code where appropriate."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.2,
            max_completion_tokens=3500
        )

        choice = completion.choices[0]
        answer = choice.message.content or ""

        if not answer.strip():

            return jsonify({
                "error": (
                    "Groq returned an empty answer. "
                    "Finish reason: "
                    + str(choice.finish_reason)
                )
            }), 502

        # Save conversation only after successful answer.
        history.append({
            "question": question,
            "answer": answer
        })

        save_history("pdf_history", history)

        source_details = []

        for item in results:

            source = {
                "filename": item["filename"],
                "page": item["page"]
            }

            if source not in source_details:
                source_details.append(source)

        return jsonify({
            "answer": answer,
            "sources": list(dict.fromkeys(
                item["filename"] for item in results
            )),
            "source_details": source_details,
            "history_count": len(history)
        })

    except Exception as error:

        print("PDF AI ERROR:", repr(error))

        return jsonify({
            "error": f"AI request failed: {str(error)}"
        }), 500


# ==========================================
# CLEAR PDF CONVERSATION
# ==========================================

@app.route("/clear/pdf", methods=["POST"])
def clear_pdf_chat():

    clear_history("pdf_history")

    return jsonify({
        "success": True,
        "message": "PDF conversation cleared."
    })


# ==========================================
# YOUTUBE VIDEO LOADING
# ==========================================

@app.route("/youtube/load", methods=["POST"])
def load_youtube():

    global active_youtube_video

    data = request.get_json() or {}

    url = data.get("url", "").strip()

    if not url:
        return jsonify({
            "error": "Please enter a YouTube URL."
        }), 400

    try:

        print("\nLoading YouTube transcript...")

        video = get_transcript(url)

        transcript = video["transcript"]
        video_id = video["video_id"]

        youtube_store.chunks.clear()
        youtube_store.index = None

        chunk_count = youtube_store.add_transcript(
            transcript,
            video_id
        )

        active_youtube_video = {
            "video_id": video_id,
            "language": video["language"],
            "language_code": video["language_code"],
            "generated": video["generated"],
            "chunks": chunk_count
        }

        # A new video starts a new YouTube conversation.
        clear_history("youtube_history")

        print("YouTube video loaded:", video_id)
        print("Transcript chunks:", chunk_count)

        return jsonify({
            "success": True,
            "message": "YouTube transcript loaded successfully!",
            "video_id": video_id,
            "language": video["language"],
            "generated": video["generated"],
            "chunks": chunk_count
        })

    except Exception as error:

        print("YOUTUBE LOAD ERROR:", repr(error))

        return jsonify({
            "error": str(error)
        }), 500


# ==========================================
# YOUTUBE QUESTION ANSWERING
# ==========================================

@app.route("/youtube/ask", methods=["POST"])
def ask_youtube():

    if active_youtube_video is None:

        return jsonify({
            "error": "Please load a YouTube video first."
        }), 400

    data = request.get_json() or {}

    question = data.get("question", "").strip()

    if not question:

        return jsonify({
            "error": "Please enter a question."
        }), 400

    history = get_history("youtube_history")

    try:

        results = youtube_store.search(
            question,
            top_k=3
        )

        if not results:

            return jsonify({
                "error": "No relevant lecture content found."
            }), 404

        context_parts = []

        for i, item in enumerate(results, start=1):

            context_parts.append(
                f"""
LECTURE PASSAGE {i}:

{item['text']}
"""
            )

        context = "\n\n".join(context_parts)

        prompt = f"""
You are an expert AI learning assistant.

The student is asking a question about a YouTube lecture.

The transcript may contain Hindi, English, or a mixture
of both languages.

Use the retrieved transcript passages to answer.

RULES:

1. Base your answer on the lecture transcript.
2. Explain concepts clearly and step by step.
3. You may answer in English if the student asks in English.
4. Preserve important technical terms.
5. Use examples and pseudocode when helpful.
6. Do not invent statements supposedly made by the lecturer.
7. If the transcript does not contain enough information,
   clearly say so.
8. You may use general knowledge to clarify a concept,
   but distinguish it from what the lecture explicitly says.
9. Use previous conversation context to understand follow-up questions.

YOUTUBE VIDEO ID:

{active_youtube_video['video_id']}

PREVIOUS CONVERSATION:

{build_history_messages(history)}

RETRIEVED LECTURE TRANSCRIPT:

{context}

STUDENT QUESTION:

{question}

Give a clear and useful educational answer.
"""

        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a helpful programming and "
                        "data structures tutor. "
                        "Use Markdown formatting for headings, "
                        "lists, tables and code."
                    )
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.3,
            max_completion_tokens=3500
        )

        choice = completion.choices[0]

        answer = choice.message.content or ""

        print("\n========== YOUTUBE AI DEBUG ==========")
        print("Question:", question)
        print("Video:", active_youtube_video["video_id"])
        print("Retrieved passages:", len(results))
        print("Finish reason:", choice.finish_reason)
        print("======================================\n")

        if not answer.strip():

            return jsonify({
                "error": (
                    "Groq returned an empty YouTube answer. "
                    "Finish reason: "
                    + str(choice.finish_reason)
                )
            }), 502

        # Save successful conversation.
        history.append({
            "question": question,
            "answer": answer
        })

        save_history("youtube_history", history)

        return jsonify({
            "answer": answer,
            "video_id": active_youtube_video["video_id"],
            "language": active_youtube_video["language"],
            "sources": [
                {
                    "video_id": item["video_id"],
                    "passage": i + 1
                }
                for i, item in enumerate(results)
            ],
            "history_count": len(history)
        })

    except Exception as error:

        print("YOUTUBE AI ERROR:", repr(error))

        return jsonify({
            "error": f"YouTube AI request failed: {str(error)}"
        }), 500


# ==========================================
# CLEAR YOUTUBE CONVERSATION
# ==========================================

@app.route("/clear/youtube", methods=["POST"])
def clear_youtube_chat():

    clear_history("youtube_history")

    return jsonify({
        "success": True,
        "message": "YouTube conversation cleared."
    })


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":

    app.run(
        debug=True,
        port=5000
    )
