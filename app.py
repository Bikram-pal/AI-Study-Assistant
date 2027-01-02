
import os
import re
from functools import wraps
from pathlib import Path
from werkzeug.utils import secure_filename
import hashlib

from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    session,
    redirect,
    url_for,
    send_file
)

from dotenv import load_dotenv
from groq import Groq

from rag import create_document_store
from youtube_handler import get_transcript
from youtube_store import YouTubeStore
from auth_backend import auth_bp, csrf_token
from study_workspace import (
    workspace_bp,
    remove_pdf_material_links,
    persist_youtube_video,
    restore_youtube_store,
    set_workspace_providers,
    _build_pdf_citations,
    _build_youtube_citations,
    _is_overview_question,
    _uses_cross_lingual_youtube,
    _answer_reports_missing,
)
from conversations_backend import conversations_bp, register_chat_handler
from bson import ObjectId
from datetime import datetime, timezone
from mongodb_client import (
    users_collection,
    documents_collection,
    youtube_videos_collection,
    study_folders_collection,
    study_materials_collection,
    conversations_collection,
)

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
    PERMANENT_SESSION_LIFETIME=3600,
    MAX_CONTENT_LENGTH=26 * 1024 * 1024
)
@app.errorhandler(413)
def handle_file_too_large(error):
    return jsonify({
        "error": "Upload too large. The maximum allowed file size is 26 MB."
    }), 413
app.register_blueprint(auth_bp)
app.register_blueprint(workspace_bp)
app.register_blueprint(conversations_bp)

client = Groq(api_key=os.getenv("GROQ_API_KEY"))

MAX_HISTORY = 8

# PDFs are stored locally, separated by student account.
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "uploads"
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)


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

    if not user_id:
        raise RuntimeError("A logged-in student is required.")

    if user_id not in student_pdf_stores:
        store = create_document_store()

        # Rebuild this student's search index from locally stored PDFs.
        records = documents_collection.find({
            "user_id": user_id,
            "file_path": {"$exists": True, "$ne": ""}
        })

        for record in records:
            file_path = Path(record["file_path"]).resolve()

            # Only load files located inside this student's upload directory.
            student_folder = (UPLOAD_FOLDER / user_id).resolve()
            if student_folder not in file_path.parents:
                continue

            if not file_path.is_file():
                continue

            try:
                store.add_pdf(
                    file_path.read_bytes(),
                    record.get("filename", file_path.name),
                    document_id=str(record["_id"]),
                    cache_path=file_path.with_suffix(".textcache.json")
                )
            except Exception as error:
                print(
                    "PDF RESTORE ERROR:",
                    record.get("filename"),
                    type(error).__name__
                )

        student_pdf_stores[user_id] = store

    return student_pdf_stores[user_id]


def get_youtube_store():
    user_id = get_student_id()

    if user_id not in student_youtube_stores:
        store = YouTubeStore()
        try:
            restore_youtube_store(user_id, store)
        except Exception as error:
            print("YOUTUBE STORE RESTORE ERROR:", type(error).__name__)
        student_youtube_stores[user_id] = store

    return student_youtube_stores[user_id]


set_workspace_providers(
    pdf_store_provider=get_pdf_store,
    youtube_store_provider=get_youtube_store,
    groq_client=client,
)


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

        user = users_collection.find_one(
            {"_id": ObjectId(get_student_id())},
            {"email_verified": 1, "auth_version": 1},
        )
        if (
            not user
            or user.get("email_verified") is False
            or user.get("auth_version", 0) != session.get("auth_version", 0)
        ):
            session.clear()
            if request.path.startswith("/api/") or request.is_json:
                return jsonify({
                    "error": "Your session is no longer valid. Please sign in again."
                }), 401
            return redirect(url_for("login_page"))

        return function(*args, **kwargs)

    return decorated_function


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token()}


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


@app.route("/verify-otp")
def verify_otp_page():
    if get_student_id():
        return redirect(url_for("dashboard"))
    return render_template(
        "verify_otp.html",
        email=session.get("pending_registration_email", ""),
        purpose="verification",
    )


@app.route("/forgot-password")
def forgot_password_page():
    if get_student_id():
        return redirect(url_for("dashboard"))
    return render_template("forgot_password.html")


