import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bson import ObjectId
from flask import Flask

_mongo_stub = types.ModuleType("mongodb_client")
for name in (
    "chat_messages_collection",
    "conversations_collection",
    "documents_collection",
    "study_folders_collection",
    "study_materials_collection",
    "youtube_videos_collection",
):
    setattr(_mongo_stub, name, None)
sys.modules.setdefault("mongodb_client", _mongo_stub)

import conversations_backend
import study_workspace
from test_workspace_folders import FakeCollection


class UnifiedConversationsTestCase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(conversations_backend.conversations_bp)
        self.client = self.app.test_client()

        self.folders = FakeCollection(unique_keys=[("user_id", "name_lower")])
        self.materials = FakeCollection(
            unique_keys=[("user_id", "folder_id", "material_type", "ref_id")]
        )
        self.documents = FakeCollection()
        self.videos = FakeCollection(unique_keys=[("user_id", "video_id")])
        self.chats = FakeCollection()
        self.conversations = FakeCollection()

        self.patches = [
            patch.object(study_workspace, "study_folders_collection", self.folders),
            patch.object(study_workspace, "study_materials_collection", self.materials),
            patch.object(study_workspace, "documents_collection", self.documents),
            patch.object(study_workspace, "youtube_videos_collection", self.videos),
            patch.object(study_workspace, "chat_messages_collection", self.chats),
            patch.object(study_workspace, "conversations_collection", self.conversations),
            patch.object(conversations_backend, "study_folders_collection", self.folders),
            patch.object(conversations_backend, "youtube_videos_collection", self.videos),
            patch.object(conversations_backend, "chat_messages_collection", self.chats),
            patch.object(conversations_backend, "conversations_collection", self.conversations),
        ]
        for p in self.patches:
            p.start()

        self.pdf_calls = 0
        self.yt_calls = 0

        def fake_pdf(user_id, question, history, conv):
            self.pdf_calls += 1
            return {
                "answer": f"PDF answer #{self.pdf_calls}: Normalization removes redundancy.",
                "has_evidence": True,
                "sources": {
                    "pdf_sources": [{
                        "type": "pdf",
                        "document_id": "doc1",
                        "filename": "DBMS.pdf",
                        "page": 12,
                        "label": "DBMS.pdf — Page 12",
                        "preview": "Normalization 3NF",
                    }],
                    "youtube_sources": [],
                },
            }, None

        def fake_yt(user_id, question, history, conv):
            self.yt_calls += 1
            if not conv.get("video_id"):
                return None, ({"error": "Video required"}, 400)
            return {
                "answer": f"YT answer #{self.yt_calls}: Binary search divides sorted array.",
                "has_evidence": True,
                "sources": {
                    "pdf_sources": [],
                    "youtube_sources": [{
                        "type": "youtube",
                        "video_id": conv["video_id"],
                        "title": conv.get("video_title") or "Lecture",
                        "timestamp": "03:20",
                        "start_seconds": 200,
                        "url": f"https://www.youtube.com/watch?v={conv['video_id']}&t=200s",
                        "label": "Binary Search Lecture — 03:20",
                        "preview": "mid = (low + high) // 2",
                    }],
                },
            }, None

        conversations_backend.register_chat_handler("pdf", fake_pdf)
        conversations_backend.register_chat_handler("youtube", fake_yt)

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def test_auth_required(self):
        cid = str(ObjectId())
        for resp in [
            self.client.post("/api/conversations", json={"chat_type": "pdf"}),
            self.client.get("/api/conversations?chat_type=pdf"),
            self.client.get(f"/api/conversations/{cid}"),
            self.client.patch(f"/api/conversations/{cid}", json={"title": "X"}),
            self.client.delete(f"/api/conversations/{cid}"),
            self.client.post(f"/api/conversations/{cid}/clear"),
            self.client.post(f"/api/conversations/{cid}/messages", json={"question": "Hi"}),
            self.client.post(f"/api/conversations/{cid}/regenerate"),
        ]:
            self.assertEqual(resp.status_code, 401)

    def test_pdf_and_youtube_separate_contexts_search_rename_regen_delete(self):
        self.login_as("user_a")
        self.videos.insert_one({
            "user_id": "user_a",
            "video_id": "vidBS123456",
            "title": "Binary Search Lecture",
            "url": "https://www.youtube.com/watch?v=vidBS123456",
        })

        # Create PDF chat & YouTube chat
        pdf_conv = self.client.post(
            "/api/conversations", json={"chat_type": "pdf"}
        ).get_json()["conversation"]
        yt_conv = self.client.post(
            "/api/conversations", json={"chat_type": "youtube", "video_id": "vidBS123456"}
        ).get_json()["conversation"]
        self.assertEqual(yt_conv["video_title"], "Binary Search Lecture")

        # Send first message in each -> auto-titles!
        pdf_m = self.client.post(
            f"/api/conversations/{pdf_conv['id']}/messages",
            json={"question": "What is normalization?"},
        ).get_json()
        self.assertEqual(pdf_m["conversation"]["title"], "Normalization")
        self.assertEqual(pdf_m["assistant_message"]["sources"]["pdf_sources"][0]["page"], 12)

        yt_m = self.client.post(
            f"/api/conversations/{yt_conv['id']}/messages",
            json={"question": "Explain binary search."},
        ).get_json()
        self.assertEqual(yt_m["conversation"]["title"], "Binary Search")
        self.assertEqual(yt_m["assistant_message"]["sources"]["youtube_sources"][0]["timestamp"], "03:20")

        # Filtering by chat_type never mixes PDF and YouTube chats
        pdf_list = self.client.get("/api/conversations?chat_type=pdf").get_json()["conversations"]
        yt_list = self.client.get("/api/conversations?chat_type=youtube").get_json()["conversations"]
        self.assertEqual([c["id"] for c in pdf_list], [pdf_conv["id"]])
        self.assertEqual([c["id"] for c in yt_list], [yt_conv["id"]])

        # Search scoped to chat_type works on content & title
        s_pdf = self.client.get("/api/conversations?chat_type=pdf&q=redundancy").get_json()["conversations"]
        self.assertEqual([c["id"] for c in s_pdf], [pdf_conv["id"]])
        s_yt_miss = self.client.get("/api/conversations?chat_type=youtube&q=redundancy").get_json()["conversations"]
        self.assertEqual(s_yt_miss, [])

        # Regenerate PDF answer replaces in place without duplicating user prompt
        regen = self.client.post(f"/api/conversations/{pdf_conv['id']}/regenerate", json={}).get_json()
        self.assertIn("PDF answer #2", regen["assistant_message"]["content"])
        detail = self.client.get(f"/api/conversations/{pdf_conv['id']}").get_json()
        self.assertEqual(len(detail["messages"]), 2)

        # Rename & delete PDF chat preserves YouTube chat and video record
        self.assertEqual(
            self.client.patch(f"/api/conversations/{pdf_conv['id']}", json={"title": "3NF Notes"}).status_code,
            200,
        )
        self.assertEqual(self.client.delete(f"/api/conversations/{pdf_conv['id']}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/conversations/{yt_conv['id']}").status_code, 200)
        self.assertEqual(len(self.videos.docs), 1)

    def test_legacy_bridges_and_workspace_backward_compat_and_user_isolation(self):
        self.login_as("user_a")
        folder_id = str(self.folders.insert_one({
            "user_id": "user_a", "name": "DBMS", "name_lower": "dbms",
            "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc),
        }).inserted_id)

        # Seed legacy PDF chat, legacy YouTube chat, and pre-upgrade workspace conv lacking chat_type
        self.chats.insert_one({
            "user_id": "user_a", "chat_type": "pdf",
            "question": "Legacy PDF Q", "answer": "Legacy PDF A",
            "created_at": datetime.now(timezone.utc) - timedelta(days=1),
        })
        self.chats.insert_one({
            "user_id": "user_a", "chat_type": "youtube",
            "question": "Legacy YT Q", "answer": "Legacy YT A",
            "created_at": datetime.now(timezone.utc) - timedelta(days=3),
        })
        ws_old_id = str(self.conversations.insert_one({
            "user_id": "user_a", "folder_id": folder_id,
            "title": "Existing Workspace Thread", "context_mode": "both",
            "created_at": datetime.now(timezone.utc), "updated_at": datetime.now(timezone.utc),
        }).inserted_id)

        pdf_res = self.client.get("/api/conversations?chat_type=pdf").get_json()
        self.assertEqual(len(pdf_res["conversations"]), 1)
        self.assertEqual(pdf_res["conversations"][0]["title"], "Previous PDF Chat")
        self.assertEqual(len(pdf_res["grouped"]["yesterday"]), 1)

        yt_res = self.client.get("/api/conversations?chat_type=youtube").get_json()
        self.assertEqual(len(yt_res["conversations"]), 1)
        self.assertEqual(yt_res["conversations"][0]["title"], "Previous YouTube Chat")
        self.assertEqual(len(yt_res["grouped"]["previous_7_days"]), 1)

        ws_res = self.client.get(f"/api/conversations?chat_type=workspace&folder_id={folder_id}").get_json()
        self.assertEqual([c["id"] for c in ws_res["conversations"]], [ws_old_id])

        # Idempotent re-fetch does not duplicate legacy migrations
        self.assertEqual(len(self.client.get("/api/conversations?chat_type=pdf").get_json()["conversations"]), 1)
        self.assertEqual(len(self.client.get("/api/conversations?chat_type=youtube").get_json()["conversations"]), 1)

        # Cross-user isolation
        self.login_as("user_b")
        self.assertEqual(self.client.get("/api/conversations").get_json()["conversations"], [])
        self.assertEqual(self.client.get(f"/api/conversations/{ws_old_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/conversations/{ws_old_id}").status_code, 404)
        self.assertEqual(
            self.client.post("/api/conversations", json={"chat_type": "workspace", "folder_id": folder_id}).status_code,
            404,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
