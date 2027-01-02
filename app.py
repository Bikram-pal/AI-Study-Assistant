
import os
import re
from functools import wraps

from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    session,
    redirect,
    url_for
)

from dotenv import load_dotenv
from groq import Groq

from rag import create_document_store
from youtube_handler import get_transcript
from youtube_store import YouTubeStore
from auth_backend import auth_bp
from bson import ObjectId
from datetime import datetime, timezone
from mongodb_client import documents_collection

from chat_history import (
    get_history as mongo_get_history,
    save_history as mongo_save_history,
    clear_history as mongo_clear_history
)


# ==========================================
# CONFIGURATION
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

app.register_blueprint(auth_bp)

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

MAX_HISTORY = 8


# ==========================================
# PER-STUDENT MEMORY STORES
# ==========================================

student_pdf_stores = {}
student_youtube_stores = {}
student_youtube_videos = {}


def get_student_id():
    return session.get("user_id")


def get_pdf_store():
    user_id = get_student_id()

    if user_id not in student_pdf_stores:
        student_pdf_stores[user_id] = create_document_store()

    return student_pdf_stores[user_id]


def get_youtube_store():
    user_id = get_student_id()

    if user_id not in student_youtube_stores:
        student_youtube_stores[user_id] = YouTubeStore()

    return student_youtube_stores[user_id]


# ==========================================
# AUTHENTICATION PROTECTION
# ==========================================

def login_required(function):

    @wraps(function)
    def decorated_function(*args, **kwargs):

        if not get_student_id():
            if request.path.startswith("/api/") or request.is_json:
                return jsonify({
                    "error": "Please log in to continue."
                }), 401

            return redirect(url_for("login_page"))

        return function(*args, **kwargs)

    return decorated_function


@app.route("/login")
def login_page():

    if get_student_id():
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/register")
def register_page():

    if get_student_id():
        return redirect(url_for("dashboard"))

    return render_template("register.html")


@app.route("/dashboard")
@login_required
def dashboard():

    return render_template(
        "dashboard.html",
        full_name=session.get("full_name"),
        email=session.get("email")
    )


# ==========================================
# MONGODB-BACKED CONVERSATION MEMORY
# ==========================================

def get_history(key):
    return mongo_get_history(get_student_id(), key)


def save_history(key, history):
    # MongoDB stores only the newest question/answer pair.
    # The full history is loaded from MongoDB before each AI request.
    mongo_save_history(get_student_id(), key, history)


def build_history_messages(history):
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
    mongo_clear_history(get_student_id(), key)


@app.route("/history/<chat_type>", methods=["GET"])
@login_required
def load_chat_history(chat_type):
    history_keys = {
        "pdf": "pdf_history",
        "youtube": "youtube_history"
    }

    history_key = history_keys.get(chat_type)
    if not history_key:
        return jsonify({"error": "Unknown chat type."}), 400

    history = get_history(history_key)
    return jsonify({"history": history})


# ==========================================
# HOME PAGE
# ==========================================

@app.route("/")
@login_required
def home():
    return render_template("index.html")


# ==========================================
# PDF UPLOAD
# ==========================================

@app.route("/upload", methods=["POST"])
@login_required
def upload_file():

    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "Select at least one PDF."}), 400

    uploaded = []
    store = get_pdf_store()
    user_id = get_student_id()

    for file in files:
        if not file.filename:
            continue
        if not file.filename.lower().endswith(".pdf"):
            uploaded.append({"filename": file.filename, "error": "Only PDF files are accepted."})
            continue

        try:
            pdf_data = file.read()
            document = {
                "user_id": user_id,
                "filename": file.filename,
                "chunks": 0,
                "uploaded_at": datetime.now(timezone.utc)
            }
            result = documents_collection.insert_one(document)
            document_id = str(result.inserted_id)

            try:
                chunk_count = store.add_pdf(pdf_data, file.filename, document_id=document_id)
                documents_collection.update_one(
                    {"_id": result.inserted_id, "user_id": user_id},
                    {"$set": {"chunks": chunk_count}}
                )
            except Exception:
                documents_collection.delete_one({"_id": result.inserted_id, "user_id": user_id})
                raise

            uploaded.append({
                "id": document_id,
                "filename": file.filename,
                "chunks": chunk_count,
                "uploaded_at": document["uploaded_at"].isoformat()
            })
        except Exception as error:
            uploaded.append({"filename": file.filename, "error": str(error)})

    return jsonify({"uploaded": uploaded})


@app.route("/documents", methods=["GET"])
@login_required
def list_documents():
    records = documents_collection.find(
        {"user_id": get_student_id()}
    ).sort("uploaded_at", -1)

    documents = []
    for item in records:
        uploaded_at = item.get("uploaded_at")
        documents.append({
            "id": str(item["_id"]),
            "filename": item.get("filename", "Untitled PDF"),
            "chunks": item.get("chunks", 0),
            "uploaded_at": uploaded_at.isoformat() if uploaded_at else None
        })

    return jsonify({"documents": documents})


