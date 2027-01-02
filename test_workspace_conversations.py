import sys
import types
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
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


class FakeEmbeddingModel:
    def encode(self, texts, convert_to_numpy=True, normalize_embeddings=True, show_progress_bar=False):
        vectors = []
        for text in texts:
            lower = text.lower()
            v = np.array([
                float(lower.count("functional") + lower.count("dependency") + lower.count("bcnf")),
                float(lower.count("pointer") + lower.count("array")),
                0.05,
            ], dtype="float32")
            norm = np.linalg.norm(v)
            vectors.append(v / norm if norm else v)
        return np.vstack(vectors)


class FakePDFStore:
    def __init__(self, chunks):
        self.chunks = chunks
        self.model = FakeEmbeddingModel()

    def search_documents(self, question, allowed_document_ids, top_k=5):
        allowed = {str(x) for x in allowed_document_ids}
        scoped = [c for c in self.chunks if str(c["document_id"]) in allowed]
        if not scoped:
            return []
        q_vec = self.model.encode([question])[0]
        c_vecs = self.model.encode([c["text"] for c in scoped])
        scores = c_vecs @ q_vec
        ranked = [{**chunk, "score": float(s)} for chunk, s in zip(scoped, scores)]
        ranked.sort(key=lambda item: item["score"], reverse=True)
        return ranked[:top_k]


_rag_stub = types.ModuleType("rag")
_rag_stub.embedding_model = FakeEmbeddingModel()
sys.modules.setdefault("rag", _rag_stub)

import study_workspace
from test_workspace_folders import FakeCollection
from youtube_store import YouTubeStore


class FakeGroqClient:
    def __init__(self):
        self.response_text = "Functional dependency answer (DBMS.pdf — Page 24)."
        self.should_raise = None
        self.last_prompt = ""
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        if self.should_raise:
            raise self.should_raise
        messages = kwargs.get("messages", [])
        self.last_prompt = messages[-1]["content"] if messages else ""
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.response_text))]
        )