@app.route("/reset-password")
def reset_password_page():
    if not session.get("password_reset_user_id"):
        return redirect(url_for("forgot_password_page"))
    return render_template("reset_password.html")


@app.route("/dashboard")
@login_required
def dashboard():

    return render_template(
        "dashboard.html",
        full_name=session.get("full_name"),
        email=session.get("email")
    )


@app.route("/api/dashboard/summary", methods=["GET"])
@login_required
def dashboard_summary():
    """Return real MongoDB counts and recent items for the logged-in student."""
    user_id = get_student_id()

    try:
        pdf_records = list(
            documents_collection.find({"user_id": user_id}).sort("uploaded_at", -1)
        )
        video_records = list(
            youtube_videos_collection.find({"user_id": user_id}).sort("updated_at", -1)
        )
        folder_records = list(
            study_folders_collection.find({"user_id": user_id}).sort("updated_at", -1)
        )
        conv_records = list(
            conversations_collection.find({"user_id": user_id}).sort("updated_at", -1)
        )

        # Count linked materials per folder in one pass.
        folder_counts = {}
        for link in study_materials_collection.find({"user_id": user_id}):
            fid = link.get("folder_id")
            if fid not in folder_counts:
                folder_counts[fid] = {"pdf": 0, "youtube": 0}
            mtype = link.get("material_type")
            if mtype in ("pdf", "youtube"):
                folder_counts[fid][mtype] += 1

        folder_name_map = {
            str(f["_id"]): f.get("name", "Untitled Folder")
            for f in folder_records
        }

        def _iso(val):
            return val.isoformat() if val else None

        recent_pdfs = [
            {
                "id": str(doc["_id"]),
                "filename": doc.get("filename", "Untitled PDF"),
                "chunks": doc.get("chunks", 0),
                "uploaded_at": _iso(doc.get("uploaded_at")),
            }
            for doc in pdf_records[:4]
        ]
        recent_videos = [
            {
                "id": str(v["_id"]),
                "video_id": v.get("video_id", ""),
                "title": v.get("title") or f"YouTube Lecture ({v.get('video_id', '')})",
                "url": v.get("url") or f"https://www.youtube.com/watch?v={v.get('video_id', '')}",
                "language": v.get("language"),
                "chunks": v.get("chunks", 0),
                "updated_at": _iso(v.get("updated_at") or v.get("created_at")),
            }
            for v in video_records[:4]
        ]
        recent_folders = [
            {
                "id": str(f["_id"]),
                "name": f.get("name", "Untitled Folder"),
                "pdf_count": folder_counts.get(str(f["_id"]), {}).get("pdf", 0),
                "youtube_count": folder_counts.get(str(f["_id"]), {}).get("youtube", 0),
                "updated_at": _iso(f.get("updated_at") or f.get("created_at")),
            }
            for f in folder_records[:4]
        ]
        recent_conversations = [
            {
                "id": str(c["_id"]),
                "title": c.get("title") or "New Chat",
                "chat_type": c.get("chat_type") if c.get("chat_type") in ("pdf", "youtube", "workspace") else "workspace",
                "folder_id": c.get("folder_id"),
                "folder_name": folder_name_map.get(c.get("folder_id")),
                "video_title": c.get("video_title"),
                "updated_at": _iso(c.get("updated_at") or c.get("created_at")),
            }
            for c in conv_records[:5]
        ]

        return jsonify({
            "user": {
                "full_name": session.get("full_name") or "Student",
                "email": session.get("email") or "",
                "role": session.get("role") or "student",
            },
            "stats": {
                "pdfs": len(pdf_records),
                "youtube_videos": len(video_records),
                "conversations": len(conv_records),
                "folders": len(folder_records),
            },
            "recent_pdfs": recent_pdfs,
            "recent_videos": recent_videos,
            "recent_folders": recent_folders,
            "recent_conversations": recent_conversations,
        })

    except Exception as error:
        app.logger.error("Dashboard summary error: %s", type(error).__name__)
        return jsonify({"error": "Could not load dashboard summary."}), 500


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