@app.route("/documents/<document_id>", methods=["DELETE"])
@login_required
def delete_document(document_id):
    if not ObjectId.is_valid(document_id):
        return jsonify({"error": "Invalid document ID."}), 400

    result = documents_collection.delete_one({
        "_id": ObjectId(document_id),
        "user_id": get_student_id()
    })
    if result.deleted_count == 0:
        return jsonify({"error": "Document not found."}), 404

    store = student_pdf_stores.get(get_student_id())
    if store:
        store.remove_pdf(document_id)

    return jsonify({"success": True, "message": "PDF removed from your list and active search index."})


# ==========================================
# PDF QUESTION ANSWERING
# ==========================================

@app.route("/ask", methods=["POST"])
@login_required
def ask_ai():

    data = request.get_json(silent=True) or {}
    question = data.get("question", "").strip()

    if not question:
        return jsonify({
            "error": "Please enter a question."
        }), 400

    store = get_pdf_store()

    results = store.search(
        question,
        top_k=5
    )

    if not results:
        return jsonify({
            "error": "No relevant study material found."
        }), 400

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

    context = "\n\n".join(
        f"""
DOCUMENT: {item['filename']}
PDF PAGE: {item['page']}

CONTENT:
{item['text'][:2500]}
"""
        for item in results
    )

    history = get_history("pdf_history")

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
8. Use previous conversation context for follow-up questions.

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
                        "Use Markdown formatting."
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
                "error": "Groq returned an empty answer."
            }), 502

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
            "error": "AI request failed. Please try again."
        }), 500


# ==========================================
# CLEAR PDF CHAT
# ==========================================

@app.route("/clear/pdf", methods=["POST"])
@login_required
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
@login_required
def load_youtube():

    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()

    if not url:
        return jsonify({
            "error": "Please enter a YouTube URL."
        }), 400

    try:

        video = get_transcript(url)

        store = get_youtube_store()

        chunk_count = store.add_transcript(
            video["transcript"],
            video["video_id"]
        )

        video_info = {
            "video_id": video["video_id"],
            "language": video["language"],
            "language_code": video["language_code"],
            "generated": video["generated"],
            "chunks": chunk_count
        }

        student_youtube_videos[get_student_id()] = video_info

        clear_history("youtube_history")

        return jsonify({
            "success": True,
            "message": "YouTube transcript loaded successfully!",
            "video_id": video["video_id"],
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
@login_required
def ask_youtube():

    video = student_youtube_videos.get(get_student_id())

    if video is None:
        return jsonify({
            "error": "Please load a YouTube video first."
        }), 400

    data = request.get_json(silent=True) or {}
    question = data.get("question", "").strip()

    if not question:
        return jsonify({
            "error": "Please enter a question."
        }), 400

    try:

        results = get_youtube_store().search(
            question,
            top_k=3
        )

        # Only use passages from the currently active video.
        results = [
            item for item in results
            if item["video_id"] == video["video_id"]
        ]

        if not results:
            return jsonify({
                "error": "No relevant lecture content found."
            }), 404

        context = "\n\n".join(
            f"LECTURE PASSAGE {i}:\n{item['text']}"
            for i, item in enumerate(results, start=1)
        )

        history = get_history("youtube_history")

        prompt = f"""
You are an expert AI learning assistant.

Use the retrieved YouTube transcript passages to answer.

Rules:
1. Base your answer on the lecture transcript.
2. Explain concepts clearly and step by step.
3. Preserve technical terms.
4. Use examples and pseudocode when helpful.
5. Do not invent statements supposedly made by the lecturer.
6. If the transcript does not contain enough information, say so.
7. Distinguish general knowledge from lecture content.
8. Use previous conversation context for follow-up questions.

VIDEO ID:
{video['video_id']}

PREVIOUS CONVERSATION:
{build_history_messages(history)}

LECTURE TRANSCRIPT:
{context}

STUDENT QUESTION:
{question}
"""

        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a helpful programming and "
                        "data structures tutor. Use Markdown."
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

        if not answer.strip():
            return jsonify({
                "error": "Groq returned an empty YouTube answer."
            }), 502

        history.append({
            "question": question,
            "answer": answer
        })

        save_history("youtube_history", history)

        return jsonify({
            "answer": answer,
            "video_id": video["video_id"],
            "language": video["language"],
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
            "error": "YouTube AI request failed. Please try again."
        }), 500


# ==========================================
# CLEAR YOUTUBE CHAT
# ==========================================

@app.route("/clear/youtube", methods=["POST"])
@login_required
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
