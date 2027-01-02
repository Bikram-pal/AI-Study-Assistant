import sys
import types
import unittest
from unittest.mock import patch

import numpy as np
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
    """Deterministic unit-norm embeddings for fast offline FAISS tests."""

    def encode(self, texts, convert_to_numpy=True, normalize_embeddings=True, show_progress_bar=False):
        vectors = []
        for text in texts:
            lower = text.lower()
            v = np.array([
                float(lower.count("dependency") + lower.count("dbms")),
                float(lower.count("pointer") + lower.count("array")),
                float(lower.count("normalization") + lower.count("bcnf")),
                1.0,
            ], dtype="float32")
            norm = np.linalg.norm(v)
            vectors.append(v / norm if norm else v)
        return np.vstack(vectors)


_rag_stub = types.ModuleType("rag")
_rag_stub.embedding_model = FakeEmbeddingModel()
sys.modules.setdefault("rag", _rag_stub)

import study_workspace
from test_workspace_folders import FakeCollection
from youtube_handler import format_timestamp
from youtube_store import YouTubeStore


class YouTubePersistenceTestCase(unittest.TestCase):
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

        self.sample_segments = [
            {"text": "welcome to dbms lecture about functional dependency", "start": 10.0, "duration": 4.0},
            {"text": " ".join(["filler"] * 185), "start": 15.0, "duration": 200.0},
            {"text": "normalization and bcnf remove redundancy in tables", "start": 515.0, "duration": 6.0},
        ]
        self.sample_video = {
            "video_id": "vidDBMS1234",
            "url": "https://www.youtube.com/watch?v=vidDBMS1234",
            "title": "DBMS Lecture 1",
            "transcript": " ".join(s["text"] for s in self.sample_segments),
            "segments": self.sample_segments,
            "language": "English",
            "language_code": "en",
            "generated": False,
        }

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
        study_workspace.set_youtube_store_provider(None)
        for active_patch in self.patches:
            active_patch.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def test_format_timestamp(self):
        self.assertEqual(format_timestamp(0), "00:00")
        self.assertEqual(format_timestamp(-5), "00:00")
        self.assertEqual(format_timestamp(65.9), "01:05")
        self.assertEqual(format_timestamp(515), "08:35")
        self.assertEqual(format_timestamp(3665), "01:01:05")

    def test_youtube_store_preserves_timestamps_and_backward_compat(self):
        store = YouTubeStore(model=FakeEmbeddingModel())

        # Plain transcript (backward compatible with existing test_youtube_store.py)
        plain_count = store.add_transcript("two pointer technique on sorted array", "vidDSA12345")
        self.assertEqual(plain_count, 1)
        plain_res = store.search("two pointer array", top_k=1)
        self.assertEqual(plain_res[0]["video_id"], "vidDSA12345")
        self.assertIsNone(plain_res[0]["timestamp"])

        # Timestamped segments
        seg_count = store.add_transcript(
            self.sample_video["transcript"],
            self.sample_video["video_id"],
            segments=self.sample_segments,
            title=self.sample_video["title"],
        )
        self.assertGreaterEqual(seg_count, 2)

        res = store.search("normalization and bcnf", top_k=1)
        self.assertEqual(res[0]["video_id"], "vidDBMS1234")
        self.assertEqual(res[0]["title"], "DBMS Lecture 1")
        self.assertIsNotNone(res[0]["timestamp"])
        self.assertIsNotNone(res[0]["start_time"])

    def test_persist_and_restore_after_restart_with_user_isolation(self):
        study_workspace.persist_youtube_video("user_a", self.sample_video, chunk_count=2)
        other_video = {
            **self.sample_video,
            "video_id": "vidDSA99999",
            "title": "DSA Two Pointers",
            "segments": [{"text": "two pointer array traversal", "start": 125.0, "duration": 4.0}],
            "transcript": "two pointer array traversal",
        }
        study_workspace.persist_youtube_video("user_b", other_video, chunk_count=1)

        # Updating same video for user_a does not create a duplicate
        study_workspace.persist_youtube_video("user_a", self.sample_video, chunk_count=3)
        self.assertEqual(len(self.videos.docs), 2)

        # Simulate Flask restart: brand-new empty YouTubeStore per student
        restored_store_a = YouTubeStore(model=FakeEmbeddingModel())
        count_a = study_workspace.restore_youtube_store("user_a", restored_store_a)
        self.assertEqual(count_a, 1)
        video_ids_a = {c["video_id"] for c in restored_store_a.chunks}
        self.assertEqual(video_ids_a, {"vidDBMS1234"})
        self.assertTrue(any(c["timestamp"] == "00:10" for c in restored_store_a.chunks))

    def test_workspace_add_fetches_once_and_reuses_persisted_transcript(self):
        self.login_as("user_a")
        folder_1 = self.client.post("/api/workspace/folders", json={"name": "DBMS"}).get_json()["folder"]["id"]
        folder_2 = self.client.post("/api/workspace/folders", json={"name": "Midsem"}).get_json()["folder"]["id"]

        active_store = YouTubeStore(model=FakeEmbeddingModel())
        study_workspace.set_youtube_store_provider(lambda: active_store)

        with patch.object(study_workspace, "get_transcript", return_value=self.sample_video) as mock_fetch:
            # First add extracts transcript, persists segments, and indexes in memory
            resp_1 = self.client.post(
                f"/api/workspace/folders/{folder_1}/materials/youtube",
                json={"url": self.sample_video["url"]},
            )
            self.assertEqual(resp_1.status_code, 201)
            self.assertEqual(mock_fetch.call_count, 1)
            self.assertTrue(resp_1.get_json()["material"]["has_transcript"])
            self.assertEqual(len(self.videos.docs[0]["segments"]), 3)
            self.assertGreaterEqual(len(active_store.chunks), 2)

            # Adding same video URL to second folder reuses MongoDB transcript without re-fetching
            resp_2 = self.client.post(
                f"/api/workspace/folders/{folder_2}/materials/youtube",
                json={"url": self.sample_video["url"]},
            )
            self.assertEqual(resp_2.status_code, 201)
            self.assertTrue(resp_2.get_json()["reused_video"])
            self.assertEqual(mock_fetch.call_count, 1)

    def test_workspace_add_handles_transcript_failure_cleanly(self):
        self.login_as("user_a")
        folder_id = self.client.post("/api/workspace/folders", json={"name": "DBMS"}).get_json()["folder"]["id"]

        with patch.object(
            study_workspace,
            "get_transcript",
            side_effect=RuntimeError("No captions available"),
        ):
            resp = self.client.post(
                f"/api/workspace/folders/{folder_id}/materials/youtube",
                json={"url": "https://www.youtube.com/watch?v=noCaps12345"},
            )
            self.assertEqual(resp.status_code, 502)
            self.assertIn("No captions available", resp.get_json()["error"])
            self.assertEqual(len(self.videos.docs), 0)
            self.assertEqual(len(self.materials.docs), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
