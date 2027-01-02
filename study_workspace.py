import re
from datetime import datetime, timezone
from functools import wraps

from bson import ObjectId
from flask import Blueprint, current_app, jsonify, request, session
from pymongo.errors import DuplicateKeyError, PyMongoError

from mongodb_client import (
    chat_messages_collection,
    documents_collection,
    study_folders_collection,
    study_materials_collection,
    youtube_videos_collection,
)
from youtube_handler import extract_video_id, get_transcript

workspace_bp = Blueprint("workspace", __name__, url_prefix="/api/workspace")

MAX_FOLDER_NAME_LENGTH = 80
MAX_VIDEO_TITLE_LENGTH = 160
MAX_QUESTION_LENGTH = 2000
MAX_WORKSPACE_HISTORY = 20
PROMPT_HISTORY_TURNS = 4
MIN_RELEVANCE_SCORE = 0.18
VALID_CHAT_MODES = ("assignment", "youtube", "both")
DEFAULT_CHAT_MODE = "both"
GROQ_MODEL = "openai/gpt-oss-20b"
CONTROL_CHAR_PATTERN = re.compile(r"[\x00-\x1f\x7f]")

_youtube_store_provider = None
_pdf_store_provider = None
_groq_client = None


def set_youtube_store_provider(provider):
    """Register app.py's per-user YouTubeStore accessor without circular imports."""
    global _youtube_store_provider
    _youtube_store_provider = provider


def set_workspace_providers(
    pdf_store_provider=None,
    youtube_store_provider=None,
    groq_client=None,
):
    """Register store accessors and the shared Groq client from app.py."""
    global _pdf_store_provider, _youtube_store_provider, _groq_client
    if pdf_store_provider is not None:
        _pdf_store_provider = pdf_store_provider
    if youtube_store_provider is not None:
        _youtube_store_provider = youtube_store_provider
    if groq_client is not None:
        _groq_client = groq_client


# ==========================================
# AUTHENTICATION & VALIDATION HELPERS
# ==========================================

def get_current_user_id():
    return session.get("user_id")


def workspace_login_required(function):
    @wraps(function)
    def decorated(*args, **kwargs):
        if not get_current_user_id():
            return jsonify({"error": "Please log in to continue."}), 401
        return function(*args, **kwargs)

    return decorated


def validate_folder_name(raw_name):
    """Validate and normalize a subject folder name."""
    if not isinstance(raw_name, str):
        return None, "Folder name must be text."

    cleaned = " ".join(raw_name.strip().split())

    if not cleaned:
        return None, "Please enter a folder name."

    if len(cleaned) > MAX_FOLDER_NAME_LENGTH:
        return (
            None,
            f"Folder name must be {MAX_FOLDER_NAME_LENGTH} characters or fewer.",
        )

    if CONTROL_CHAR_PATTERN.search(raw_name):
        return None, "Folder name contains invalid characters."

    return cleaned, None


def validate_video_title(raw_title, default_title):
    """Validate an optional custom title for a YouTube lecture."""
    if raw_title is None:
        return default_title, None

    if not isinstance(raw_title, str):
        return None, "Video title must be text."

    if CONTROL_CHAR_PATTERN.search(raw_title):
        return None, "Video title contains invalid characters."

    cleaned = " ".join(raw_title.strip().split())
    if not cleaned:
        return default_title, None

    if len(cleaned) > MAX_VIDEO_TITLE_LENGTH:
        return (
            None,
            f"Video title must be {MAX_VIDEO_TITLE_LENGTH} characters or fewer.",
        )

    return cleaned, None


