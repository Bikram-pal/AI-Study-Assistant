import re
from datetime import datetime, timedelta, timezone
from functools import wraps

from bson import ObjectId
from flask import Blueprint, current_app, jsonify, request, session
from pymongo.errors import PyMongoError

from mongodb_client import (
    chat_messages_collection,
    conversations_collection,
    study_folders_collection,
    youtube_videos_collection,
)
from study_workspace import (
    CONTROL_CHAR_PATTERN,
    DEFAULT_CHAT_MODE,
    MAX_QUESTION_LENGTH,
    VALID_CHAT_MODES,
    _run_folder_rag,
    _to_utc_aware,
    _validate_chat_mode,
    build_prompt_history_from_messages,
    classify_conversation_group,
    ensure_legacy_workspace_conversation,
    find_owned_folder,
    generate_conversation_title,
    group_conversations,
    touch_folder,
    validate_conversation_title,
)

conversations_bp = Blueprint(
    "conversations", __name__, url_prefix="/api/conversations"
)

VALID_CHAT_TYPES = ("pdf", "youtube", "workspace")
_chat_handlers = {}


def register_chat_handler(chat_type, handler):
    """Register a section-specific RAG callable for pdf, youtube, or workspace.

    Handler signature: (user_id, question, prompt_history, conversation)
    Returns: (result_dict, error_response)
    """
    if chat_type not in VALID_CHAT_TYPES:
        raise ValueError(f"Unsupported chat_type: {chat_type}")
    _chat_handlers[chat_type] = handler


def get_current_user_id():
    return session.get("user_id")


def conv_login_required(function):
    @wraps(function)
    def decorated(*args, **kwargs):
        if not get_current_user_id():
            return jsonify({"error": "Please log in to continue."}), 401
        return function(*args, **kwargs)

    return decorated


def _effective_chat_type(conversation):
    """Treat pre-upgrade workspace docs lacking chat_type as 'workspace'."""
    ctype = conversation.get("chat_type")
    if ctype in VALID_CHAT_TYPES:
        return ctype
    return "workspace"


def _validate_chat_type(raw_type, allow_none=False):
    if raw_type is None or raw_type == "":
        return (None, None) if allow_none else ("workspace", None)
    if not isinstance(raw_type, str):
        return None, "Invalid chat type."
    ctype = raw_type.strip().lower()
    if ctype not in VALID_CHAT_TYPES:
        return None, "Chat type must be 'pdf', 'youtube', or 'workspace'."
    return ctype, None


def _find_owned_conversation(user_id, conversation_id):
    if not ObjectId.is_valid(conversation_id):
        return None, (jsonify({"error": "Invalid conversation ID."}), 400)

    conv = conversations_collection.find_one({
        "_id": ObjectId(conversation_id),
        "user_id": user_id,
    })
    if not conv:
        return None, (jsonify({"error": "Conversation not found."}), 404)
    return conv, None


def _get_messages(user_id, conversation_id):
    return list(
        chat_messages_collection.find({
            "user_id": user_id,
            "chat_type": "conversation",
            "conversation_id": conversation_id,
        }).sort("created_at", 1)
    )


def _get_message_counts(user_id, allowed_ids):
    counts = {}
    for msg in chat_messages_collection.find({
        "user_id": user_id,
        "chat_type": "conversation",
    }):
        cid = msg.get("conversation_id")
        if allowed_ids is not None and cid not in allowed_ids:
            continue
        counts[cid] = counts.get(cid, 0) + 1
    return counts


def _serialize_conversation(conv, message_count=None, folder_name=None):
    created_at = conv.get("created_at")
    updated_at = conv.get("updated_at")
    ctype = _effective_chat_type(conv)
    data = {
        "id": str(conv["_id"]),
        "chat_type": ctype,
        "folder_id": conv.get("folder_id"),
        "video_id": conv.get("video_id"),
        "video_title": conv.get("video_title"),
        "title": conv.get("title") or "New Chat",
        "context_mode": conv.get("context_mode") or (
            DEFAULT_CHAT_MODE if ctype == "workspace" else ctype
        ),
        "group": classify_conversation_group(updated_at or created_at),
        "created_at": created_at.isoformat() if created_at else None,
        "updated_at": updated_at.isoformat() if updated_at else None,
    }
    if message_count is not None:
        data["message_count"] = message_count
    if folder_name is not None:
        data["folder_name"] = folder_name
    return data


