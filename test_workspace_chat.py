import sys
import types
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from bson import ObjectId
from flask import Flask

# Stub mongodb_client and rag.embedding_model so tests run offline and instantly.
_mongo_stub = types.ModuleType("mongodb_client")
_mongo_stub.chat_messages_collection = None
_mongo_stub.documents_collection = None
_mongo_stub.study_folders_collection = None
_mongo_stub.study_materials_collection = None
_mongo_stub.youtube_videos_collection = None
_mongo_stub.conversations_collection = None
sys.modules.setdefault("mongodb_client", _mongo_stub)


class FakeEmbeddingModel:
    def encode(self, texts, convert_to_numpy=True, normalize_embeddings=True, show_progress_bar=False):
        vectors = []
        for text in texts:
            lower = text.lower()
            v = np.array([
                float(lower.count("functional") + lower.count("dependency") + lower.count("fd")),
                float(lower.count("pointer") + lower.count("array")),
                float(lower.count("cooking") + lower.count("recipe")),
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
        ranked = []
        for chunk, s in zip(scoped, scores):
            ranked.append({**chunk, "score": float(s)})
        ranked.sort(key=lambda item: item["score"], reverse=True)
        return ranked[:top_k]


_rag_stub = types.ModuleType("rag")
_rag_stub.embedding_model = FakeEmbeddingModel()
sys.modules.setdefault("rag", _rag_stub)

import study_workspace
from test_workspace_folders import FakeCollection
from youtube_store import YouTubeStore


class FakeGroqClient:
    def __init__(self, response_text="Sample grounded answer."):
        self.response_text = response_text
        self.should_raise = None
        self.last_prompt = None
        self.calls = 0
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls += 1
        if self.should_raise:
            raise self.should_raise
        messages = kwargs.get("messages", [])
        self.last_prompt = messages[-1]["content"] if messages else ""
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=self.response_text)
                )
            ]
        )