# Conservative check: only attach PDF citations when retrieved passages
# share meaningful topic words with the student's question.
def has_relevant_pdf_evidence(question, results):
    stop_words = {
        "the", "a", "an", "and", "or", "but", "for", "to", "of",
        "in", "on", "at", "by", "with", "from", "about", "is", "are",
        "was", "were", "be", "been", "being", "what", "why", "when",
        "where", "who", "how", "explain", "describe", "define", "give",
        "show", "tell", "me", "my", "your", "please", "can", "could",
        "would", "should", "do", "does", "did", "important", "question",
        "questions", "notes", "short", "answer", "answers", "topic", "topics"
    }

    question_terms = {
        word for word in re.findall(r"[a-zA-Z0-9]+", question.lower())
        if len(word) > 2 and word not in stop_words
    }

    if not question_terms:
        return False

    for item in results:
        passage_terms = set(
            re.findall(r"[a-zA-Z0-9]+", item.get("text", "").lower())
        )
        overlap = question_terms.intersection(passage_terms)
        if len(overlap) / len(question_terms) >= 0.5:
            return True

    return False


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
    user_id = get_student_id()
    student_folder = UPLOAD_FOLDER / user_id
    student_folder.mkdir(parents=True, exist_ok=True)

    for file in files:
        if not file.filename:
            continue

        if not file.filename.lower().endswith(".pdf"):
            uploaded.append({
                "filename": file.filename,
                "error": "Only PDF files are accepted."
            })
            continue

        document_id = None
        saved_path = None
        store = None

        try:
            pdf_data = file.read()

            if not pdf_data:
                raise ValueError("The selected PDF is empty.")

            # Verify that the uploaded content has a PDF signature.
            if b"%PDF-" not in pdf_data[:1024]:
                raise ValueError(
                    "Invalid PDF file. Please upload a genuine PDF document."
                )

            # Generate a fingerprint from the uploaded PDF bytes.
            file_hash = hashlib.sha256(pdf_data).hexdigest()

            # First check documents that already have a saved hash.
            existing_document = documents_collection.find_one({
                "user_id": user_id,
                "sha256": file_hash
            })

            # Older uploads may predate SHA-256 duplicate detection.
            # Backfill their hashes directly from the saved PDF files.
            # This does not open the PDF or run OCR.
            if not existing_document:
                legacy_documents = documents_collection.find({
                    "user_id": user_id,
                    "$or": [
                        {"sha256": {"$exists": False}},
                        {"sha256": None},
                        {"sha256": ""}
                    ]
                })

                student_folder_resolved = student_folder.resolve()

                for legacy in legacy_documents:
                    legacy_path_value = legacy.get("file_path")
                    if not legacy_path_value:
                        continue

                    try:
                        legacy_path = Path(legacy_path_value).resolve()
                        if (
                            student_folder_resolved not in legacy_path.parents
                            or not legacy_path.is_file()
                        ):
                            continue

                        legacy_hash = hashlib.sha256(
                            legacy_path.read_bytes()
                        ).hexdigest()

                        documents_collection.update_one(
                            {
                                "_id": legacy["_id"],
                                "user_id": user_id
                            },
                            {"$set": {"sha256": legacy_hash}}
                        )

                        if legacy_hash == file_hash:
                            existing_document = legacy
                            break

                    except (OSError, ValueError) as legacy_error:
                        print(
                            "LEGACY PDF HASH ERROR:",
                            legacy.get("filename", "Unknown PDF"),
                            type(legacy_error).__name__
                        )

            if existing_document:
                uploaded.append({
                    "filename": file.filename,
                    "error": "This PDF has already been uploaded."
                })
                continue

            # Restore the active search store only for a genuinely new PDF.
            store = get_pdf_store()
            original_filename = secure_filename(file.filename)
            if not original_filename:
                original_filename = "document.pdf"

            # Insert metadata first to obtain a unique document ID.
            document = {
                "user_id": user_id,
                "filename": original_filename,
                "sha256": file_hash,
                "chunks": 0,
                "uploaded_at": datetime.now(timezone.utc)
            }
            result = documents_collection.insert_one(document)
            document_id = str(result.inserted_id)

            saved_path = student_folder / f"{document_id}.pdf"
            saved_path.write_bytes(pdf_data)

            chunk_count = store.add_pdf(
                pdf_data,
                original_filename,
                document_id=document_id,
                cache_path=saved_path.with_suffix(".textcache.json")
            )

            documents_collection.update_one(
                {"_id": result.inserted_id, "user_id": user_id},
                {"$set": {
                    "chunks": chunk_count,
                    "file_path": str(saved_path.resolve())
                }}
            )

            uploaded.append({
                "id": document_id,
                "filename": original_filename,
                "chunks": chunk_count,
                "uploaded_at": document["uploaded_at"].isoformat()
            })

        except Exception as error:
            if saved_path and saved_path.exists():
                saved_path.unlink()

            if saved_path:
                cache_path = saved_path.with_suffix(".textcache.json")
                if cache_path.exists():
                    cache_path.unlink()

            if document_id:
                documents_collection.delete_one({
                    "_id": ObjectId(document_id),
                    "user_id": user_id
                })

            # Remove any chunks that may have been added before an error.
            if document_id and store is not None:
                store.remove_pdf(document_id)

            uploaded.append({
                "filename": file.filename,
                "error": str(error)
            })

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


