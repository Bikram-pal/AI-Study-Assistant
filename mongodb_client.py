
import os
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.server_api import ServerApi

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI")
DATABASE_NAME = os.getenv(
    "MONGODB_DATABASE",
    "ai_study_assistant"
)

if not MONGODB_URI:
    raise RuntimeError("MONGODB_URI is missing from .env")

client = MongoClient(
    MONGODB_URI,
    server_api=ServerApi("1"),
    serverSelectionTimeoutMS=10000
)

db = client[DATABASE_NAME]

users_collection = db["users"]
auth_rate_limits_collection = db["auth_rate_limits"]
documents_collection = db["documents"]
chat_messages_collection = db["chat_messages"]
user_activity_collection = db["user_activity"]
study_folders_collection = db["study_folders"]
study_materials_collection = db["study_materials"]
youtube_videos_collection = db["youtube_videos"]
conversations_collection = db["conversations"]


def test_connection():
    try:
        client.admin.command("ping")
        print("MongoDB connection successful!")
        print("Database:", DATABASE_NAME)
        print("MongoDB is responding correctly.")
        return True

    except Exception as error:
        print("MongoDB connection failed.")
        print("Error type:", type(error).__name__)
        print("Check your connection settings and Atlas network access.")
        return False