class WorkspaceChatTestCase(unittest.TestCase):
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

        self.dbms_pdf_id = str(
            self.documents.insert_one({
                "user_id": "user_a",
                "filename": "DBMS_Assignment.pdf",
                "chunks": 1,
                "uploaded_at": datetime.now(timezone.utc),
            }).inserted_id
        )
        self.dsa_pdf_id = str(
            self.documents.insert_one({
                "user_id": "user_a",
                "filename": "DSA_Assignment.pdf",
                "chunks": 1,
                "uploaded_at": datetime.now(timezone.utc),
            }).inserted_id
        )

        self.pdf_store = FakePDFStore([
            {
                "document_id": self.dbms_pdf_id,
                "filename": "DBMS_Assignment.pdf",
                "page": 24,
                "text": "A functional dependency X -> Y means X determines Y in DBMS.",
            },
            {
                "document_id": self.dsa_pdf_id,
                "filename": "DSA_Assignment.pdf",
                "page": 3,
                "text": "Two pointer technique scans a sorted array from both ends.",
            },
        ])

        self.yt_store = YouTubeStore(model=FakeEmbeddingModel())
        self.dbms_yt_segments = [
            {
                "text": "functional dependency is a constraint between attributes",
                "start": 515.0,
                "duration": 5.0,
            }
        ]
        self.dsa_yt_segments = [
            {
                "text": "two pointer algorithm solves pair sum on sorted array",
                "start": 120.0,
                "duration": 5.0,
            }
        ]
        self.yt_store.add_transcript(
            self.dbms_yt_segments[0]["text"],
            "vidDBMS1234",
            segments=self.dbms_yt_segments,
            title="DBMS Lecture 1",
        )
        self.yt_store.add_transcript(
            self.dsa_yt_segments[0]["text"],
            "vidDSA12345",
            segments=self.dsa_yt_segments,
            title="DSA Two Pointers",
        )

        self.dbms_yt_record_id = str(
            self.videos.insert_one({
                "user_id": "user_a",
                "video_id": "vidDBMS1234",
                "url": "https://www.youtube.com/watch?v=vidDBMS1234",
                "title": "DBMS Lecture 1",
                "segments": self.dbms_yt_segments,
                "transcript": self.dbms_yt_segments[0]["text"],
                "chunks": 1,
            }).inserted_id
        )
        self.dsa_yt_record_id = str(
            self.videos.insert_one({
                "user_id": "user_a",
                "video_id": "vidDSA12345",
                "url": "https://www.youtube.com/watch?v=vidDSA12345",
                "title": "DSA Two Pointers",
                "segments": self.dsa_yt_segments,
                "transcript": self.dsa_yt_segments[0]["text"],
                "chunks": 1,
            }).inserted_id
        )

        self.groq = FakeGroqClient(
            "In DBMS_Assignment.pdf — Page 24, FD means X determines Y. "
            "In DBMS Lecture 1 — 08:35, FD is described as a constraint."
        )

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
        ]
        for active_patch in self.patches:
            active_patch.start()

    def tearDown(self):
        study_workspace.set_workspace_providers(
            pdf_store_provider=None,
            youtube_store_provider=None,
            groq_client=None,
        )
        study_workspace._pdf_store_provider = None
        study_workspace._youtube_store_provider = None
        study_workspace._groq_client = None
        for active_patch in self.patches:
            active_patch.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def setup_dbms_and_dsa_folders(self):
        self.login_as("user_a")
        dbms_id = self.client.post(
            "/api/workspace/folders", json={"name": "DBMS"}
        ).get_json()["folder"]["id"]
        dsa_id = self.client.post(
            "/api/workspace/folders", json={"name": "Data Structures"}
        ).get_json()["folder"]["id"]

        self.client.post(
            f"/api/workspace/folders/{dbms_id}/materials/pdf",
            json={"document_id": self.dbms_pdf_id},
        )
        self.client.post(
            f"/api/workspace/folders/{dbms_id}/materials/youtube",
            json={"video_record_id": self.dbms_yt_record_id},
        )
        self.client.post(
            f"/api/workspace/folders/{dsa_id}/materials/pdf",
            json={"document_id": self.dsa_pdf_id},
        )
        self.client.post(
            f"/api/workspace/folders/{dsa_id}/materials/youtube",
            json={"video_record_id": self.dsa_yt_record_id},
        )
        return dbms_id, dsa_id

    def test_auth_and_validation(self):
        fid = str(ObjectId())
        self.assertEqual(self.client.get(f"/api/workspace/folders/{fid}/chat/history").status_code, 401)
        self.assertEqual(self.client.post(f"/api/workspace/folders/{fid}/chat", json={"question": "Hi"}).status_code, 401)
        self.assertEqual(self.client.post(f"/api/workspace/folders/{fid}/chat/clear").status_code, 401)

        dbms_id, _ = self.setup_dbms_and_dsa_folders()
        self.assertEqual(
            self.client.post(f"/api/workspace/folders/{dbms_id}/chat", json={"question": "   "}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                f"/api/workspace/folders/{dbms_id}/chat",
                json={"question": "What is FD?", "mode": "invalid"},
            ).status_code,
            400,
        )

    def test_both_mode_default_and_folder_scoping(self):
        dbms_id, _ = self.setup_dbms_and_dsa_folders()

        # Mode omitted -> defaults to "both"
        resp = self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "Compare functional dependency in my assignment and lecture"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["mode"], "both")
        self.assertTrue(body["has_evidence"])

        # Both PDF and YouTube citations present with exact formatting
        pdf_sources = body["sources"]["pdf_sources"]
        yt_sources = body["sources"]["youtube_sources"]
        self.assertEqual(len(pdf_sources), 1)
        self.assertEqual(pdf_sources[0]["label"], "DBMS_Assignment.pdf — Page 24")
        self.assertEqual(len(yt_sources), 1)
        self.assertEqual(yt_sources[0]["label"], "DBMS Lecture 1 — 08:35")
        self.assertIn("&t=515s", yt_sources[0]["url"])

        # Must NOT contain DSA materials from the other folder
        materials_section = self.groq.last_prompt.split("RETRIEVED FOLDER MATERIALS:", 1)[1]
        self.assertNotIn("DSA_Assignment.pdf", materials_section)
        self.assertNotIn("DSA Two Pointers", materials_section)

    def test_assignment_only_and_youtube_only_modes(self):
        dbms_id, _ = self.setup_dbms_and_dsa_folders()

        # Assignment only
        a_resp = self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "Explain functional dependency", "mode": "assignment"},
        )
        self.assertEqual(a_resp.status_code, 200)
        a_body = a_resp.get_json()
        self.assertEqual(a_body["mode"], "assignment")
        self.assertEqual(len(a_body["sources"]["pdf_sources"]), 1)
        self.assertEqual(a_body["sources"]["youtube_sources"], [])
        a_materials = self.groq.last_prompt.split("RETRIEVED FOLDER MATERIALS:", 1)[1]
        self.assertNotIn("DBMS Lecture 1", a_materials)
        self.assertIn("[PDF SOURCE]", a_materials)

        # YouTube only
        y_resp = self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "Explain functional dependency", "mode": "youtube"},
        )
        self.assertEqual(y_resp.status_code, 200)
        y_body = y_resp.get_json()
        self.assertEqual(y_body["mode"], "youtube")
        self.assertEqual(y_body["sources"]["pdf_sources"], [])
        self.assertEqual(len(y_body["sources"]["youtube_sources"]), 1)
        y_materials = self.groq.last_prompt.split("RETRIEVED FOLDER MATERIALS:", 1)[1]
        self.assertNotIn("DBMS_Assignment.pdf", y_materials)
        self.assertIn("[YOUTUBE SOURCE]", y_materials)

    def test_empty_folder_mode_and_unanswerable_question(self):
        self.login_as("user_a")
        empty_id = self.client.post(
            "/api/workspace/folders", json={"name": "Empty Subject"}
        ).get_json()["folder"]["id"]

        empty_resp = self.client.post(
            f"/api/workspace/folders/{empty_id}/chat",
            json={"question": "What is FD?"},
        )
        self.assertEqual(empty_resp.status_code, 400)
        self.assertEqual(self.groq.calls, 0)

        # PDF-only folder asked in YouTube mode returns clear 400
        self.client.post(
            f"/api/workspace/folders/{empty_id}/materials/pdf",
            json={"document_id": self.dbms_pdf_id},
        )
        yt_missing = self.client.post(
            f"/api/workspace/folders/{empty_id}/chat",
            json={"question": "What is FD?", "mode": "youtube"},
        )
        self.assertEqual(yt_missing.status_code, 400)
        self.assertEqual(self.groq.calls, 0)

        # Unrelated question fails relevance gate without calling Groq
        unrelated = self.client.post(
            f"/api/workspace/folders/{empty_id}/chat",
            json={"question": "Give me a pasta cooking recipe", "mode": "assignment"},
        )
        self.assertEqual(unrelated.status_code, 200)
        u_body = unrelated.get_json()
        self.assertFalse(u_body["has_evidence"])
        self.assertEqual(u_body["sources"]["pdf_sources"], [])
        self.assertEqual(self.groq.calls, 0)

    def test_history_isolation_clear_and_groq_errors(self):
        dbms_id, dsa_id = self.setup_dbms_and_dsa_folders()

        # Legacy PDF chat should stay untouched
        self.chats.insert_one({
            "user_id": "user_a",
            "chat_type": "pdf",
            "question": "Legacy Q",
            "answer": "Legacy A",
            "created_at": datetime.now(timezone.utc),
        })

        self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "What is functional dependency?"},
        )
        self.client.post(
            f"/api/workspace/folders/{dsa_id}/chat",
            json={"question": "What is two pointer array technique?"},
        )

        # History is strictly per folder
        dbms_hist = self.client.get(f"/api/workspace/folders/{dbms_id}/chat/history").get_json()["history"]
        self.assertEqual(len(dbms_hist), 1)
        self.assertEqual(dbms_hist[0]["question"], "What is functional dependency?")

        # Another user cannot access or clear User A's folder chat
        self.login_as("user_b")
        self.assertEqual(
            self.client.get(f"/api/workspace/folders/{dbms_id}/chat/history").status_code, 404
        )
        self.assertEqual(
            self.client.post(f"/api/workspace/folders/{dbms_id}/chat", json={"question": "Steal"}).status_code, 404
        )
        self.assertEqual(
            self.client.post(f"/api/workspace/folders/{dbms_id}/chat/clear").status_code, 404
        )

        # Clearing DBMS chat leaves DSA chat and legacy chat intact
        self.login_as("user_a")
        clr = self.client.post(f"/api/workspace/folders/{dbms_id}/chat/clear")
        self.assertEqual(clr.status_code, 200)
        self.assertEqual(clr.get_json()["removed_messages"], 1)
        self.assertEqual(len(self.chats.docs), 2)

        # Groq error returns clean 502
        self.groq.should_raise = RuntimeError("Groq timeout secret-key-123")
        err_resp = self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "What is functional dependency?"},
        )
        self.assertEqual(err_resp.status_code, 502)
        self.assertNotIn("secret-key-123", err_resp.get_json()["error"])

        # Empty Groq answer returns clean 502
        self.groq.should_raise = None
        self.groq.response_text = "   "
        empty_ai = self.client.post(
            f"/api/workspace/folders/{dbms_id}/chat",
            json={"question": "What is functional dependency?"},
        )
        self.assertEqual(empty_ai.status_code, 502)

    def test_hindi_youtube_and_overview_questions_bypass_english_gate(self):
        self.login_as("user_a")
        folder_id = self.client.post(
            "/api/workspace/folders", json={"name": "DSA Practice"}
        ).get_json()["folder"]["id"]

        hindi_segments = [
            {"text": "आज हम 3sum closest प्रॉब्लम को सॉल्व करेंगे", "start": 0.0, "duration": 6.0},
            {"text": "सबसे पहले array को sort करते हैं और two pointer लगाते हैं", "start": 180.0, "duration": 8.0},
        ]
        self.yt_store.add_transcript(
            " ".join(s["text"] for s in hindi_segments),
            "vidHindi123",
            segments=hindi_segments,
            title="3Sum Closest Live Coding",
        )
        hindi_record_id = str(
            self.videos.insert_one({
                "user_id": "user_a",
                "video_id": "vidHindi123",
                "url": "https://www.youtube.com/watch?v=vidHindi123",
                "title": "3Sum Closest Live Coding",
                "language": "Hindi (auto-generated)",
                "language_code": "hi",
                "segments": hindi_segments,
                "transcript": " ".join(s["text"] for s in hindi_segments),
                "chunks": 1,
            }).inserted_id
        )
        self.client.post(
            f"/api/workspace/folders/{folder_id}/materials/youtube",
            json={"video_record_id": hindi_record_id},
        )

        # English question against Hindi auto-generated transcript should reach Groq
        self.groq.calls = 0
        self.groq.response_text = "The lecture explains solving 3Sum Closest using sorting and two pointers (3Sum Closest Live Coding — 00:00)."
        resp_1 = self.client.post(
            f"/api/workspace/folders/{folder_id}/chat",
            json={"question": "can you give me how to solve 3 sum", "mode": "youtube"},
        )
        self.assertEqual(resp_1.status_code, 200)
        self.assertTrue(resp_1.get_json()["has_evidence"])
        self.assertEqual(self.groq.calls, 1)
        self.assertEqual(len(resp_1.get_json()["sources"]["youtube_sources"]), 1)

        # Overview question should also reach Groq
        resp_2 = self.client.post(
            f"/api/workspace/folders/{folder_id}/chat",
            json={"question": "what is the topic of discussion", "mode": "youtube"},
        )
        self.assertEqual(resp_2.status_code, 200)
        self.assertTrue(resp_2.get_json()["has_evidence"])
        self.assertEqual(self.groq.calls, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