def _serialize_message(msg):
    created_at = msg.get("created_at")
    return {
        "id": str(msg["_id"]),
        "conversation_id": msg.get("conversation_id"),
        "folder_id": msg.get("folder_id"),
        "role": msg.get("role"),
        "content": msg.get("content", ""),
        "context_mode": msg.get("context_mode"),
        "sources": msg.get("sources") or {"pdf_sources": [], "youtube_sources": []},
        "created_at": created_at.isoformat() if created_at else None,
    }


def _search_conversation_ids(user_id, search_query):
    escaped = re.escape(search_query.strip())
    if not escaped:
        return None
    pattern = {"$regex": escaped, "$options": "i"}
    matched = set()

    for conv in conversations_collection.find({"user_id": user_id, "title": pattern}):
        matched.add(str(conv["_id"]))

    for msg in chat_messages_collection.find({
        "user_id": user_id,
        "chat_type": "conversation",
        "content": pattern,
    }):
        cid = msg.get("conversation_id")
        if cid:
            matched.add(str(cid))

    return matched


def ensure_legacy_flat_conversation(user_id, chat_type):
    """Non-destructively copy legacy single-thread pdf/youtube chat into one conversation."""
    if not user_id or chat_type not in ("pdf", "youtube"):
        return None

    already = conversations_collection.find_one({
        "user_id": user_id,
        "chat_type": chat_type,
        "legacy_migrated": True,
    })
    if already:
        return already

    legacy_records = list(
        chat_messages_collection.find({
            "user_id": user_id,
            "chat_type": chat_type,
        }).sort("created_at", 1)
    )
    if not legacy_records:
        return None

    first_ts = _to_utc_aware(legacy_records[0].get("created_at")) or datetime.now(timezone.utc)
    last_ts = _to_utc_aware(legacy_records[-1].get("created_at")) or first_ts
    title = "Previous PDF Chat" if chat_type == "pdf" else "Previous YouTube Chat"

    conv_doc = {
        "user_id": user_id,
        "chat_type": chat_type,
        "folder_id": None,
        "video_id": None,
        "video_title": None,
        "title": title,
        "context_mode": chat_type,
        "legacy_migrated": True,
        "created_at": first_ts,
        "updated_at": last_ts,
    }
    inserted = conversations_collection.insert_one(conv_doc)
    conv_id = str(inserted.inserted_id)
    conv_doc["_id"] = inserted.inserted_id

    for record in legacy_records:
        # Skip records that are already role-based (safety guard).
        if "role" in record and "question" not in record:
            continue
        msg_ts = _to_utc_aware(record.get("created_at")) or datetime.now(timezone.utc)
        chat_messages_collection.insert_one({
            "conversation_id": conv_id,
            "user_id": user_id,
            "folder_id": None,
            "chat_type": "conversation",
            "role": "user",
            "content": record.get("question", ""),
            "context_mode": chat_type,
            "sources": {"pdf_sources": [], "youtube_sources": []},
            "created_at": msg_ts,
        })
        chat_messages_collection.insert_one({
            "conversation_id": conv_id,
            "user_id": user_id,
            "folder_id": None,
            "chat_type": "conversation",
            "role": "assistant",
            "content": record.get("answer", ""),
            "context_mode": chat_type,
            "sources": record.get("sources") or {"pdf_sources": [], "youtube_sources": []},
            "created_at": msg_ts + timedelta(microseconds=1000),
        })

    return conv_doc


def _default_workspace_handler(user_id, question, prompt_history, conversation):
    folder_id = conversation.get("folder_id", "")
    folder, folder_err = find_owned_folder(user_id, folder_id)
    if folder_err:
        return None, folder_err
    mode = conversation.get("context_mode") or DEFAULT_CHAT_MODE
    if mode not in VALID_CHAT_MODES:
        mode = DEFAULT_CHAT_MODE
    return _run_folder_rag(user_id, folder, question, mode, prompt_history)


register_chat_handler("workspace", _default_workspace_handler)


