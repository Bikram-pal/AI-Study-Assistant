
from mongodb_client import (
    db,
    documents_collection,
    chat_messages_collection,
    user_activity_collection,
    study_folders_collection,
    study_materials_collection,
    youtube_videos_collection,
    conversations_collection
)

# Create collections if they do not already exist.
for collection in [
    documents_collection,
    chat_messages_collection,
    user_activity_collection,
    study_folders_collection,
    study_materials_collection,
    youtube_videos_collection,
    conversations_collection
]:
    if collection.name not in db.list_collection_names():
        db.create_collection(collection.name)

# Useful indexes for student-specific queries.
documents_collection.create_index("user_id")
chat_messages_collection.create_index([
    ("user_id", 1),
    ("chat_type", 1),
    ("created_at", 1)
])
chat_messages_collection.create_index([
    ("user_id", 1),
    ("chat_type", 1),
    ("folder_id", 1),
    ("created_at", 1)
])
user_activity_collection.create_index("last_seen")

# Study Workspace indexes.
study_folders_collection.create_index([
    ("user_id", 1),
    ("created_at", -1)
])
study_folders_collection.create_index(
    [("user_id", 1), ("name_lower", 1)],
    unique=True
)

study_materials_collection.create_index([
    ("user_id", 1),
    ("folder_id", 1)
])
study_materials_collection.create_index(
    [
        ("user_id", 1),
        ("folder_id", 1),
        ("material_type", 1),
        ("ref_id", 1)
    ],
    unique=True
)

youtube_videos_collection.create_index(
    [("user_id", 1), ("video_id", 1)],
    unique=True
)

# ChatGPT-style Conversations indexes (non-destructive, additive).
conversations_collection.create_index([
    ("user_id", 1),
    ("folder_id", 1),
    ("updated_at", -1)
])
conversations_collection.create_index([
    ("user_id", 1),
    ("chat_type", 1),
    ("updated_at", -1)
])
conversations_collection.create_index([
    ("user_id", 1),
    ("updated_at", -1)
])
chat_messages_collection.create_index([
    ("user_id", 1),
    ("conversation_id", 1),
    ("created_at", 1)
])
chat_messages_collection.create_index([
    ("user_id", 1),
    ("chat_type", 1),
    ("created_at", -1)
])

print("Student data collections created successfully!")
print("Collections:", sorted(db.list_collection_names()))
