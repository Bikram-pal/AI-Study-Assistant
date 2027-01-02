
from datetime import datetime, timezone

from bson import ObjectId

from mongodb_client import chat_messages_collection


MAX_HISTORY = 8

CHAT_TYPES = {
    "pdf_history": "pdf",
    "youtube_history": "youtube"
}


def get_history(user_id, key):
    chat_type = CHAT_TYPES.get(key)

    if not user_id or not chat_type:
        return []

    records = list(
        chat_messages_collection.find({
            "user_id": user_id,
            "chat_type": chat_type
        })
        .sort("created_at", -1)
        .limit(MAX_HISTORY)
    )

    records.reverse()

    return [
        {
            "question": item["question"],
            "answer": item["answer"]
        }
        for item in records
    ]


def save_history(user_id, key, history):
    chat_type = CHAT_TYPES.get(key)

    if not user_id or not chat_type or not history:
        return

    latest = history[-1]

    chat_messages_collection.insert_one({
        "user_id": user_id,
        "chat_type": chat_type,
        "question": latest["question"],
        "answer": latest["answer"],
        "created_at": datetime.now(timezone.utc)
    })


def clear_history(user_id, key):
    chat_type = CHAT_TYPES.get(key)

    if not user_id or not chat_type:
        return

    chat_messages_collection.delete_many({
        "user_id": user_id,
        "chat_type": chat_type
    })