def _resolve_video_metadata(user_id, raw_video_id):
    """Look up persisted video metadata for a student's YouTube chat."""
    if not raw_video_id:
        return None, None
    if not isinstance(raw_video_id, str) or CONTROL_CHAR_PATTERN.search(raw_video_id):
        return None, None
    vid = raw_video_id.strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
        return None, None
    record = youtube_videos_collection.find_one({
        "user_id": user_id,
        "video_id": vid,
    })
    if record:
        return vid, record.get("title") or f"YouTube Lecture ({vid})"
    return vid, f"YouTube Lecture ({vid})"


# ==========================================
# UNIFIED CONVERSATION ROUTES
# ==========================================

@conversations_bp.route("", methods=["POST"])
@conv_login_required
def create_unified_conversation():
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    chat_type, type_err = _validate_chat_type(data.get("chat_type"))
    if type_err:
        return jsonify({"error": type_err}), 400

    title, title_err = validate_conversation_title(data.get("title"), "New Chat")
    if title_err:
        return jsonify({"error": title_err}), 400

    folder_id = None
    folder_name = None
    video_id = None
    video_title = None
    context_mode = chat_type

    try:
        if chat_type == "workspace":
            raw_fid = data.get("folder_id")
            if not isinstance(raw_fid, str) or not raw_fid:
                return jsonify({"error": "folder_id is required for workspace conversations."}), 400
            folder, folder_err = find_owned_folder(user_id, raw_fid)
            if folder_err:
                return folder_err
            folder_id = raw_fid
            folder_name = folder.get("name")
            context_mode, mode_err = _validate_chat_mode(data.get("context_mode"))
            if mode_err:
                return jsonify({"error": mode_err}), 400

        elif chat_type == "youtube":
            raw_vid = data.get("video_id")
            if raw_vid:
                video_id, video_title = _resolve_video_metadata(user_id, raw_vid)
                if not video_id:
                    return jsonify({"error": "Invalid YouTube video ID."}), 400
            if isinstance(data.get("video_title"), str) and data.get("video_title").strip():
                video_title = data["video_title"].strip()[:160]

        now = datetime.now(timezone.utc)
        conv_doc = {
            "user_id": user_id,
            "chat_type": chat_type,
            "folder_id": folder_id,
            "video_id": video_id,
            "video_title": video_title,
            "title": title,
            "context_mode": context_mode,
            "created_at": now,
            "updated_at": now,
        }
        inserted = conversations_collection.insert_one(conv_doc)
        conv_doc["_id"] = inserted.inserted_id

        return (
            jsonify({
                "success": True,
                "conversation": _serialize_conversation(
                    conv_doc, message_count=0, folder_name=folder_name
                ),
            }),
            201,
        )

    except PyMongoError as error:
        current_app.logger.exception("Unified create conversation failed: %s", type(error).__name__)
        return jsonify({"error": "Could not create conversation."}), 500