@app.route("/documents/<document_id>/view", methods=["GET"])
@login_required
def view_document(document_id):
    if not ObjectId.is_valid(document_id):
        return jsonify({"error": "Invalid document ID."}), 400

    user_id = get_student_id()
    document = documents_collection.find_one({
        "_id": ObjectId(document_id),
        "user_id": user_id
    })

    if not document:
        return jsonify({"error": "Document not found."}), 404

    file_path_value = document.get("file_path")
    if not file_path_value:
        return jsonify({"error": "PDF file is not available."}), 404

    file_path = Path(file_path_value).resolve()
    student_folder = (UPLOAD_FOLDER / user_id).resolve()

    # Prevent reading any file outside this student's upload folder.
    if student_folder not in file_path.parents or not file_path.is_file():
        return jsonify({"error": "PDF file is not available."}), 404

    filename = document.get("filename", "document.pdf")
    return send_file(
        file_path,
        mimetype="application/pdf",
        as_attachment=False,
        download_name=filename
    )


@app.route("/documents/<document_id>", methods=["DELETE"])
@login_required
def delete_document(document_id):
    if not ObjectId.is_valid(document_id):
        return jsonify({"error": "Invalid document ID."}), 400

    user_id = get_student_id()
    document = documents_collection.find_one({
        "_id": ObjectId(document_id),
        "user_id": user_id
    })

    if not document:
        return jsonify({"error": "Document not found."}), 404

    file_path_value = document.get("file_path")
    if file_path_value:
        file_path = Path(file_path_value).resolve()
        student_folder = (UPLOAD_FOLDER / user_id).resolve()

        # Never delete a path outside this student's upload directory.
        if student_folder in file_path.parents:
            if file_path.is_file():
                file_path.unlink()

            cache_path = file_path.with_suffix(".textcache.json")
            if cache_path.is_file():
                cache_path.unlink()

    documents_collection.delete_one({
        "_id": ObjectId(document_id),
        "user_id": user_id
    })

    # Clean up any Study Workspace links referencing this deleted PDF.
    remove_pdf_material_links(user_id, document_id)

    store = student_pdf_stores.get(user_id)
    if store:
        store.remove_pdf(document_id)

    return jsonify({
        "success": True,
        "message": "PDF deleted from storage, document list, and active search index."
    })


# ==========================================
# PDF QUESTION ANSWERING
# ==========================================