def canonical_youtube_url(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


def find_owned_folder(user_id, folder_id):
    """Return (folder_doc, error_response) ensuring strict user ownership."""
    if not ObjectId.is_valid(folder_id):
        return None, (jsonify({"error": "Invalid folder ID."}), 400)

    folder = study_folders_collection.find_one({
        "_id": ObjectId(folder_id),
        "user_id": user_id,
    })

    if not folder:
        return None, (jsonify({"error": "Folder not found."}), 404)

    return folder, None


def touch_folder(user_id, folder_oid):
    study_folders_collection.update_one(
        {"_id": folder_oid, "user_id": user_id},
        {"$set": {"updated_at": datetime.now(timezone.utc)}},
    )


def get_material_counts_by_folder(user_id, folder_id=None):
    """Count PDF and YouTube links per folder for one student."""
    query = {"user_id": user_id}
    if folder_id is not None:
        query["folder_id"] = folder_id

    counts = {}
    for item in study_materials_collection.find(query):
        fid = item.get("folder_id")
        if fid not in counts:
            counts[fid] = {"pdf": 0, "youtube": 0}

        material_type = item.get("material_type")
        if material_type in ("pdf", "youtube"):
            counts[fid][material_type] += 1

    return counts


def serialize_folder(folder, counts=None):
    folder_id = str(folder["_id"])
    folder_counts = counts or {"pdf": 0, "youtube": 0}
    pdf_count = folder_counts.get("pdf", 0)
    youtube_count = folder_counts.get("youtube", 0)

    created_at = folder.get("created_at")
    updated_at = folder.get("updated_at")

    return {
        "id": folder_id,
        "name": folder.get("name", "Untitled Folder"),
        "pdf_count": pdf_count,
        "youtube_count": youtube_count,
        "total_materials": pdf_count + youtube_count,
        "created_at": created_at.isoformat() if created_at else None,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }


def serialize_pdf_material(link, document):
    uploaded_at = document.get("uploaded_at")
    added_at = link.get("added_at")
    return {
        "material_id": str(link["_id"]),
        "material_type": "pdf",
        "document_id": str(document["_id"]),
        "filename": document.get("filename", "Untitled PDF"),
        "chunks": document.get("chunks", 0),
        "uploaded_at": uploaded_at.isoformat() if uploaded_at else None,
        "added_at": added_at.isoformat() if added_at else None,
    }


def serialize_youtube_material(link, video):
    added_at = link.get("added_at")
    video_id = video.get("video_id", "")
    has_transcript = bool(video.get("segments") or video.get("transcript"))
    return {
        "material_id": str(link["_id"]),
        "material_type": "youtube",
        "video_record_id": str(video["_id"]),
        "video_id": video_id,
        "url": video.get("url") or canonical_youtube_url(video_id),
        "title": video.get("title") or f"YouTube Lecture ({video_id})",
        "language": video.get("language"),
        "language_code": video.get("language_code"),
        "chunks": video.get("chunks", 0),
        "has_transcript": has_transcript,
        "added_at": added_at.isoformat() if added_at else None,
    }


def hydrate_folder_materials(user_id, folder_id):
    """Load and join PDF and YouTube records linked to one owned folder."""
    links = list(
        study_materials_collection.find({
            "user_id": user_id,
            "folder_id": folder_id,
        }).sort("added_at", -1)
    )

    pdfs = []
    youtube_videos = []

    for link in links:
        material_type = link.get("material_type")
        ref_id = link.get("ref_id", "")
        if not ObjectId.is_valid(ref_id):
            continue

        if material_type == "pdf":
            document = documents_collection.find_one({
                "_id": ObjectId(ref_id),
                "user_id": user_id,
            })
            if document:
                pdfs.append(serialize_pdf_material(link, document))

        elif material_type == "youtube":
            video = youtube_videos_collection.find_one({
                "_id": ObjectId(ref_id),
                "user_id": user_id,
            })
            if video:
                youtube_videos.append(serialize_youtube_material(link, video))

    return pdfs, youtube_videos


def remove_pdf_material_links(user_id, document_id):
    """Clean up folder links when a student permanently deletes an original PDF."""
    if not user_id or not document_id:
        return 0

    result = study_materials_collection.delete_many({
        "user_id": user_id,
        "material_type": "pdf",
        "ref_id": str(document_id),
    })
    return result.deleted_count


def _is_placeholder_title(title, video_id):
    if not title:
        return True
    return title.strip() == f"YouTube Lecture ({video_id})"


def persist_youtube_video(user_id, video_data, chunk_count=0, custom_title=None):
    """Save or update a YouTube video's metadata and timestamped transcript."""
    yt_video_id = video_data["video_id"]
    watch_url = video_data.get("url") or canonical_youtube_url(yt_video_id)
    fetched_title = video_data.get("title") or f"YouTube Lecture ({yt_video_id})"
    segments = video_data.get("segments") or []
    transcript = video_data.get("transcript") or ""
    now = datetime.now(timezone.utc)

    existing = youtube_videos_collection.find_one({
        "user_id": user_id,
        "video_id": yt_video_id,
    })

    if existing:
        existing_title = existing.get("title")
        if custom_title:
            final_title = custom_title
        elif not _is_placeholder_title(existing_title, yt_video_id):
            final_title = existing_title
        else:
            final_title = fetched_title

        update_fields = {
            "url": watch_url,
            "title": final_title,
            "language": video_data.get("language"),
            "language_code": video_data.get("language_code"),
            "generated": video_data.get("generated"),
            "segments": segments,
            "transcript": transcript,
            "chunks": chunk_count,
            "updated_at": now,
        }
        youtube_videos_collection.update_one(
            {"_id": existing["_id"], "user_id": user_id},
            {"$set": update_fields},
        )
        existing.update(update_fields)
        return existing

    final_title = custom_title or fetched_title
    video_doc = {
        "user_id": user_id,
        "video_id": yt_video_id,
        "url": watch_url,
        "title": final_title,
        "language": video_data.get("language"),
        "language_code": video_data.get("language_code"),
        "generated": video_data.get("generated"),
        "segments": segments,
        "transcript": transcript,
        "chunks": chunk_count,
        "created_at": now,
        "updated_at": now,
    }
    insert_result = youtube_videos_collection.insert_one(video_doc)
    video_doc["_id"] = insert_result.inserted_id
    return video_doc


def restore_youtube_store(user_id, store):
    """Restore one student's persisted YouTube transcripts into FAISS."""
    if not user_id or store is None:
        return 0

    records = youtube_videos_collection.find({"user_id": user_id})
    restored = 0

    for record in records:
        segments = record.get("segments") or []
        transcript = record.get("transcript") or ""
        yt_video_id = record.get("video_id")

        if not yt_video_id or (not segments and not transcript.strip()):
            continue

        try:
            store.add_transcript(
                transcript,
                yt_video_id,
                segments=segments,
                title=record.get("title"),
                rebuild=False,
            )
            restored += 1
        except Exception as error:
            print(
                "YOUTUBE RESTORE ERROR:",
                yt_video_id,
                type(error).__name__,
            )

    if restored > 0:
        store.rebuild_index()

    return restored


def _index_video_in_memory(video_doc):
    """Index a saved YouTube video into the active student's memory store."""
    if _youtube_store_provider is None:
        return None

    segments = video_doc.get("segments") or []
    transcript = video_doc.get("transcript") or ""
    if not segments and not transcript.strip():
        return None

    store = _youtube_store_provider()
    return store.add_transcript(
        transcript,
        video_doc["video_id"],
        segments=segments,
        title=video_doc.get("title"),
    )


# ==========================================
# STAGE 1: FOLDER MANAGEMENT ROUTES
# ==========================================

@workspace_bp.route("/folders", methods=["GET"])
@workspace_login_required
def list_folders():
    user_id = get_current_user_id()

    try:
        records = list(
            study_folders_collection.find({"user_id": user_id}).sort(
                "updated_at", -1
            )
        )
        counts_map = get_material_counts_by_folder(user_id)

        folders = [
            serialize_folder(record, counts_map.get(str(record["_id"])))
            for record in records
        ]

        return jsonify({"folders": folders})

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace list folders failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not load study folders."}), 500


@workspace_bp.route("/folders", methods=["POST"])
@workspace_login_required
def create_folder():
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    name, error = validate_folder_name(data.get("name"))
    if error:
        return jsonify({"error": error}), 400

    name_lower = name.lower()

    try:
        existing = study_folders_collection.find_one({
            "user_id": user_id,
            "name_lower": name_lower,
        })
        if existing:
            return (
                jsonify({"error": "A folder with this name already exists."}),
                409,
            )

        now = datetime.now(timezone.utc)
        folder_doc = {
            "user_id": user_id,
            "name": name,
            "name_lower": name_lower,
            "created_at": now,
            "updated_at": now,
        }

        result = study_folders_collection.insert_one(folder_doc)
        folder_doc["_id"] = result.inserted_id

        return (
            jsonify({
                "success": True,
                "folder": serialize_folder(folder_doc),
            }),
            201,
        )

    except DuplicateKeyError:
        return (
            jsonify({"error": "A folder with this name already exists."}),
            409,
        )

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace create folder failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not create folder."}), 500


@workspace_bp.route("/folders/<folder_id>", methods=["GET"])
@workspace_login_required
def get_folder(folder_id):
    user_id = get_current_user_id()

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        pdfs, youtube_videos = hydrate_folder_materials(user_id, folder_id)
        counts = {"pdf": len(pdfs), "youtube": len(youtube_videos)}

        return jsonify({
            "folder": serialize_folder(folder, counts),
            "pdfs": pdfs,
            "youtube_videos": youtube_videos,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace get folder failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not load folder details."}), 500


@workspace_bp.route("/folders/<folder_id>", methods=["PATCH"])
@workspace_login_required
def rename_folder(folder_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    name, error = validate_folder_name(data.get("name"))
    if error:
        return jsonify({"error": error}), 400

    name_lower = name.lower()

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        duplicate = study_folders_collection.find_one({
            "user_id": user_id,
            "name_lower": name_lower,
            "_id": {"$ne": folder["_id"]},
        })
        if duplicate:
            return (
                jsonify({"error": "A folder with this name already exists."}),
                409,
            )

        now = datetime.now(timezone.utc)
        study_folders_collection.update_one(
            {"_id": folder["_id"], "user_id": user_id},
            {"$set": {
                "name": name,
                "name_lower": name_lower,
                "updated_at": now,
            }},
        )

        folder["name"] = name
        folder["name_lower"] = name_lower
        folder["updated_at"] = now

        counts_map = get_material_counts_by_folder(user_id, folder_id)
        return jsonify({
            "success": True,
            "folder": serialize_folder(folder, counts_map.get(folder_id)),
        })

    except DuplicateKeyError:
        return (
            jsonify({"error": "A folder with this name already exists."}),
            409,
        )

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace rename folder failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not rename folder."}), 500


@workspace_bp.route("/folders/<folder_id>", methods=["DELETE"])
@workspace_login_required
def delete_folder(folder_id):
    user_id = get_current_user_id()

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        # Remove only this folder's material links and workspace chat messages.
        # Original PDF documents, disk files, and youtube_videos are preserved.
        materials_result = study_materials_collection.delete_many({
            "user_id": user_id,
            "folder_id": folder_id,
        })
        chats_result = chat_messages_collection.delete_many({
            "user_id": user_id,
            "chat_type": "workspace",
            "folder_id": folder_id,
        })
        study_folders_collection.delete_one({
            "_id": folder["_id"],
            "user_id": user_id,
        })

        return jsonify({
            "success": True,
            "message": "Folder deleted safely. Original PDFs and YouTube records were kept.",
            "removed_links": materials_result.deleted_count,
            "removed_messages": chats_result.deleted_count,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace delete folder failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not delete folder."}), 500


# ==========================================
# STAGE 2: MATERIAL MANAGEMENT ROUTES
# ==========================================

@workspace_bp.route("/folders/<folder_id>/materials", methods=["GET"])
@workspace_login_required
def list_folder_materials(folder_id):
    user_id = get_current_user_id()

    try:
        _, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        pdfs, youtube_videos = hydrate_folder_materials(user_id, folder_id)
        return jsonify({
            "folder_id": folder_id,
            "pdfs": pdfs,
            "youtube_videos": youtube_videos,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace list materials failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not load folder materials."}), 500


@workspace_bp.route("/folders/<folder_id>/materials/pdf", methods=["POST"])
@workspace_login_required
def add_pdf_to_folder(folder_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    document_id = data.get("document_id")
    if not isinstance(document_id, str) or not ObjectId.is_valid(document_id):
        return jsonify({"error": "Invalid document ID."}), 400

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        document = documents_collection.find_one({
            "_id": ObjectId(document_id),
            "user_id": user_id,
        })
        if not document:
            return jsonify({"error": "PDF document not found."}), 404

        existing = study_materials_collection.find_one({
            "user_id": user_id,
            "folder_id": folder_id,
            "material_type": "pdf",
            "ref_id": document_id,
        })
        if existing:
            return (
                jsonify({"error": "This PDF is already in this folder."}),
                409,
            )

        now = datetime.now(timezone.utc)
        link_doc = {
            "user_id": user_id,
            "folder_id": folder_id,
            "material_type": "pdf",
            "ref_id": document_id,
            "added_at": now,
        }
        result = study_materials_collection.insert_one(link_doc)
        link_doc["_id"] = result.inserted_id
        touch_folder(user_id, folder["_id"])

        return (
            jsonify({
                "success": True,
                "material": serialize_pdf_material(link_doc, document),
            }),
            201,
        )

    except DuplicateKeyError:
        return (
            jsonify({"error": "This PDF is already in this folder."}),
            409,
        )

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace add PDF failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not add PDF to folder."}), 500


@workspace_bp.route("/folders/<folder_id>/materials/youtube", methods=["POST"])
@workspace_login_required
def add_youtube_to_folder(folder_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        video_record_id = data.get("video_record_id")
        reused_video = False
        custom_title = None

        if video_record_id is not None:
            if not isinstance(video_record_id, str) or not ObjectId.is_valid(video_record_id):
                return jsonify({"error": "Invalid YouTube record ID."}), 400

            video_doc = youtube_videos_collection.find_one({
                "_id": ObjectId(video_record_id),
                "user_id": user_id,
            })
            if not video_doc:
                return jsonify({"error": "YouTube video not found."}), 404
            reused_video = True
        else:
            raw_url = data.get("url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                return jsonify({"error": "Please enter a YouTube URL."}), 400

            try:
                yt_video_id = extract_video_id(raw_url.strip())
            except ValueError as url_error:
                return jsonify({"error": str(url_error)}), 400

            custom_title, title_error = validate_video_title(
                data.get("title"), None
            )
            if title_error:
                return jsonify({"error": title_error}), 400

            video_doc = youtube_videos_collection.find_one({
                "user_id": user_id,
                "video_id": yt_video_id,
            })

            if video_doc:
                reused_video = True

        # Fetch & persist transcript only if this video doesn't have one saved yet.
        has_saved_transcript = bool(
            video_doc and (video_doc.get("segments") or (video_doc.get("transcript") or "").strip())
        )
        if not has_saved_transcript:
            fetch_url = (
                video_doc.get("url")
                if video_doc and video_doc.get("url")
                else canonical_youtube_url(yt_video_id)
            )
            try:
                fetched_video = get_transcript(fetch_url)
            except Exception as transcript_error:
                return (
                    jsonify({
                        "error": str(transcript_error)
                        or "Could not retrieve YouTube transcript."
                    }),
                    502,
                )

            chunk_count = 0
            try:
                indexed = _index_video_in_memory({
                    **fetched_video,
                    "title": custom_title or fetched_video.get("title"),
                })
                if indexed is not None:
                    chunk_count = indexed
            except Exception as index_error:
                current_app.logger.warning(
                    "YouTube memory index skipped: %s", type(index_error).__name__
                )

            video_doc = persist_youtube_video(
                user_id,
                fetched_video,
                chunk_count=chunk_count,
                custom_title=custom_title,
            )

        ref_id = str(video_doc["_id"])
        existing_link = study_materials_collection.find_one({
            "user_id": user_id,
            "folder_id": folder_id,
            "material_type": "youtube",
            "ref_id": ref_id,
        })
        if existing_link:
            return (
                jsonify({"error": "This YouTube video is already in this folder."}),
                409,
            )

        now = datetime.now(timezone.utc)
        link_doc = {
            "user_id": user_id,
            "folder_id": folder_id,
            "material_type": "youtube",
            "ref_id": ref_id,
            "added_at": now,
        }
        result = study_materials_collection.insert_one(link_doc)
        link_doc["_id"] = result.inserted_id
        touch_folder(user_id, folder["_id"])

        return (
            jsonify({
                "success": True,
                "reused_video": reused_video,
                "material": serialize_youtube_material(link_doc, video_doc),
            }),
            201,
        )

    except DuplicateKeyError:
        return (
            jsonify({"error": "This YouTube video is already in this folder."}),
            409,
        )

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace add YouTube failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not add YouTube video to folder."}), 500


@workspace_bp.route(
    "/folders/<folder_id>/materials/<material_id>",
    methods=["DELETE"],
)
@workspace_login_required
def remove_material_from_folder(folder_id, material_id):
    user_id = get_current_user_id()

    if not ObjectId.is_valid(material_id):
        return jsonify({"error": "Invalid material ID."}), 400

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        result = study_materials_collection.delete_one({
            "_id": ObjectId(material_id),
            "user_id": user_id,
            "folder_id": folder_id,
        })

        if result.deleted_count == 0:
            return jsonify({"error": "Material association not found."}), 404

        touch_folder(user_id, folder["_id"])

        return jsonify({
            "success": True,
            "message": "Material removed from folder. Original file/video record was kept.",
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace remove material failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not remove material from folder."}), 500


# ==========================================
# STAGE 4: WORKSPACE CHATBOT & CITATIONS
# ==========================================

def _validate_chat_mode(raw_mode):
    if raw_mode is None or raw_mode == "":
        return DEFAULT_CHAT_MODE, None
    if not isinstance(raw_mode, str):
        return None, "Invalid context mode."
    mode = raw_mode.strip().lower()
    if mode not in VALID_CHAT_MODES:
        return (
            None,
            "Context mode must be 'assignment', 'youtube', or 'both'.",
        )
    return mode, None


def _build_pdf_citations(pdf_results):
    grouped = {}
    for item in pdf_results:
        filename = item.get("filename") or "Untitled PDF"
        page = item.get("page")
        doc_id = str(item.get("document_id") or "")
        key = (doc_id, filename, page)

        if key not in grouped:
            grouped[key] = {
                "type": "pdf",
                "document_id": doc_id,
                "filename": filename,
                "page": page,
                "label": f"{filename} — Page {page}" if page is not None else filename,
                "parts": [],
            }

        text = (item.get("text") or "").strip()
        if text:
            grouped[key]["parts"].append(text)

    citations = []
    for entry in grouped.values():
        preview = "\n\n".join(entry.pop("parts"))
        entry["preview"] = preview[:1500]
        entry["preview_truncated"] = len(preview) > 1500
        citations.append(entry)
    return citations


def _build_youtube_citations(yt_results, video_meta_map):
    grouped = {}
    for item in yt_results:
        video_id = item.get("video_id") or ""
        meta = video_meta_map.get(video_id, {})
        title = meta.get("title") or item.get("title") or f"YouTube Lecture ({video_id})"
        timestamp = item.get("timestamp")
        start_time = item.get("start_time")
        start_seconds = max(0, int(float(start_time))) if start_time is not None else None
        key = (video_id, timestamp)

        if key not in grouped:
            base_url = meta.get("url") or canonical_youtube_url(video_id)
            if start_seconds is not None:
                url = f"{base_url}&t={start_seconds}s"
                label = f"{title} — {timestamp}"
            else:
                url = base_url
                label = title

            grouped[key] = {
                "type": "youtube",
                "video_id": video_id,
                "title": title,
                "timestamp": timestamp,
                "start_seconds": start_seconds,
                "url": url,
                "label": label,
                "parts": [],
            }

        text = (item.get("text") or "").strip()
        if text:
            grouped[key]["parts"].append(text)

    citations = []
    for entry in grouped.values():
        preview = "\n\n".join(entry.pop("parts"))
        entry["preview"] = preview[:1500]
        entry["preview_truncated"] = len(preview) > 1500
        citations.append(entry)
    return citations


def _get_workspace_history(user_id, folder_id, limit=MAX_WORKSPACE_HISTORY):
    records = list(
        chat_messages_collection.find({
            "user_id": user_id,
            "chat_type": "workspace",
            "folder_id": folder_id,
        }).sort("created_at", -1)
    )
    records = records[:limit]
    records.reverse()

    history = []
    for item in records:
        created_at = item.get("created_at")
        history.append({
            "question": item.get("question", ""),
            "answer": item.get("answer", ""),
            "mode": item.get("mode", DEFAULT_CHAT_MODE),
            "sources": item.get("sources") or {"pdf_sources": [], "youtube_sources": []},
            "created_at": created_at.isoformat() if created_at else None,
        })
    return history


def _save_workspace_message(user_id, folder_id, mode, question, answer, sources):
    chat_messages_collection.insert_one({
        "user_id": user_id,
        "chat_type": "workspace",
        "folder_id": folder_id,
        "mode": mode,
        "question": question,
        "answer": answer,
        "sources": sources,
        "created_at": datetime.now(timezone.utc),
    })


def _format_history_for_prompt(history):
    lines = []
    for item in history[-PROMPT_HISTORY_TURNS:]:
        lines.append(f"Student: {item['question']}")
        lines.append(f"Assistant: {item['answer']}")
    return "\n".join(lines) if lines else "None"


def _is_overview_question(question):
    """Detect broad summary/topic questions that need full-lecture coverage."""
    lower = (question or "").lower()
    patterns = (
        r"\btopic(?:s)?\s+(?:of\s+discussion|covered|in\s+this)\b",
        r"\bwhat\s+is\s+(?:this|the)\s+(?:video|lecture|pdf|assignment)\s+about\b",
        r"\bsummar(?:ize|ise|y)\b",
        r"\boverview\b",
        r"\bmain\s+(?:topic|idea|point|points|concept|concepts)\b",
        r"\bkey\s+(?:point|points|takeaway|takeaways|concept|concepts)\b",
        r"\bwhat\s+(?:does|did)\s+(?:this|the)\s+(?:video|lecture|speaker)\s+(?:teach|cover|explain|discuss)\b",
        r"\bwhat\s+is\s+(?:discussed|taught|covered)\b",
    )
    return any(re.search(pattern, lower) for pattern in patterns)


def _is_non_english_video(video_meta):
    lang_code = (video_meta.get("language_code") or "").strip().lower()
    if lang_code and not lang_code.startswith("en"):
        return True
    lang_name = (video_meta.get("language") or "").strip().lower()
    if lang_name and "english" not in lang_name:
        return True
    return False


def _has_non_latin_text(text):
    """Detect scripts like Devanagari (Hindi) that English MiniLM cannot match."""
    return bool(re.search(r"[\u0900-\u097f\u0600-\u06ff\u0980-\u09ff\u0b80-\u0bff\u0c00-\u0c7f]", text or ""))


def _uses_cross_lingual_youtube(video_meta_map, yt_results):
    if any(_is_non_english_video(meta) for meta in video_meta_map.values()):
        return True
    return any(_has_non_latin_text(item.get("text")) for item in yt_results)


def _build_workspace_prompt(folder_name, mode, question, pdf_results, yt_results, video_meta_map, history):
    mode_labels = {
        "assignment": "ASSIGNMENT ONLY (use ONLY the PDF/assignment passages below)",
        "youtube": "YOUTUBE ONLY (use ONLY the YouTube lecture transcript passages below)",
        "both": "BOTH (use the PDF/assignment passages AND YouTube lecture transcript passages below)",
    }

    sections = []
    if pdf_results:
        pdf_block = "\n\n".join(
            f"[PDF SOURCE] {item.get('filename', 'Untitled PDF')} — Page {item.get('page', 'Unknown')}\n"
            f"{(item.get('text') or '')[:3000]}"
            for item in pdf_results
        )
        sections.append(f"PDF / ASSIGNMENT PASSAGES:\n{pdf_block}")

    if yt_results:
        yt_parts = []
        for item in yt_results:
            vid = item.get("video_id", "")
            title = video_meta_map.get(vid, {}).get("title") or item.get("title") or f"YouTube Lecture ({vid})"
            ts = item.get("timestamp")
            header = f"{title} — {ts}" if ts else title
            yt_parts.append(
                f"[YOUTUBE SOURCE] {header}\n{(item.get('text') or '')[:3000]}"
            )
        yt_block = "\n\n".join(yt_parts)
        sections.append(f"YOUTUBE LECTURE PASSAGES:\n{yt_block}")

    context_text = "\n\n====================\n\n".join(sections)

    return f"""
ROLE
You are a strict, accurate AI Study Workspace tutor for the subject folder "{folder_name}".

SELECTED CONTEXT MODE
{mode_labels[mode]}

GROUNDING RULES
1. Answer using ONLY the retrieved passages supplied below. Never use outside knowledge to pretend something is in the student's materials.
2. Never invent definitions, formulas, examples, citations, page numbers, or timestamps.
3. If the supplied passages do not contain enough information to answer the question, state clearly: "The selected materials in this folder do not contain the answer to this question." and briefly say what is missing.
4. When answering in BOTH mode, clearly separate what comes from the PDF/assignment and what comes from the YouTube lecture (especially for comparison questions).
5. Cite sources inline using the exact labels provided (for example: "<filename> — Page <number>" for PDFs, or "<lecture title> — <MM:SS>" for YouTube lectures).
6. Previous conversation is for follow-up context only; it is NOT source evidence.
7. Use clear, well-structured Markdown suitable for a student.
8. If a lecture transcript is in Hindi or another non-English language, understand it directly and respond clearly in the language of the student's question while keeping the exact lecture title and timestamp citations.
9. Auto-generated captions may contain minor speech-to-text errors; interpret technical terms carefully from the surrounding context.

PREVIOUS CONVERSATION (context only):
{_format_history_for_prompt(history)}

RETRIEVED FOLDER MATERIALS:
{context_text}

STUDENT QUESTION:
{question}
"""


def _answer_reports_missing(answer_text):
    lower = (answer_text or "").lower()
    indicators = (
        "do not contain the answer",
        "does not contain the answer",
        "do not contain enough information",
        "does not contain enough information",
        "not found in the selected materials",
        "not mentioned in the selected materials",
        "selected materials in this folder do not",
    )
    return any(phrase in lower for phrase in indicators)


@workspace_bp.route("/folders/<folder_id>/chat/history", methods=["GET"])
@workspace_login_required
def get_workspace_chat_history(folder_id):
    user_id = get_current_user_id()

    try:
        _, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        history = _get_workspace_history(user_id, folder_id)
        return jsonify({
            "folder_id": folder_id,
            "history": history,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace load chat history failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not load folder chat history."}), 500


@workspace_bp.route("/folders/<folder_id>/chat/clear", methods=["POST"])
@workspace_login_required
def clear_workspace_chat(folder_id):
    user_id = get_current_user_id()

    try:
        _, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        result = chat_messages_collection.delete_many({
            "user_id": user_id,
            "chat_type": "workspace",
            "folder_id": folder_id,
        })
        return jsonify({
            "success": True,
            "message": "Folder chat cleared.",
            "removed_messages": result.deleted_count,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace clear chat failed: %s", type(error).__name__
        )
        return jsonify({"error": "Could not clear folder chat."}), 500


@workspace_bp.route("/folders/<folder_id>/chat", methods=["POST"])
@workspace_login_required
def workspace_chat(folder_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        return jsonify({"error": "Please enter a question."}), 400
    question = question.strip()
    if len(question) > MAX_QUESTION_LENGTH:
        return (
            jsonify({"error": f"Question must be {MAX_QUESTION_LENGTH} characters or fewer."}),
            400,
        )

    mode, mode_error = _validate_chat_mode(data.get("mode"))
    if mode_error:
        return jsonify({"error": mode_error}), 400

    try:
        folder, err_response = find_owned_folder(user_id, folder_id)
        if err_response:
            return err_response

        pdfs, youtube_videos = hydrate_folder_materials(user_id, folder_id)
        use_pdf = mode in ("assignment", "both")
        use_youtube = mode in ("youtube", "both")

        pdf_ids = [item["document_id"] for item in pdfs] if use_pdf else []
        video_meta_map = {
            item["video_id"]: item
            for item in youtube_videos
            if item.get("has_transcript")
        }
        video_ids = list(video_meta_map.keys()) if use_youtube else []

        # Validate that the selected mode has usable materials in this folder.
        if mode == "assignment" and not pdf_ids:
            return jsonify({
                "error": "This folder has no PDFs yet. Add a PDF or switch context mode."
            }), 400
        if mode == "youtube" and not video_ids:
            return jsonify({
                "error": "This folder has no YouTube lectures with transcripts yet. Add a YouTube video or switch context mode."
            }), 400
        if mode == "both" and not pdf_ids and not video_ids:
            return jsonify({
                "error": "This folder has no study materials yet. Add a PDF or YouTube video first."
            }), 400

        is_overview = _is_overview_question(question)
        cross_lingual_yt = bool(video_ids) and _uses_cross_lingual_youtube(video_meta_map, [])

        # Folder-scoped retrieval only (never leaks other folders or users).
        pdf_results = []
        if pdf_ids and _pdf_store_provider is not None:
            pdf_store = _pdf_store_provider()
            pdf_results = pdf_store.search_documents(
                question,
                pdf_ids,
                top_k=4 if mode == "both" else 6,
            )

        yt_results = []
        if video_ids and _youtube_store_provider is not None:
            yt_store = _youtube_store_provider()
            if (is_overview or cross_lingual_yt) and hasattr(yt_store, "sample_videos"):
                # English-only embeddings cannot reliably rank Hindi/non-English
                # transcripts or broad "what is this lecture about?" questions.
                yt_results = yt_store.sample_videos(
                    video_ids,
                    max_chunks=6 if mode == "both" else 8,
                )
            else:
                yt_results = yt_store.search_videos(
                    question,
                    video_ids,
                    top_k=4 if mode == "both" else 6,
                )

        # Also check actual retrieved text in case a legacy video record lacks language metadata.
        cross_lingual_yt = cross_lingual_yt or _uses_cross_lingual_youtube(video_meta_map, yt_results)

        # Conservative relevance gate for same-language specific questions.
        # Overview and cross-lingual requests bypass this gate so Groq can
        # read the actual transcript directly and still stay strictly grounded.
        max_score = max(
            [item.get("score", 0.0) for item in pdf_results + yt_results],
            default=0.0,
        )
        bypass_gate = is_overview or cross_lingual_yt
        if (not pdf_results and not yt_results) or (
            not bypass_gate and max_score < MIN_RELEVANCE_SCORE
        ):
            not_found_answer = (
                "The selected materials in this folder do not contain enough "
                "information to answer this question."
            )
            empty_sources = {"pdf_sources": [], "youtube_sources": []}
            _save_workspace_message(
                user_id, folder_id, mode, question, not_found_answer, empty_sources
            )
            history = _get_workspace_history(user_id, folder_id)
            return jsonify({
                "answer": not_found_answer,
                "mode": mode,
                "has_evidence": False,
                "sources": empty_sources,
                "history_count": len(history),
            })

        if _groq_client is None:
            return jsonify({"error": "AI service is not configured."}), 503

        history = _get_workspace_history(user_id, folder_id)
        prompt = _build_workspace_prompt(
            folder.get("name", "Study Folder"),
            mode,
            question,
            pdf_results,
            yt_results,
            video_meta_map,
            history,
        )

        completion = _groq_client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a careful, strictly grounded Study Workspace tutor. "
                        "Answer ONLY using the supplied folder materials. Never invent "
                        "facts, page numbers, or timestamps. Use clear Markdown."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_completion_tokens=4000,
            reasoning_effort="low",
        )

        answer = completion.choices[0].message.content or ""
        if not answer.strip():
            return jsonify({"error": "AI returned an empty answer. Please try again."}), 502

        has_evidence = not _answer_reports_missing(answer)
        sources = {
            "pdf_sources": _build_pdf_citations(pdf_results) if has_evidence else [],
            "youtube_sources": (
                _build_youtube_citations(yt_results, video_meta_map)
                if has_evidence
                else []
            ),
        }

        _save_workspace_message(user_id, folder_id, mode, question, answer, sources)
        touch_folder(user_id, folder["_id"])
        history_count = len(history) + 1

        return jsonify({
            "answer": answer,
            "mode": mode,
            "has_evidence": has_evidence,
            "sources": sources,
            "history_count": history_count,
        })

    except PyMongoError as error:
        current_app.logger.exception(
            "Workspace chat database error: %s", type(error).__name__
        )
        return jsonify({"error": "Database error while processing your question."}), 500

    except Exception as error:
        current_app.logger.error(
            "Workspace chat AI error: %s", type(error).__name__
        )
        return jsonify({"error": "AI request failed. Please try again."}), 502
