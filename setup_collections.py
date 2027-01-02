
from mongodb_client import (
    db,
    documents_collection,
    chat_messages_collection,
    user_activity_collection
)

# Create collections if they do not already exist.
for collection in [
    documents_collection,
    chat_messages_collection,
    user_activity_collection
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
user_activity_collection.create_index("last_seen")

print("Student data collections created successfully!")
print("Collections:", sorted(db.list_collection_names()))