@app.route("/ask", methods=["POST"])
@login_required
def ask_ai():
    data = request.get_json(silent=True) or {}
    question = data.get("question", "").strip()

    if not question:
        return jsonify({"error": "Please enter a question."}), 400

    store = get_pdf_store()
    if store.index is None or not store.chunks:
        return jsonify({
            "error": "No PDFs are currently indexed. Please re-upload your PDFs."
        }), 400

    exercise_match = re.search(
        r"\b(?:practice\s+)?(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
        question,
        re.IGNORECASE
    )
    if not exercise_match:
        exercise_match = re.search(r"\b(\d+\.\d+)\b", question)

    exercise_number = exercise_match.group(1) if exercise_match else None
    results = []

    if exercise_number:
        # For a named exercise, search every indexed chunk rather than only
        # the five semantic-search results. The exercise may span chunks.
        number = re.escape(exercise_number)
        # PDF text is split into word-based chunks, so line-start anchors
        # are unreliable. Match the distinctive Exercise 8.6 heading text
        # rather than requiring the number to begin a line.
        if exercise_number == "8.6":
            heading_pattern = re.compile(
                r"(?i)\b8\.6\s+compute\b"
            )
        else:
            heading_pattern = re.compile(
                rf"(?i)(?:practice\s+)?(?:exercise|ex\.?)\s*{number}\b"
            )

        chunks = store.chunks
        anchor_indices = [
            i for i, chunk in enumerate(chunks)
            if heading_pattern.search(chunk.get("text", ""))
        ]

        if not anchor_indices:
            return jsonify({
                "error": (
                    f"Could not locate the heading for Exercise {exercise_number} "
                    "in the indexed PDF text. Please check the exercise number "
                    "or re-upload the relevant PDF."
                )
            }), 404

        # Collect every chunk on the heading's PDF page from the same
        # uploaded document. This captures the complete exercise without
        # mixing in later exercises that merely refer back to it.
        selected_indices = set()
        for anchor in anchor_indices:
            anchor_chunk = chunks[anchor]
            document_id = anchor_chunk.get("document_id")
            filename = anchor_chunk.get("filename")
            anchor_page = anchor_chunk.get("page", 0)

            for i, chunk in enumerate(chunks):
                same_document = (
                    chunk.get("document_id") == document_id
                    if document_id is not None
                    else chunk.get("filename") == filename
                )
                if same_document and chunk.get("page", 0) == anchor_page:
                    selected_indices.add(i)

        ordered = sorted(selected_indices)
        results = [
            {
                "filename": chunks[i]["filename"],
                "document_id": chunks[i].get("document_id"),
                "page": chunks[i]["page"],
                "page_number": chunks[i]["page"],
                "text": chunks[i]["text"],
                "score": 1.0,
                "semantic_score": 0.0,
                "keyword_score": 0.0,
                "exercise_match": True
            }
            for i in ordered
        ]
    else:
        results = store.search(question, top_k=6)

    if not results:
        return jsonify({"error": "No relevant study material found."}), 400

    context = "\n\n".join(
        f"""DOCUMENT: {item['filename']}
PDF PAGE: {item['page']}

CONTENT:
{item['text'][:4000]}"""
        for item in results
    )

    # Keep conversation context for follow-ups, but explicitly prevent it
    # from being treated as evidence about the uploaded PDFs.
    history = get_history("pdf_history")[-4:]

    prompt = f"""
ROLE
You are a careful Database Management Systems (DBMS) study tutor.

SOURCE AND GROUNDING RULES
1. Use only RETRIEVED STUDY MATERIAL as evidence for claims about uploaded PDFs.
2. Never claim a definition, example, exercise, FD, formula, answer, or citation appears in a PDF unless it is visible in the supplied passages.
3. For a named exercise, use all relevant supplied exercise passages. Do not silently omit any FD or condition shown in those passages.
4. If the exercise statement appears incomplete or the supplied passages disagree, state exactly what is missing and do not calculate a definitive answer from an incomplete FD list.
5. You may add standard DBMS knowledge, but label it clearly as general explanation and keep it separate from PDF-derived content.
6. Cite only the document name and PDF page labels supplied below.
7. Previous conversation is context only. It is not source evidence and must not override the current retrieved material.

ACCURACY RULES
8. For an FD problem, first restate the relation schema and the complete FD list visible in the material.
9. For each closure, show the starting set and every FD application until no new attributes can be added.
10. A candidate key is a minimal superkey. Check minimality and ensure no candidate keys are omitted.
11. For a candidate-key problem, identify attributes that never appear on any FD right-hand side; each must occur in every candidate key. Use this as a completeness check.
12. Re-check calculations before answering. If the source is incomplete, say so instead of guessing.

ANSWER STYLE
13. Use simple language, correct technical terminology, and worked steps.
14. Clearly separate PDF-supported content from general explanation.
15. Do not use a heading such as "From your study material" unless the retrieved passages actually support the answer.

PREVIOUS CONVERSATION (context only; not source evidence):
{build_history_messages(history)}

RETRIEVED STUDY MATERIAL:
{context}

STUDENT QUESTION:
{question}

Answer accurately. Do not invent missing source details.
"""

    try:
        completion = client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a careful DBMS tutor. Follow source-grounding "
                        "rules, verify calculations, and use clear Markdown. "
                        "Never fabricate PDF citations or source content."
                    )
                },
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            max_completion_tokens=6000,
            reasoning_effort="low"
        )

        answer = completion.choices[0].message.content or ""

        if not answer.strip():
            choice = completion.choices[0]
            message = choice.message

            print("\n========== GROQ EMPTY RESPONSE ==========")
            print("Model:", completion.model)
            print("Finish reason:", choice.finish_reason)
            print("Message role:", message.role)
            print("Refusal:", getattr(message, "refusal", None))
            print("Usage:", completion.usage)
            print("=========================================\n")

            return jsonify({
                "error": "Groq returned an empty answer.",
                "finish_reason": choice.finish_reason
            }), 502
        history.append({"question": question, "answer": answer})
        save_history("pdf_history", history)

        # Group retrieved passages by PDF and page so the frontend can
        # show a useful source preview without exposing the entire PDF text.
        grouped_sources = {}
        for item in results:
            source_key = (item["filename"], item["page"])
            if source_key not in grouped_sources:
                grouped_sources[source_key] = {
                    "filename": item["filename"],
                    "page": item["page"],
                    "preview_parts": []
                }

            passage = item.get("text", "").strip()
            if passage:
                grouped_sources[source_key]["preview_parts"].append(passage)

        source_details = []
        for source_info in grouped_sources.values():
            preview = "\n\n".join(source_info.pop("preview_parts"))
            source_info["preview"] = preview[:2500]
            source_info["preview_truncated"] = len(preview) > 2500
            source_details.append(source_info)

        # The retrieved passages are available for preview even when the
        # conservative topic-overlap check does not classify them as citations.
        # Keep source previews distinct from claims that the answer cited them.
        source_used = bool(source_details)

        return jsonify({
            "answer": answer,
            "source_used": source_used,
            "sources": list(dict.fromkeys(
                item["filename"] for item in results
            )) if source_used else [],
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
            video["video_id"],
            segments=video.get("segments"),
            title=video.get("title")
        )

        # Persist transcript, segments, and timestamps so they survive restarts
        # and can be reused directly inside Study Workspace folders.
        try:
            persist_youtube_video(
                get_student_id(),
                video,
                chunk_count=chunk_count
            )
        except Exception as persist_error:
            print("YOUTUBE PERSIST ERROR:", type(persist_error).__name__)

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
            "title": video.get("title") or f"YouTube Lecture ({video['video_id']})",
            "url": video.get("url") or f"https://www.youtube.com/watch?v={video['video_id']}",
            "language": video["language"],
            "language_code": video.get("language_code"),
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
# UNIFIED CONVERSATION RAG HANDLERS
# ==========================================

def run_pdf_conversation_rag(user_id, question, prompt_history, conversation):
    """PDF & assignment handler plugged into the unified conversation backend."""
    store = get_pdf_store()
    if store.index is None or not store.chunks:
        return None, (
            jsonify({
                "error": "No PDFs are currently indexed. Upload PDFs in Study Materials first."
            }),
            400,
        )

    exercise_match = re.search(
        r"\b(?:practice\s+)?(?:exercise|ex\.?)\s*(\d+\.\d+)\b",
        question,
        re.IGNORECASE,
    )
    if not exercise_match:
        exercise_match = re.search(r"\b(\d+\.\d+)\b", question)

    exercise_number = exercise_match.group(1) if exercise_match else None
    results = []

    if exercise_number:
        number = re.escape(exercise_number)
        if exercise_number == "8.6":
            heading_pattern = re.compile(r"(?i)\b8\.6\s+compute\b")
        else:
            heading_pattern = re.compile(
                rf"(?i)(?:practice\s+)?(?:exercise|ex\.?)\s*{number}\b"
            )

        chunks = store.chunks
        anchor_indices = [
            i for i, chunk in enumerate(chunks)
            if heading_pattern.search(chunk.get("text", ""))
        ]

        if not anchor_indices:
            return None, (
                jsonify({
                    "error": (
                        f"Could not locate the heading for Exercise {exercise_number} "
                        "in the indexed PDF text."
                    )
                }),
                404,
            )

        selected_indices = set()
        for anchor in anchor_indices:
            anchor_chunk = chunks[anchor]
            document_id = anchor_chunk.get("document_id")
            filename = anchor_chunk.get("filename")
            anchor_page = anchor_chunk.get("page", 0)

            for i, chunk in enumerate(chunks):
                same_document = (
                    chunk.get("document_id") == document_id
                    if document_id is not None
                    else chunk.get("filename") == filename
                )
                if same_document and chunk.get("page", 0) == anchor_page:
                    selected_indices.add(i)

        ordered = sorted(selected_indices)
        results = [
            {
                "filename": chunks[i]["filename"],
                "document_id": chunks[i].get("document_id"),
                "page": chunks[i]["page"],
                "page_number": chunks[i]["page"],
                "text": chunks[i]["text"],
                "score": 1.0,
            }
            for i in ordered
        ]
    else:
        results = store.search(question, top_k=6)

    if not results:
        return {
            "answer": "No relevant study material was found in your uploaded PDFs.",
            "has_evidence": False,
            "sources": {"pdf_sources": [], "youtube_sources": []},
        }, None

    context = "\n\n".join(
        f"DOCUMENT: {item['filename']}\nPDF PAGE: {item['page']}\n\nCONTENT:\n{item['text'][:4000]}"
        for item in results
    )

    recent_history = prompt_history[-4:]
    prompt = f"""
ROLE
You are a careful Database Management Systems (DBMS) and computer science study tutor.

SOURCE AND GROUNDING RULES
1. Use only RETRIEVED STUDY MATERIAL as evidence for claims about uploaded PDFs.
2. Never claim a definition, example, exercise, FD, formula, answer, or citation appears in a PDF unless it is visible in the supplied passages.
3. For a named exercise, use all relevant supplied exercise passages. Do not silently omit any FD or condition shown in those passages.
4. If the exercise statement appears incomplete or passages disagree, state what is missing instead of guessing.
5. You may add standard knowledge, but label it clearly as general explanation and keep it separate from PDF-derived content.
6. Cite only the document name and PDF page labels supplied below.
7. Previous conversation is context only and not source evidence.

PREVIOUS CONVERSATION (context only):
{build_history_messages(recent_history)}

RETRIEVED STUDY MATERIAL:
{context}

STUDENT QUESTION:
{question}

Answer clearly using Markdown. Do not invent missing source details.
"""

    completion = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a careful study tutor. Follow source-grounding rules, "
                    "verify calculations, and use clear Markdown. Never fabricate PDF citations."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.1,
        max_completion_tokens=6000,
        reasoning_effort="low",
    )

    answer = completion.choices[0].message.content or ""
    if not answer.strip():
        return None, (jsonify({"error": "Groq returned an empty answer."}), 502)

    pdf_citations = _build_pdf_citations(results)
    return {
        "answer": answer,
        "has_evidence": bool(pdf_citations),
        "sources": {
            "pdf_sources": pdf_citations,
            "youtube_sources": [],
        },
    }, None


