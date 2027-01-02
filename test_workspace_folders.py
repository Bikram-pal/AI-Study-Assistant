import sys
import types
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

from bson import ObjectId
from flask import Flask
from pymongo.errors import DuplicateKeyError

# Provide a lightweight stub so unit tests never open a real MongoDB connection.
_mongo_stub = types.ModuleType("mongodb_client")
_mongo_stub.chat_messages_collection = None
_mongo_stub.documents_collection = None
_mongo_stub.study_folders_collection = None
_mongo_stub.study_materials_collection = None
_mongo_stub.youtube_videos_collection = None
_mongo_stub.conversations_collection = None
sys.modules.setdefault("mongodb_client", _mongo_stub)

import study_workspace


class FakeInsertResult:
    def __init__(self, inserted_id):
        self.inserted_id = inserted_id


class FakeDeleteResult:
    def __init__(self, deleted_count):
        self.deleted_count = deleted_count


class FakeCursor(list):
    def sort(self, key, direction=1):
        reverse = direction < 0
        self[:] = sorted(
            self,
            key=lambda doc: (doc.get(key) is not None, doc.get(key) or ""),
            reverse=reverse,
        )
        return self


class FakeCollection:
    """Minimal in-memory MongoDB collection for isolated unit tests."""

    def __init__(self, unique_keys=None):
        self.docs = []
        self.unique_keys = unique_keys or []

    def _matches(self, doc, query):
        import re as _re
        for key, expected in query.items():
            actual = doc.get(key)
            if isinstance(expected, dict) and "$ne" in expected:
                if actual == expected["$ne"]:
                    return False
            elif isinstance(expected, dict) and "$regex" in expected:
                flags = _re.IGNORECASE if "i" in expected.get("$options", "") else 0
                if not isinstance(actual, str) or not _re.search(expected["$regex"], actual, flags):
                    return False
            elif actual != expected:
                return False
        return True

    def insert_one(self, doc):
        for key_tuple in self.unique_keys:
            for existing in self.docs:
                if all(existing.get(k) == doc.get(k) for k in key_tuple):
                    raise DuplicateKeyError("Duplicate key error")

        stored = deepcopy(doc)
        if "_id" not in stored:
            stored["_id"] = ObjectId()
        self.docs.append(stored)
        return FakeInsertResult(stored["_id"])

    def find_one(self, query):
        for doc in self.docs:
            if self._matches(doc, query):
                return deepcopy(doc)
        return None

    def find(self, query):
        return FakeCursor(
            deepcopy(doc) for doc in self.docs if self._matches(doc, query)
        )

    def update_one(self, query, update):
        for doc in self.docs:
            if self._matches(doc, query):
                for key, value in update.get("$set", {}).items():
                    doc[key] = value
                break

    def delete_one(self, query):
        for index, doc in enumerate(self.docs):
            if self._matches(doc, query):
                self.docs.pop(index)
                return FakeDeleteResult(1)
        return FakeDeleteResult(0)

    def delete_many(self, query):
        remaining = []
        removed = 0
        for doc in self.docs:
            if self._matches(doc, query):
                removed += 1
            else:
                remaining.append(doc)
        self.docs = remaining
        return FakeDeleteResult(removed)