@conversations_bp.route("", methods=["GET"])
@conv_login_required
def list_unified_conversations():
    user_id = get_current_user_id()
    raw_type = request.args.get("chat_type")
    folder_id = (request.args.get("folder_id") or "").strip() or None
    search_query = (request.args.get("q") or "").strip()

    chat_type, type_err = _validate_chat_type(raw_type, allow_none=True)
    if type_err:
        return jsonify({"error": type_err}), 400

    try:
        folder_names = {
            str(f["_id"]): f.get("name", "Untitled Folder")
            for f in study_folders_collection.find({"user_id": user_id})
        }

        if chat_type == "workspace" and folder_id:
            _, folder_err = find_owned_folder(user_id, folder_id)
            if folder_err:
                return folder_err
            ensure_legacy_workspace_conversation(user_id, folder_id)
        elif chat_type in ("pdf", "youtube"):
            ensure_legacy_flat_conversation(user_id, chat_type)
        elif chat_type is None:
            ensure_legacy_flat_conversation(user_id, "pdf")
            ensure_legacy_flat_conversation(user_id, "youtube")
            for fid in folder_names:
                ensure_legacy_workspace_conversation(user_id, fid)

        records = list(
            conversations_collection.find({"user_id": user_id}).sort("updated_at", -1)
        )

        # Filter by effective chat_type (handles legacy workspace docs without chat_type).
        if chat_type is not None:
            records = [r for r in records if _effective_chat_type(r) == chat_type]
        if folder_id is not None:
            records = [r for r in records if r.get("folder_id") == folder_id]

        if search_query:
            matched_ids = _search_conversation_ids(user_id, search_query)
            records = [r for r in records if str(r["_id"]) in matched_ids]

        conv_ids = {str(r["_id"]) for r in records}
        counts = _get_message_counts(user_id, conv_ids)

        serialized = [
            _serialize_conversation(
                item,
                message_count=counts.get(str(item["_id"]), 0),
                folder_name=folder_names.get(item.get("folder_id")),
            )
            for item in records
        ]
        return jsonify({
            "chat_type": chat_type,
            "query": search_query,
            "conversations": serialized,
            "grouped": group_conversations(serialized),
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified list conversations failed: %s", type(error).__name__)
        return jsonify({"error": "Could not load conversations."}), 500


@conversations_bp.route("/<conversation_id>", methods=["GET"])
@conv_login_required
def get_unified_conversation(conversation_id):
    user_id = get_current_user_id()

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        folder_id = conv.get("folder_id")
        folder_name = None
        if folder_id and ObjectId.is_valid(folder_id):
            folder = study_folders_collection.find_one({
                "_id": ObjectId(folder_id),
                "user_id": user_id,
            })
            folder_name = folder.get("name") if folder else None

        messages = _get_messages(user_id, conversation_id)
        return jsonify({
            "conversation": _serialize_conversation(
                conv, message_count=len(messages), folder_name=folder_name
            ),
            "messages": [_serialize_message(m) for m in messages],
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified get conversation failed: %s", type(error).__name__)
        return jsonify({"error": "Could not load conversation."}), 500


@conversations_bp.route("/<conversation_id>", methods=["PATCH"])
@conv_login_required
def update_unified_conversation(conversation_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        ctype = _effective_chat_type(conv)
        updates = {}

        if "title" in data:
            title, title_err = validate_conversation_title(data.get("title"), "")
            if title_err:
                return jsonify({"error": title_err}), 400
            if not title:
                return jsonify({"error": "Conversation title cannot be empty."}), 400
            updates["title"] = title
            updates["updated_at"] = datetime.now(timezone.utc)

        if ctype == "workspace" and ("context_mode" in data or "mode" in data):
            raw_mode = data.get("context_mode") if "context_mode" in data else data.get("mode")
            mode, mode_err = _validate_chat_mode(raw_mode)
            if mode_err:
                return jsonify({"error": mode_err}), 400
            updates["context_mode"] = mode

        if ctype == "youtube" and "video_id" in data:
            vid, vtitle = _resolve_video_metadata(user_id, data.get("video_id"))
            if data.get("video_id") and not vid:
                return jsonify({"error": "Invalid YouTube video ID."}), 400
            updates["video_id"] = vid
            updates["video_title"] = (
                data.get("video_title").strip()[:160]
                if isinstance(data.get("video_title"), str) and data.get("video_title").strip()
                else vtitle
            )

        if not updates:
            return jsonify({"error": "No valid fields provided to update."}), 400

        conversations_collection.update_one(
            {"_id": conv["_id"], "user_id": user_id},
            {"$set": updates},
        )
        conv.update(updates)
        msg_count = len(_get_messages(user_id, conversation_id))

        return jsonify({
            "success": True,
            "conversation": _serialize_conversation(conv, message_count=msg_count),
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified update conversation failed: %s", type(error).__name__)
        return jsonify({"error": "Could not update conversation."}), 500


@conversations_bp.route("/<conversation_id>", methods=["DELETE"])
@conv_login_required
def delete_unified_conversation(conversation_id):
    user_id = get_current_user_id()

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        msg_res = chat_messages_collection.delete_many({
            "user_id": user_id,
            "chat_type": "conversation",
            "conversation_id": conversation_id,
        })
        conversations_collection.delete_one({
            "_id": conv["_id"],
            "user_id": user_id,
        })

        return jsonify({
            "success": True,
            "message": "Conversation deleted. Original study materials were preserved.",
            "removed_messages": msg_res.deleted_count,
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified delete conversation failed: %s", type(error).__name__)
        return jsonify({"error": "Could not delete conversation."}), 500


@conversations_bp.route("/<conversation_id>/clear", methods=["POST"])
@conv_login_required
def clear_unified_conversation(conversation_id):
    user_id = get_current_user_id()

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        msg_res = chat_messages_collection.delete_many({
            "user_id": user_id,
            "chat_type": "conversation",
            "conversation_id": conversation_id,
        })
        conversations_collection.update_one(
            {"_id": conv["_id"], "user_id": user_id},
            {"$set": {"updated_at": datetime.now(timezone.utc)}},
        )
        return jsonify({
            "success": True,
            "message": "Conversation cleared.",
            "removed_messages": msg_res.deleted_count,
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified clear conversation failed: %s", type(error).__name__)
        return jsonify({"error": "Could not clear conversation."}), 500


@conversations_bp.route("/<conversation_id>/messages", methods=["POST"])
@conv_login_required
def send_unified_message(conversation_id):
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

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        ctype = _effective_chat_type(conv)
        handler = _chat_handlers.get(ctype)
        if handler is None:
            return jsonify({"error": f"Chat handler for '{ctype}' is not configured."}), 503

        active_conv = dict(conv)
        mode = conv.get("context_mode") or (
            DEFAULT_CHAT_MODE if ctype == "workspace" else ctype
        )
        if ctype == "workspace":
            raw_mode = data.get("mode") if "mode" in data else data.get("context_mode")
            if raw_mode is not None and raw_mode != "":
                mode, mode_err = _validate_chat_mode(raw_mode)
                if mode_err:
                    return jsonify({"error": mode_err}), 400
            active_conv["context_mode"] = mode

        if ctype == "youtube" and data.get("video_id"):
            vid, vtitle = _resolve_video_metadata(user_id, data.get("video_id"))
            if vid:
                active_conv["video_id"] = vid
                active_conv["video_title"] = vtitle

        existing_messages = _get_messages(user_id, conversation_id)
        prompt_history = build_prompt_history_from_messages(existing_messages)

        rag_result, rag_error = handler(user_id, question, prompt_history, active_conv)
        if rag_error:
            return rag_error

        user_ts = datetime.now(timezone.utc)
        if existing_messages:
            prev_ts = _to_utc_aware(existing_messages[-1].get("created_at"))
            if prev_ts and user_ts <= prev_ts:
                user_ts = prev_ts + timedelta(microseconds=1000)
        assistant_ts = datetime.now(timezone.utc)
        if assistant_ts <= user_ts:
            assistant_ts = user_ts + timedelta(microseconds=1000)

        user_doc = {
            "conversation_id": conversation_id,
            "user_id": user_id,
            "folder_id": conv.get("folder_id"),
            "chat_type": "conversation",
            "role": "user",
            "content": question,
            "context_mode": mode,
            "sources": {"pdf_sources": [], "youtube_sources": []},
            "created_at": user_ts,
        }
        assistant_doc = {
            "conversation_id": conversation_id,
            "user_id": user_id,
            "folder_id": conv.get("folder_id"),
            "chat_type": "conversation",
            "role": "assistant",
            "content": rag_result["answer"],
            "context_mode": mode,
            "sources": rag_result["sources"],
            "created_at": assistant_ts,
        }

        user_doc["_id"] = chat_messages_collection.insert_one(user_doc).inserted_id
        assistant_doc["_id"] = chat_messages_collection.insert_one(assistant_doc).inserted_id

        updates = {"context_mode": mode, "updated_at": assistant_ts}
        current_title = (conv.get("title") or "").strip()
        if not existing_messages and (not current_title or current_title == "New Chat"):
            updates["title"] = generate_conversation_title(question)
        if ctype == "youtube" and active_conv.get("video_id"):
            updates["video_id"] = active_conv["video_id"]
            updates["video_title"] = active_conv.get("video_title")

        conversations_collection.update_one(
            {"_id": conv["_id"], "user_id": user_id},
            {"$set": updates},
        )
        conv.update(updates)

        if ctype == "workspace" and conv.get("folder_id") and ObjectId.is_valid(conv["folder_id"]):
            touch_folder(user_id, ObjectId(conv["folder_id"]))

        return jsonify({
            "conversation": _serialize_conversation(
                conv, message_count=len(existing_messages) + 2
            ),
            "user_message": _serialize_message(user_doc),
            "assistant_message": _serialize_message(assistant_doc),
            "has_evidence": rag_result.get("has_evidence", True),
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified send message DB error: %s", type(error).__name__)
        return jsonify({"error": "Database error while saving your message."}), 500

    except Exception as error:
        current_app.logger.error("Unified send message AI error: %s", type(error).__name__)
        return jsonify({"error": "AI request failed. Please try again."}), 502


@conversations_bp.route("/<conversation_id>/regenerate", methods=["POST"])
@conv_login_required
def regenerate_unified_message(conversation_id):
    user_id = get_current_user_id()
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON request body."}), 400

    try:
        conv, err = _find_owned_conversation(user_id, conversation_id)
        if err:
            return err

        ctype = _effective_chat_type(conv)
        handler = _chat_handlers.get(ctype)
        if handler is None:
            return jsonify({"error": f"Chat handler for '{ctype}' is not configured."}), 503

        active_conv = dict(conv)
        mode = conv.get("context_mode") or (
            DEFAULT_CHAT_MODE if ctype == "workspace" else ctype
        )
        if ctype == "workspace":
            raw_mode = data.get("mode") if "mode" in data else data.get("context_mode")
            if raw_mode is not None and raw_mode != "":
                mode, mode_err = _validate_chat_mode(raw_mode)
                if mode_err:
                    return jsonify({"error": mode_err}), 400
            active_conv["context_mode"] = mode

        messages = _get_messages(user_id, conversation_id)
        last_user_idx = None
        for idx in range(len(messages) - 1, -1, -1):
            if messages[idx].get("role") == "user":
                last_user_idx = idx
                break

        if last_user_idx is None:
            return jsonify({"error": "No user question found to regenerate."}), 400

        question = messages[last_user_idx].get("content", "").strip()
        if not question:
            return jsonify({"error": "Cannot regenerate an empty question."}), 400

        prior_history = build_prompt_history_from_messages(messages[:last_user_idx])
        rag_result, rag_error = handler(user_id, question, prior_history, active_conv)
        if rag_error:
            return rag_error

        existing_assistant = None
        for idx in range(last_user_idx + 1, len(messages)):
            if messages[idx].get("role") == "assistant":
                existing_assistant = messages[idx]
                break

        now = datetime.now(timezone.utc)
        if existing_assistant is not None:
            # Keep original created_at so message ordering stays deterministic.
            chat_messages_collection.update_one(
                {"_id": existing_assistant["_id"], "user_id": user_id},
                {"$set": {
                    "content": rag_result["answer"],
                    "context_mode": mode,
                    "sources": rag_result["sources"],
                }},
            )
            assistant_doc = {
                **existing_assistant,
                "content": rag_result["answer"],
                "context_mode": mode,
                "sources": rag_result["sources"],
            }
            message_count = len(messages)
        else:
            assistant_doc = {
                "conversation_id": conversation_id,
                "user_id": user_id,
                "folder_id": conv.get("folder_id"),
                "chat_type": "conversation",
                "role": "assistant",
                "content": rag_result["answer"],
                "context_mode": mode,
                "sources": rag_result["sources"],
                "created_at": now,
            }
            assistant_doc["_id"] = chat_messages_collection.insert_one(assistant_doc).inserted_id
            message_count = len(messages) + 1

        conversations_collection.update_one(
            {"_id": conv["_id"], "user_id": user_id},
            {"$set": {"context_mode": mode, "updated_at": now}},
        )
        conv["context_mode"] = mode
        conv["updated_at"] = now

        return jsonify({
            "conversation": _serialize_conversation(conv, message_count=message_count),
            "assistant_message": _serialize_message(assistant_doc),
            "has_evidence": rag_result.get("has_evidence", True),
        })

    except PyMongoError as error:
        current_app.logger.exception("Unified regenerate DB error: %s", type(error).__name__)
        return jsonify({"error": "Database error while regenerating answer."}), 500

    except Exception as error:
        current_app.logger.error("Unified regenerate AI error: %s", type(error).__name__)
        return jsonify({"error": "AI request failed. Please try again."}), 502