def ensure_youtube_answer_is_english(answer_text):
    if not re.search(r"[\u0900-\u097f]", answer_text or ""):
        return answer_text

    completion = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[
            {
                "role": "system",
                "content": (
                    "Translate the supplied study answer completely into natural English. "
                    "Do not leave Hindi or Devanagari text in the result. Preserve all "
                    "Markdown formatting, technical terms, and exact timestamp citations."
                ),
            },
            {"role": "user", "content": answer_text},
        ],
        temperature=0.1,
        max_completion_tokens=4000,
        reasoning_effort="low",
    )
    translated = completion.choices[0].message.content or ""
    return translated.strip() or answer_text


def run_youtube_conversation_rag(user_id, question, prompt_history, conversation):
    """YouTube Learning handler plugged into the unified conversation backend."""
    video_id = conversation.get("video_id")
    if not video_id:
        active = student_youtube_videos.get(user_id)
        if active:
            video_id = active.get("video_id")
            conversation["video_id"] = video_id

    if not video_id:
        return None, (
            jsonify({
                "error": "Please process a YouTube video URL above before asking questions."
            }),
            400,
        )

    video_doc = youtube_videos_collection.find_one({
        "user_id": user_id,
        "video_id": video_id,
    })
    store = get_youtube_store()

    # Ensure this specific video is indexed even if it was just loaded or restored.
    has_chunks = any(c.get("video_id") == video_id for c in store.chunks)
    if not has_chunks and video_doc and (
        video_doc.get("segments") or (video_doc.get("transcript") or "").strip()
    ):
        store.add_transcript(
            video_doc.get("transcript") or "",
            video_id,
            segments=video_doc.get("segments") or [],
            title=video_doc.get("title"),
        )
        has_chunks = True

    if not has_chunks:
        return None, (
            jsonify({
                "error": "The transcript for this YouTube video is not available. Please re-process its URL."
            }),
            400,
        )

    title = (
        (video_doc or {}).get("title")
        or conversation.get("video_title")
        or f"YouTube Lecture ({video_id})"
    )
    conversation["video_title"] = title
    video_meta_map = {
        video_id: {
            "video_id": video_id,
            "title": title,
            "url": (video_doc or {}).get("url") or f"https://www.youtube.com/watch?v={video_id}",
            "language": (video_doc or {}).get("language"),
            "language_code": (video_doc or {}).get("language_code"),
        }
    }

    is_overview = _is_overview_question(question)
    cross_lingual = _uses_cross_lingual_youtube(video_meta_map, [])
    if (is_overview or cross_lingual) and hasattr(store, "sample_videos"):
        results = store.sample_videos([video_id], max_chunks=8)
    else:
        results = store.search_videos(question, [video_id], top_k=5)

    cross_lingual = cross_lingual or _uses_cross_lingual_youtube(video_meta_map, results)
    max_score = max((item.get("score", 0.0) for item in results), default=0.0)
    if not results or (not is_overview and not cross_lingual and max_score < 0.12):
        return {
            "answer": "The selected YouTube lecture transcript does not contain enough information to answer this question.",
            "has_evidence": False,
            "sources": {"pdf_sources": [], "youtube_sources": []},
        }, None

    context_parts = []
    for item in results:
        ts = item.get("timestamp")
        header = f"{title} — {ts}" if ts else title
        context_parts.append(f"[YOUTUBE SOURCE] {header}\n{item['text'][:3000]}")
    context = "\n\n".join(context_parts)

    recent_history = prompt_history[-4:]
    prompt = f"""
You are an expert AI learning assistant.

Use ONLY the retrieved YouTube lecture transcript passages below to answer.

Rules:
1. Base your answer on the lecture transcript.
2. Explain concepts clearly and step by step using Markdown.
3. Preserve technical terms; use examples and code/pseudocode when helpful.
4. Never invent statements, formulas, or timestamps supposedly made by the lecturer.
5. Cite relevant moments inline using the exact label provided (e.g., "{title} — MM:SS").
6. If the transcript is in Hindi or another non-English language, translate every relevant sentence into English before answering. Do not copy Hindi or other non-English sentences into the answer. Write the entire response in English, while preserving exact technical terms and timestamp citations.
7. Auto-generated captions may contain minor transcription typos; infer technical terms carefully from context.
8. If the transcript does not contain enough information, say so clearly.

PREVIOUS CONVERSATION (context only):
{build_history_messages(recent_history)}

LECTURE TRANSCRIPT PASSAGES:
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
                    "You are a helpful AI lecture tutor. Ground your answer in the "
                    "supplied YouTube transcript, cite timestamps accurately, and use Markdown. "
                    "Translate Hindi or other non-English transcript text into English and "
                    "always write the complete response in English."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_completion_tokens=4000,
        reasoning_effort="low",
    )

    answer = completion.choices[0].message.content or ""
    if not answer.strip():
        return None, (jsonify({"error": "Groq returned an empty YouTube answer."}), 502)
    answer = ensure_youtube_answer_is_english(answer)

    has_evidence = not _answer_reports_missing(answer)
    return {
        "answer": answer,
        "has_evidence": has_evidence,
        "sources": {
            "pdf_sources": [],
            "youtube_sources": (
                _build_youtube_citations(results, video_meta_map) if has_evidence else []
            ),
        },
    }, None


register_chat_handler("pdf", run_pdf_conversation_rag)
register_chat_handler("youtube", run_youtube_conversation_rag)


# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":

    app.run(
        debug=True,
        use_reloader=False,
        port=5000
    )