class WorkspaceFoldersTestCase(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret-key"
        self.app.register_blueprint(study_workspace.workspace_bp)
        self.client = self.app.test_client()

        self.folders = FakeCollection(unique_keys=[("user_id", "name_lower")])
        self.materials = FakeCollection(
            unique_keys=[("user_id", "folder_id", "material_type", "ref_id")]
        )
        self.chats = FakeCollection()
        self.conversations = FakeCollection()
        self.documents = FakeCollection()
        self.videos = FakeCollection()

        self.patches = [
            patch.object(study_workspace, "study_folders_collection", self.folders),
            patch.object(study_workspace, "study_materials_collection", self.materials),
            patch.object(study_workspace, "chat_messages_collection", self.chats),
            patch.object(study_workspace, "conversations_collection", self.conversations),
            patch.object(study_workspace, "documents_collection", self.documents),
            patch.object(study_workspace, "youtube_videos_collection", self.videos),
        ]
        for active_patch in self.patches:
            active_patch.start()

    def tearDown(self):
        for active_patch in self.patches:
            active_patch.stop()

    def login_as(self, user_id):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id

    def test_requires_authentication_on_all_routes(self):
        fake_id = str(ObjectId())
        responses = [
            self.client.get("/api/workspace/folders"),
            self.client.post("/api/workspace/folders", json={"name": "DBMS"}),
            self.client.get(f"/api/workspace/folders/{fake_id}"),
            self.client.patch(f"/api/workspace/folders/{fake_id}", json={"name": "OS"}),
            self.client.delete(f"/api/workspace/folders/{fake_id}"),
        ]
        for response in responses:
            self.assertEqual(response.status_code, 401)

    def test_create_list_get_rename_folder(self):
        self.login_as("user_a")

        # Create folder
        create_resp = self.client.post(
            "/api/workspace/folders",
            json={"name": "  DBMS   Notes  "},
        )
        self.assertEqual(create_resp.status_code, 201)
        folder = create_resp.get_json()["folder"]
        self.assertEqual(folder["name"], "DBMS Notes")
        self.assertEqual(folder["pdf_count"], 0)
        self.assertEqual(folder["youtube_count"], 0)
        folder_id = folder["id"]

        # Add backing records and material links to verify counts in list/detail endpoints
        pdf_doc_id = self.documents.insert_one({
            "user_id": "user_a",
            "filename": "DBMS.pdf",
            "chunks": 4,
        }).inserted_id
        yt_doc_id = self.videos.insert_one({
            "user_id": "user_a",
            "video_id": "abc123DEF45",
            "title": "DBMS Lecture 1",
        }).inserted_id
        self.materials.insert_one({
            "user_id": "user_a",
            "folder_id": folder_id,
            "material_type": "pdf",
            "ref_id": str(pdf_doc_id),
            "added_at": datetime.now(timezone.utc),
        })
        self.materials.insert_one({
            "user_id": "user_a",
            "folder_id": folder_id,
            "material_type": "youtube",
            "ref_id": str(yt_doc_id),
            "added_at": datetime.now(timezone.utc),
        })

        list_resp = self.client.get("/api/workspace/folders")
        self.assertEqual(list_resp.status_code, 200)
        folders = list_resp.get_json()["folders"]
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0]["pdf_count"], 1)
        self.assertEqual(folders[0]["youtube_count"], 1)
        self.assertEqual(folders[0]["total_materials"], 2)

        detail_resp = self.client.get(f"/api/workspace/folders/{folder_id}")
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.get_json()["folder"]["total_materials"], 2)

        # Rename folder (different case of same name should also work)
        rename_same = self.client.patch(
            f"/api/workspace/folders/{folder_id}",
            json={"name": "dbms notes"},
        )
        self.assertEqual(rename_same.status_code, 200)
        self.assertEqual(rename_same.get_json()["folder"]["name"], "dbms notes")

        rename_resp = self.client.patch(
            f"/api/workspace/folders/{folder_id}",
            json={"name": "Database Systems"},
        )
        self.assertEqual(rename_resp.status_code, 200)
        self.assertEqual(rename_resp.get_json()["folder"]["name"], "Database Systems")

    def test_validation_and_duplicate_names(self):
        self.login_as("user_a")

        for bad_name in ["", "   ", "A" * 81, "DBMS\nBad", 123, None]:
            resp = self.client.post("/api/workspace/folders", json={"name": bad_name})
            self.assertEqual(resp.status_code, 400, f"Expected 400 for {bad_name!r}")

        first = self.client.post("/api/workspace/folders", json={"name": "DBMS"})
        self.assertEqual(first.status_code, 201)

        dup = self.client.post("/api/workspace/folders", json={"name": "dbms"})
        self.assertEqual(dup.status_code, 409)

        second = self.client.post("/api/workspace/folders", json={"name": "OS"})
        self.assertEqual(second.status_code, 201)
        second_id = second.get_json()["folder"]["id"]

        rename_dup = self.client.patch(
            f"/api/workspace/folders/{second_id}",
            json={"name": "DBMS"},
        )
        self.assertEqual(rename_dup.status_code, 409)

        bad_id = self.client.get("/api/workspace/folders/not-an-object-id")
        self.assertEqual(bad_id.status_code, 400)

        bad_json = self.client.post(
            "/api/workspace/folders",
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(bad_json.status_code, 400)

    def test_multi_user_isolation(self):
        # User A creates "DBMS"
        self.login_as("user_a")
        resp_a = self.client.post("/api/workspace/folders", json={"name": "DBMS"})
        self.assertEqual(resp_a.status_code, 201)
        folder_a_id = resp_a.get_json()["folder"]["id"]

        # User B can also create a folder named "DBMS"
        self.login_as("user_b")
        resp_b = self.client.post("/api/workspace/folders", json={"name": "DBMS"})
        self.assertEqual(resp_b.status_code, 201)
        folder_b_id = resp_b.get_json()["folder"]["id"]

        # User B sees only their own folder
        list_b = self.client.get("/api/workspace/folders")
        self.assertEqual([f["id"] for f in list_b.get_json()["folders"]], [folder_b_id])

        # User B cannot read, rename, or delete User A's folder
        self.assertEqual(
            self.client.get(f"/api/workspace/folders/{folder_a_id}").status_code,
            404,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/workspace/folders/{folder_a_id}",
                json={"name": "Hacked"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(f"/api/workspace/folders/{folder_a_id}").status_code,
            404,
        )

        # User A's folder still exists unchanged
        self.login_as("user_a")
        detail_a = self.client.get(f"/api/workspace/folders/{folder_a_id}")
        self.assertEqual(detail_a.status_code, 200)
        self.assertEqual(detail_a.get_json()["folder"]["name"], "DBMS")

    def test_safe_delete_preserves_original_records(self):
        self.login_as("user_a")
        folder_id = self.client.post(
            "/api/workspace/folders",
            json={"name": "Data Structures"},
        ).get_json()["folder"]["id"]
        other_folder_id = self.client.post(
            "/api/workspace/folders",
            json={"name": "Networks"},
        ).get_json()["folder"]["id"]

        pdf_id = str(ObjectId())
        video_id = str(ObjectId())
        self.documents.insert_one({"_id": ObjectId(pdf_id), "user_id": "user_a"})
        self.videos.insert_one({"_id": ObjectId(video_id), "user_id": "user_a"})

        # Links in target folder and another folder
        self.materials.insert_one({
            "user_id": "user_a",
            "folder_id": folder_id,
            "material_type": "pdf",
            "ref_id": pdf_id,
        })
        self.materials.insert_one({
            "user_id": "user_a",
            "folder_id": folder_id,
            "material_type": "youtube",
            "ref_id": video_id,
        })
        self.materials.insert_one({
            "user_id": "user_a",
            "folder_id": other_folder_id,
            "material_type": "pdf",
            "ref_id": pdf_id,
        })

        # Chats in target folder, another folder, and legacy pdf chat
        self.chats.insert_one({
            "user_id": "user_a",
            "chat_type": "workspace",
            "folder_id": folder_id,
            "question": "Q1",
            "answer": "A1",
        })
        self.chats.insert_one({
            "user_id": "user_a",
            "chat_type": "workspace",
            "folder_id": other_folder_id,
            "question": "Q2",
            "answer": "A2",
        })
        self.chats.insert_one({
            "user_id": "user_a",
            "chat_type": "pdf",
            "question": "Legacy",
            "answer": "Preserved",
        })

        del_resp = self.client.delete(f"/api/workspace/folders/{folder_id}")
        self.assertEqual(del_resp.status_code, 200)
        body = del_resp.get_json()
        self.assertTrue(body["success"])
        self.assertEqual(body["removed_links"], 2)
        self.assertEqual(body["removed_messages"], 1)

        # Target folder deleted; other folder, links, legacy chat, and originals remain
        self.assertEqual(
            self.client.get(f"/api/workspace/folders/{folder_id}").status_code,
            404,
        )
        self.assertEqual(len(self.folders.docs), 1)
        self.assertEqual(len(self.materials.docs), 1)
        self.assertEqual(self.materials.docs[0]["folder_id"], other_folder_id)
        self.assertEqual(len(self.chats.docs), 2)
        self.assertEqual(len(self.documents.docs), 1)
        self.assertEqual(len(self.videos.docs), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