class WorkspaceConversationsTestCase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret-key"
        self.app.register_blueprint(study_workspace.workspace_bp)
        self.client = self.app.test_client()

        self.folders = FakeCollection(unique_keys=[("user_id", "name_lower")])
        self.materials = FakeCollection(
            unique_keys=[("user_id", "folder_id", "material_type", "ref_id")]
        )
        self.documents = FakeCollection()
        self.videos = FakeCollection(unique_keys=[("user_id", "video_id")])
        self.chats = FakeCollection()
        self.conversations = FakeCollection()

        self.dbms_pdf_id = str(
            self.documents.insert_one({
                "user_id": "user_a",
                "filename": "DBMS.pdf",
                "chunks": 1,
                "uploaded_at": datetime.now(timezone.utc),
            }).inserted_id
        )
        self.pdf_store = FakePDFStore([
            {
                "document_id": self.dbms_pdf_id,
                "filename": "DBMS.pdf",
                "page": 24,
                "text": "A functional dependency defines a constraint between attributes.",
            }
        ])
        self.yt_store = YouTubeStore(model=FakeEmbeddingModel())
        self.yt_store.add_transcript(
            "functional dependency and bcnf lecture",
            "vidDBMS1234",
            segments=[{"text": "functional dependency and bcnf lecture", "start": 515.0, "duration": 5.0}],
            title="DBMS Lecture 1",
        )
        self.dbms_yt_id = str(
            self.videos.insert_one({
                "user_id": "user_a",
                "video_id": "vidDBMS1234",
                "url": "https://www.youtube.com/watch?v=vidDBMS1234",
                "title": "DBMS Lecture 1",
                "language": "English",
                "language_code": "en",
                "segments": [{"text": "functional dependency and bcnf lecture", "start": 515.0, "duration": 5.0}],
                "transcript": "functional dependency and bcnf lecture",
                "chunks": 1,
            }).inserted_id
        )

        self.groq = FakeGroqClient()
        study_workspace.set_workspace_providers(
            pdf_store_provider=lambda: self.pdf_store,
            youtube_store_provider=lambda: self.yt_store,
            groq_client=self.groq,
        )

        self.patches = [
            patch.object(study_workspace, "study_folders_collection", self.folders),
            patch.object(study_workspace, "study_materials_collection", self.materials),
            patch.object(study_workspace, "documents_collection", self.documents),
            patch.object(study_workspace, "youtube_videos_collection", self.videos),
            patch.object(study_workspace, "chat_messages_collection", self.chats),
            patch.object(study_workspace, "conversations_collection", self.conversations),
        ]
        for active_patch in self.patches:
            active_patch.start()

    def tearDown(self):
        study_workspace._pdf_store_provider = None
        study_workspace._youtube_store_provider = None
        study_workspace._groq_client = None
        for active_patch in self.patches:
            active_patch.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def create_dbms_folder(self):
        self.login_as("user_a")
        fid = self.client.post(
            "/api/workspace/folders", json={"name": "DBMS"}
        ).get_json()["folder"]["id"]
        self.client.post(
            f"/api/workspace/folders/{fid}/materials/pdf",
            json={"document_id": self.dbms_pdf_id},
        )
        self.client.post(
            f"/api/workspace/folders/{fid}/materials/youtube",
            json={"video_record_id": self.dbms_yt_id},
        )
        return fid

    def test_requires_authentication(self):
        fid = str(ObjectId())
        cid = str(ObjectId())
        responses = [
            self.client.post(f"/api/workspace/folders/{fid}/conversations", json={}),
            self.client.get(f"/api/workspace/folders/{fid}/conversations"),
            self.client.get("/api/workspace/conversations"),
            self.client.get(f"/api/workspace/conversations/{cid}"),
            self.client.post(f"/api/workspace/conversations/{cid}/messages", json={"question": "Hi"}),
        ]
        for resp in responses:
            self.assertEqual(resp.status_code, 401)

    def test_create_list_send_and_restore_independent_conversations(self):
        folder_id = self.create_dbms_folder()

        # Create two independent conversations in the same folder
        c1_resp = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations", json={}
        )
        self.assertEqual(c1_resp.status_code, 201)
        c1 = c1_resp.get_json()["conversation"]
        self.assertEqual(c1["title"], "New Chat")
        self.assertEqual(c1["context_mode"], "both")

        c2_resp = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations",
            json={"title": "Normalization", "context_mode": "youtube"},
        )
        self.assertEqual(c2_resp.status_code, 201)
        c2 = c2_resp.get_json()["conversation"]
        self.assertNotEqual(c1["id"], c2["id"])

        # Send a message in conversation 1 (default both mode)
        m1 = self.client.post(
            f"/api/workspace/conversations/{c1['id']}/messages",
            json={"question": "What is functional dependency?"},
        )
        self.assertEqual(m1.status_code, 200)
        body = m1.get_json()
        self.assertEqual(body["user_message"]["role"], "user")
        self.assertEqual(body["assistant_message"]["role"], "assistant")
        self.assertEqual(len(body["assistant_message"]["sources"]["pdf_sources"]), 1)
        self.assertEqual(len(body["assistant_message"]["sources"]["youtube_sources"]), 1)

        # Send a message in conversation 2 (youtube mode)
        m2 = self.client.post(
            f"/api/workspace/conversations/{c2['id']}/messages",
            json={"question": "Explain functional dependency and bcnf"},
        )
        self.assertEqual(m2.status_code, 200)
        self.assertEqual(m2.get_json()["assistant_message"]["sources"]["pdf_sources"], [])
        self.assertEqual(len(m2.get_json()["assistant_message"]["sources"]["youtube_sources"]), 1)

        # Restoring c1 shows ONLY c1's 2 messages
        d1 = self.client.get(f"/api/workspace/conversations/{c1['id']}").get_json()
        self.assertEqual(len(d1["messages"]), 2)
        self.assertEqual(d1["messages"][0]["content"], "What is functional dependency?")

        # Folder and global listings return accurate message counts & folder_name
        folder_list = self.client.get(f"/api/workspace/folders/{folder_id}/conversations").get_json()["conversations"]
        self.assertEqual(len(folder_list), 2)
        self.assertTrue(all(item["message_count"] == 2 for item in folder_list))

        all_list = self.client.get("/api/workspace/conversations").get_json()["conversations"]
        self.assertEqual(len(all_list), 2)
        self.assertTrue(all(item["folder_name"] == "DBMS" for item in all_list))

    def test_isolation_and_groq_error_does_not_leave_orphan_message(self):
        folder_id = self.create_dbms_folder()
        conv_id = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations", json={}
        ).get_json()["conversation"]["id"]

        # Groq failure returns 502 and persists zero orphaned user messages
        self.groq.should_raise = RuntimeError("Temporary failure")
        fail_resp = self.client.post(
            f"/api/workspace/conversations/{conv_id}/messages",
            json={"question": "What is functional dependency?"},
        )
        self.assertEqual(fail_resp.status_code, 502)
        self.assertEqual(len(self.chats.docs), 0)

        # Another user cannot read, list, or send into User A's conversation
        self.login_as("user_b")
        self.assertEqual(self.client.get(f"/api/workspace/conversations/{conv_id}").status_code, 404)
        self.assertEqual(
            self.client.post(
                f"/api/workspace/conversations/{conv_id}/messages",
                json={"question": "Steal"},
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get("/api/workspace/conversations").get_json()["conversations"], [])

        # Deleting User A's folder removes conversations & folder messages but preserves originals
        self.login_as("user_a")
        del_resp = self.client.delete(f"/api/workspace/folders/{folder_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.get_json()["removed_conversations"], 1)
        self.assertEqual(len(self.documents.docs), 1)
        self.assertEqual(len(self.videos.docs), 1)

    def test_date_grouping_and_legacy_workspace_chat_bridge(self):
        from datetime import timedelta

        now = datetime(2027, 1, 10, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(study_workspace.classify_conversation_group(now - timedelta(hours=2), now), "today")
        self.assertEqual(study_workspace.classify_conversation_group(now - timedelta(days=1), now), "yesterday")
        self.assertEqual(study_workspace.classify_conversation_group(now - timedelta(days=4), now), "previous_7_days")
        self.assertEqual(study_workspace.classify_conversation_group(now - timedelta(days=15), now), "older")
        # Naive UTC datetime support (PyMongo default)
        naive_today = datetime(2027, 1, 10, 9, 0)
        self.assertEqual(study_workspace.classify_conversation_group(naive_today, now), "today")

        folder_id = self.create_dbms_folder()
        # Seed a legacy flat workspace message (pre-upgrade format)
        legacy_sources = {
            "pdf_sources": [{"type": "pdf", "document_id": self.dbms_pdf_id, "filename": "DBMS.pdf", "page": 24, "label": "DBMS.pdf — Page 24", "preview": "FD def"}],
            "youtube_sources": [],
        }
        self.chats.insert_one({
            "user_id": "user_a",
            "chat_type": "workspace",
            "folder_id": folder_id,
            "mode": "assignment",
            "question": "Legacy FD question?",
            "answer": "Legacy FD answer.",
            "sources": legacy_sources,
            "created_at": datetime.now(timezone.utc) - timedelta(days=2),
        })

        # Listing folder conversations non-destructively bridges it once
        res1 = self.client.get(f"/api/workspace/folders/{folder_id}/conversations").get_json()
        self.assertEqual(len(res1["conversations"]), 1)
        self.assertEqual(res1["conversations"][0]["title"], "Previous Folder Chat")
        self.assertEqual(len(res1["grouped"]["previous_7_days"]), 1)

        # Calling list again is idempotent (no duplicate migration)
        res2 = self.client.get(f"/api/workspace/folders/{folder_id}/conversations").get_json()
        self.assertEqual(len(res2["conversations"]), 1)

        # Original legacy doc is untouched & restored messages include citations
        legacy_remaining = [d for d in self.chats.docs if d.get("chat_type") == "workspace"]
        self.assertEqual(len(legacy_remaining), 1)
        conv_id = res1["conversations"][0]["id"]
        detail = self.client.get(f"/api/workspace/conversations/{conv_id}").get_json()
        self.assertEqual(len(detail["messages"]), 2)
        self.assertEqual(detail["messages"][1]["sources"]["pdf_sources"][0]["page"], 24)

        # Starting a New Chat preserves Previous Folder Chat
        new_chat = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations", json={}
        ).get_json()["conversation"]
        self.assertEqual(new_chat["context_mode"], "both")
        res3 = self.client.get(f"/api/workspace/folders/{folder_id}/conversations").get_json()
        self.assertEqual(len(res3["conversations"]), 2)
        self.assertEqual(len(res3["grouped"]["today"]), 1)
        self.assertEqual(len(res3["grouped"]["previous_7_days"]), 1)

    def test_auto_title_generation(self):
        self.assertEqual(
            study_workspace.generate_conversation_title("What is functional dependency?"),
            "Functional Dependency",
        )
        self.assertEqual(
            study_workspace.generate_conversation_title("Explain binary search with an example."),
            "Binary Search Explanation",
        )
        self.assertEqual(
            study_workspace.generate_conversation_title("   "),
            "New Chat",
        )
        self.assertEqual(
            study_workspace.generate_conversation_title("What is BCNF normalization?"),
            "BCNF Normalization",
        )

    def test_auto_title_rename_search_delete_clear_and_regenerate(self):
        folder_id = self.create_dbms_folder()

        # Create two chats; first question auto-titles the first chat
        c1_id = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations", json={}
        ).get_json()["conversation"]["id"]
        m1 = self.client.post(
            f"/api/workspace/conversations/{c1_id}/messages",
            json={"question": "What is functional dependency?"},
        ).get_json()
        self.assertEqual(m1["conversation"]["title"], "Functional Dependency")

        # Second question must NOT overwrite the auto-title
        m1_b = self.client.post(
            f"/api/workspace/conversations/{c1_id}/messages",
            json={"question": "Give more functional dependency details"},
        ).get_json()
        self.assertEqual(m1_b["conversation"]["title"], "Functional Dependency")

        c2_id = self.client.post(
            f"/api/workspace/folders/{folder_id}/conversations",
            json={"title": "Normalization"},
        ).get_json()["conversation"]["id"]
        self.groq.response_text = "BCNF removes transitive redundancy (DBMS.pdf — Page 24)."
        self.client.post(
            f"/api/workspace/conversations/{c2_id}/messages",
            json={"question": "Explain BCNF"},
        )

        # Rename conversation
        ren = self.client.patch(
            f"/api/workspace/conversations/{c1_id}",
            json={"title": "FD Deep Dive"},
        )
        self.assertEqual(ren.status_code, 200)
        self.assertEqual(ren.get_json()["conversation"]["title"], "FD Deep Dive")

        # Invalid rename rejected
        self.assertEqual(
            self.client.patch(f"/api/workspace/conversations/{c1_id}", json={"title": "   "}).status_code,
            400,
        )

        # Search by title
        s_title = self.client.get(
            f"/api/workspace/folders/{folder_id}/conversations?q=Deep%20Dive"
        ).get_json()["conversations"]
        self.assertEqual([c["id"] for c in s_title], [c1_id])

        # Search by assistant message content across all conversations
        s_content = self.client.get(
            "/api/workspace/conversations?q=transitive%20redundancy"
        ).get_json()["conversations"]
        self.assertEqual([c["id"] for c in s_content], [c2_id])

        # Search by user question with regex metacharacters safely escaped
        s_regex = self.client.get(
            "/api/workspace/conversations?q=dependency%3F"
        ).get_json()["conversations"]
        self.assertEqual([c["id"] for c in s_regex], [c1_id])

        # Regenerate replaces latest assistant answer WITHOUT duplicating user prompt
        before_count = len(
            self.client.get(f"/api/workspace/conversations/{c1_id}").get_json()["messages"]
        )
        self.assertEqual(before_count, 4)
        self.groq.response_text = "Regenerated FD explanation (DBMS.pdf — Page 24)."
        regen = self.client.post(
            f"/api/workspace/conversations/{c1_id}/regenerate",
            json={"mode": "assignment"},
        )
        self.assertEqual(regen.status_code, 200)
        after_msgs = self.client.get(f"/api/workspace/conversations/{c1_id}").get_json()["messages"]
        self.assertEqual(len(after_msgs), 4)
        self.assertEqual(after_msgs[-1]["content"], "Regenerated FD explanation (DBMS.pdf — Page 24).")
        self.assertEqual(after_msgs[-1]["sources"]["youtube_sources"], [])

        # Failed regenerate preserves existing answer cleanly
        self.groq.should_raise = RuntimeError("Timeout")
        bad_regen = self.client.post(f"/api/workspace/conversations/{c1_id}/regenerate", json={})
        self.assertEqual(bad_regen.status_code, 502)
        self.groq.should_raise = None
        still_msgs = self.client.get(f"/api/workspace/conversations/{c1_id}").get_json()["messages"]
        self.assertEqual(still_msgs[-1]["content"], "Regenerated FD explanation (DBMS.pdf — Page 24).")

        # Cross-user security checks on PATCH, DELETE, clear, regenerate
        self.login_as("user_b")
        self.assertEqual(
            self.client.patch(f"/api/workspace/conversations/{c1_id}", json={"title": "Hacked"}).status_code,
            404,
        )
        self.assertEqual(self.client.delete(f"/api/workspace/conversations/{c1_id}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/workspace/conversations/{c1_id}/clear").status_code, 404)
        self.assertEqual(self.client.post(f"/api/workspace/conversations/{c1_id}/regenerate").status_code, 404)
        self.assertEqual(
            self.client.get("/api/workspace/conversations?q=FD").get_json()["conversations"],
            [],
        )

        # Clear conversation keeps conversation doc and removes only its messages
        self.login_as("user_a")
        clr = self.client.post(f"/api/workspace/conversations/{c1_id}/clear")
        self.assertEqual(clr.status_code, 200)
        self.assertEqual(clr.get_json()["removed_messages"], 4)
        c1_after_clear = self.client.get(f"/api/workspace/conversations/{c1_id}").get_json()
        self.assertEqual(c1_after_clear["messages"], [])
        self.assertEqual(c1_after_clear["conversation"]["title"], "FD Deep Dive")

        # Delete c1 preserves folder, c2, PDFs, and YouTube videos
        d1 = self.client.delete(f"/api/workspace/conversations/{c1_id}")
        self.assertEqual(d1.status_code, 200)
        self.assertEqual(self.client.get(f"/api/workspace/conversations/{c1_id}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/workspace/conversations/{c2_id}").status_code, 200)
        self.assertEqual(len(self.folders.docs), 1)
        self.assertEqual(len(self.documents.docs), 1)
        self.assertEqual(len(self.videos.docs), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
