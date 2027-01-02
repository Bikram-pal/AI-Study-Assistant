import sys
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from bson import ObjectId
from flask import Flask

# Stub mongodb_client before importing study_workspace (offline tests).
_mongo_stub = types.ModuleType("mongodb_client")
_mongo_stub.chat_messages_collection = None
_mongo_stub.documents_collection = None
_mongo_stub.study_folders_collection = None
_mongo_stub.study_materials_collection = None
_mongo_stub.youtube_videos_collection = None
_mongo_stub.conversations_collection = None
sys.modules.setdefault("mongodb_client", _mongo_stub)

import study_workspace
from test_workspace_folders import FakeCollection


class WorkspaceMaterialsTestCase(unittest.TestCase):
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

        self.fake_transcript = {
            "video_id": "abc123DEF45",
            "url": "https://www.youtube.com/watch?v=abc123DEF45",
            "title": "Fetched Title",
            "transcript": "functional dependency explains attribute relationships in dbms",
            "segments": [
                {
                    "text": "functional dependency explains attribute relationships in dbms",
                    "start": 515.0,
                    "duration": 5.0,
                }
            ],
            "language": "English",
            "language_code": "en",
            "generated": False,
        }

        def _fake_get_transcript(url):
            vid = url.split("v=")[-1][:11]
            return {
                **self.fake_transcript,
                "video_id": vid,
                "url": f"https://www.youtube.com/watch?v={vid}",
            }

        self.patches = [
            patch.object(study_workspace, "study_folders_collection", self.folders),
            patch.object(study_workspace, "study_materials_collection", self.materials),
            patch.object(study_workspace, "documents_collection", self.documents),
            patch.object(study_workspace, "youtube_videos_collection", self.videos),
            patch.object(study_workspace, "chat_messages_collection", self.chats),
            patch.object(study_workspace, "get_transcript", side_effect=_fake_get_transcript),
        ]
        for active_patch in self.patches:
            active_patch.start()

    def tearDown(self):
        for active_patch in self.patches:
            active_patch.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def create_folder(self, name):
        resp = self.client.post("/api/workspace/folders", json={"name": name})
        self.assertEqual(resp.status_code, 201)
        return resp.get_json()["folder"]["id"]

    def insert_pdf(self, user_id, filename="DBMS_Assignment.pdf", chunks=12):
        result = self.documents.insert_one({
            "user_id": user_id,
            "filename": filename,
            "chunks": chunks,
            "uploaded_at": datetime.now(timezone.utc),
        })
        return str(result.inserted_id)

    def test_requires_authentication_on_material_routes(self):
        fid = str(ObjectId())
        mid = str(ObjectId())
        responses = [
            self.client.get(f"/api/workspace/folders/{fid}/materials"),
            self.client.post(
                f"/api/workspace/folders/{fid}/materials/pdf",
                json={"document_id": str(ObjectId())},
            ),
            self.client.post(
                f"/api/workspace/folders/{fid}/materials/youtube",
                json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
            ),
            self.client.delete(
                f"/api/workspace/folders/{fid}/materials/{mid}"
            ),
        ]
        for resp in responses:
            self.assertEqual(resp.status_code, 401)

    def test_add_reuse_duplicate_and_remove_pdf(self):
        self.login_as("user_a")
        folder_1 = self.create_folder("DBMS")
        folder_2 = self.create_folder("Exam Prep")
        doc_id = self.insert_pdf("user_a", "DBMS_Assignment_1.pdf", chunks=15)

        # Add PDF to folder 1
        add_1 = self.client.post(
            f"/api/workspace/folders/{folder_1}/materials/pdf",
            json={"document_id": doc_id},
        )
        self.assertEqual(add_1.status_code, 201)
        mat_1 = add_1.get_json()["material"]
        self.assertEqual(mat_1["filename"], "DBMS_Assignment_1.pdf")
        self.assertEqual(mat_1["document_id"], doc_id)

        # Duplicate in same folder rejected
        dup = self.client.post(
            f"/api/workspace/folders/{folder_1}/materials/pdf",
            json={"document_id": doc_id},
        )
        self.assertEqual(dup.status_code, 409)

        # Same PDF can be reused in folder 2 without duplicating documents
        add_2 = self.client.post(
            f"/api/workspace/folders/{folder_2}/materials/pdf",
            json={"document_id": doc_id},
        )
        self.assertEqual(add_2.status_code, 201)
        self.assertEqual(len(self.documents.docs), 1)
        self.assertEqual(len(self.materials.docs), 2)

        # Folder detail returns hydrated PDF list
        detail = self.client.get(f"/api/workspace/folders/{folder_1}")
        self.assertEqual(detail.status_code, 200)
        body = detail.get_json()
        self.assertEqual(body["folder"]["pdf_count"], 1)
        self.assertEqual(len(body["pdfs"]), 1)
        self.assertEqual(body["pdfs"][0]["filename"], "DBMS_Assignment_1.pdf")

        # Removing link from folder 1 preserves original PDF and folder 2 link
        rem = self.client.delete(
            f"/api/workspace/folders/{folder_1}/materials/{mat_1['material_id']}"
        )
        self.assertEqual(rem.status_code, 200)
        self.assertEqual(len(self.documents.docs), 1)
        self.assertEqual(len(self.materials.docs), 1)

    def test_add_reuse_duplicate_and_remove_youtube(self):
        self.login_as("user_a")
        folder_1 = self.create_folder("DBMS")
        folder_2 = self.create_folder("Revision")
        url = "https://youtu.be/abc123DEF45"

        # Invalid URL rejected
        bad_url = self.client.post(
            f"/api/workspace/folders/{folder_1}/materials/youtube",
            json={"url": "https://example.com/not-youtube"},
        )
        self.assertEqual(bad_url.status_code, 400)

        # Add YouTube video to folder 1
        add_1 = self.client.post(
            f"/api/workspace/folders/{folder_1}/materials/youtube",
            json={"url": url, "title": "DBMS Lecture 1"},
        )
        self.assertEqual(add_1.status_code, 201)
        data_1 = add_1.get_json()
        self.assertFalse(data_1["reused_video"])
        mat_1 = data_1["material"]
        self.assertEqual(mat_1["video_id"], "abc123DEF45")
        self.assertEqual(mat_1["title"], "DBMS Lecture 1")
        self.assertTrue(mat_1["has_transcript"])

        # Duplicate in same folder rejected
        dup = self.client.post(
            f"/api/workspace/folders/{folder_1}/materials/youtube",
            json={"url": f"https://www.youtube.com/watch?v=abc123DEF45"},
        )
        self.assertEqual(dup.status_code, 409)

        # Same video reused in folder 2 (only 1 record in youtube_videos)
        add_2 = self.client.post(
            f"/api/workspace/folders/{folder_2}/materials/youtube",
            json={"video_record_id": mat_1["video_record_id"]},
        )
        self.assertEqual(add_2.status_code, 201)
        self.assertTrue(add_2.get_json()["reused_video"])
        self.assertEqual(len(self.videos.docs), 1)
        self.assertEqual(len(self.materials.docs), 2)

        # Removing link keeps original video record intact
        rem = self.client.delete(
            f"/api/workspace/folders/{folder_1}/materials/{mat_1['material_id']}"
        )
        self.assertEqual(rem.status_code, 200)
        self.assertEqual(len(self.videos.docs), 1)
        self.assertEqual(len(self.materials.docs), 1)

    def test_cross_user_and_wrong_folder_isolation(self):
        self.login_as("user_a")
        folder_a = self.create_folder("DBMS")
        pdf_a = self.insert_pdf("user_a", "Private.pdf")
        mat_a = self.client.post(
            f"/api/workspace/folders/{folder_a}/materials/pdf",
            json={"document_id": pdf_a},
        ).get_json()["material"]

        yt_a = self.client.post(
            f"/api/workspace/folders/{folder_a}/materials/youtube",
            json={"url": "https://www.youtube.com/watch?v=xyz987ABC12"},
        ).get_json()["material"]

        self.login_as("user_b")
        folder_b = self.create_folder("DBMS")

        # User B cannot view/add/remove inside User A's folder
        self.assertEqual(
            self.client.get(f"/api/workspace/folders/{folder_a}/materials").status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(
                f"/api/workspace/folders/{folder_a}/materials/{mat_a['material_id']}"
            ).status_code,
            404,
        )

        # User B cannot link User A's PDF or YouTube record into User B's folder
        self.assertEqual(
            self.client.post(
                f"/api/workspace/folders/{folder_b}/materials/pdf",
                json={"document_id": pdf_a},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                f"/api/workspace/folders/{folder_b}/materials/youtube",
                json={"video_record_id": yt_a["video_record_id"]},
            ).status_code,
            404,
        )

        # User A cannot delete folder_a's link via a different folder URL
        self.login_as("user_a")
        other_folder = self.create_folder("OS")
        self.assertEqual(
            self.client.delete(
                f"/api/workspace/folders/{other_folder}/materials/{mat_a['material_id']}"
            ).status_code,
            404,
        )

    def test_remove_pdf_material_links_helper(self):
        self.login_as("user_a")
        f1 = self.create_folder("DBMS")
        f2 = self.create_folder("Revision")
        pdf_a = self.insert_pdf("user_a", "Shared.pdf")

        self.client.post(
            f"/api/workspace/folders/{f1}/materials/pdf",
            json={"document_id": pdf_a},
        )
        self.client.post(
            f"/api/workspace/folders/{f2}/materials/pdf",
            json={"document_id": pdf_a},
        )
        self.client.post(
            f"/api/workspace/folders/{f1}/materials/youtube",
            json={"url": "https://www.youtube.com/watch?v=keepMe12345"},
        )

        removed = study_workspace.remove_pdf_material_links("user_a", pdf_a)
        self.assertEqual(removed, 2)
        self.assertEqual(len(self.materials.docs), 1)
        self.assertEqual(self.materials.docs[0]["material_type"], "youtube")


if __name__ == "__main__":
    unittest.main(verbosity=2)
