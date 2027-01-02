import copy
import os
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from bson import ObjectId
from flask import Flask
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

import auth_backend
import email_service


class FakeCollection:
    def __init__(self):
        self.documents = []

    def create_index(self, *args, **kwargs):
        return "auth_rate_limits_ttl"

    def find_one(self, query, projection=None):
        for document in self.documents:
            if self._matches(document, query):
                result = copy.deepcopy(document)
                if projection:
                    result = {
                        key: result[key]
                        for key, include in projection.items()
                        if include and key in result
                    }
                return result
        return None

    def insert_one(self, document):
        if any(item.get("email") == document.get("email") for item in self.documents):
            raise DuplicateKeyError("duplicate email")
        inserted = copy.deepcopy(document)
        inserted["_id"] = ObjectId()
        self.documents.append(inserted)
        return SimpleNamespace(inserted_id=inserted["_id"])

    def update_one(self, query, update, upsert=False):
        document = next(
            (item for item in self.documents if self._matches(item, query)),
            None,
        )
        if document is None and not upsert:
            return SimpleNamespace(matched_count=0)
        if document is None:
            document = {"_id": query.get("_id")}
            self.documents.append(document)
            for key, value in update.get("$setOnInsert", {}).items():
                document[key] = value
        for key, amount in update.get("$inc", {}).items():
            document[key] = document.get(key, 0) + amount
        document.update(copy.deepcopy(update.get("$set", {})))
        for key in update.get("$unset", {}):
            document.pop(key, None)
        return SimpleNamespace(matched_count=1)

    def _matches(self, document, query):
        for key, expected in query.items():
            actual = document.get(key)
            if isinstance(expected, dict):
                if "$gt" in expected and not (actual is not None and actual > expected["$gt"]):
                    return False
                if "$lt" in expected and not (actual is not None and actual < expected["$lt"]):
                    return False
            elif actual != expected:
                return False
        return True


class AuthBackendTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-only-session-secret"
        self.app.register_blueprint(auth_backend.auth_bp)
        self.client = self.app.test_client()
        self.users = FakeCollection()
        self.rate_limits = FakeCollection()
        self.sent_codes = []
        self.patches = [
            patch.object(auth_backend, "users_collection", self.users),
            patch.object(auth_backend, "auth_rate_limits_collection", self.rate_limits),
            patch.object(auth_backend, "_rate_limit_index_ready", True),
            patch.object(
                auth_backend,
                "send_otp_email",
                side_effect=lambda email, name, otp, purpose: self.sent_codes.append(
                    (email, otp, purpose)
                ),
            ),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(self._stop_patches)

    def _stop_patches(self):
        for item in reversed(self.patches):
            item.stop()

    def post(self, url, payload):
        with self.client.session_transaction() as browser_session:
            browser_session["_csrf_token"] = "test-csrf-token"
        return self.client.post(
            url,
            json=payload,
            headers={"X-CSRF-Token": "test-csrf-token"},
        )

    def register(self, email="student@example.com"):
        response = self.post(
            "/register",
            {
                "full_name": "Study Student",
                "email": email,
                "password": "valid-password",
            },
        )
        return response, self.users.find_one({"email": email})

    def test_registration_otp_is_hashed_and_single_use(self):
        response, user = self.register()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(user["email_verified"])
        self.assertEqual(len(self.sent_codes), 1)
        otp = self.sent_codes[0][1]
        self.assertNotEqual(user["otp_hash"], otp)
        self.assertNotIn(otp, response.get_data(as_text=True))

        verified = self.post(
            "/verify-otp",
            {"email": user["email"], "otp": otp},
        )
        self.assertEqual(verified.status_code, 200)
        self.assertTrue(self.users.find_one({"email": user["email"]})["email_verified"])
        self.assertNotIn("otp_hash", self.users.find_one({"email": user["email"]}))

        reused = self.post(
            "/verify-otp",
            {"email": user["email"], "otp": otp},
        )
        self.assertEqual(reused.status_code, 400)

    def test_wrong_otp_attempts_are_capped(self):
        _, user = self.register()
        for _ in range(auth_backend.OTP_MAX_ATTEMPTS):
            response = self.post(
                "/verify-otp",
                {"email": user["email"], "otp": "000000"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.users.find_one({"email": user["email"]})["otp_attempts"],
            auth_backend.OTP_MAX_ATTEMPTS,
        )
        locked = self.post(
            "/verify-otp",
            {"email": user["email"], "otp": self.sent_codes[0][1]},
        )
        self.assertEqual(locked.status_code, 400)

    def test_expired_otp_is_rejected(self):
        _, user = self.register()
        self.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"otp_expiry": auth_backend._now() - timedelta(seconds=1)}},
        )
        response = self.post(
            "/verify-otp",
            {"email": user["email"], "otp": self.sent_codes[0][1]},
        )
        self.assertEqual(response.status_code, 400)

    def test_resend_cooldown_and_new_code_invalidation(self):
        _, user = self.register()
        old_code = self.sent_codes[0][1]
        cooling_down = self.post(
            "/resend-otp",
            {"email": user["email"], "purpose": "verification"},
        )
        self.assertEqual(cooling_down.status_code, 429)
        self.assertEqual(len(self.sent_codes), 1)

        self.users.update_one(
            {"_id": user["_id"]},
            {"$set": {"otp_last_sent": auth_backend._now() - timedelta(seconds=61)}},
        )
        resent = self.post(
            "/resend-otp",
            {"email": user["email"], "purpose": "verification"},
        )
        self.assertEqual(resent.status_code, 200)
        new_code = self.sent_codes[-1][1]
        self.assertNotEqual(old_code, new_code)

        stale = self.post("/verify-otp", {"email": user["email"], "otp": old_code})
        self.assertEqual(stale.status_code, 400)
        current = self.post("/verify-otp", {"email": user["email"], "otp": new_code})
        self.assertEqual(current.status_code, 200)

    def test_login_blocks_explicitly_unverified_but_accepts_legacy_user(self):
        _, unverified = self.register()
        blocked = self.post(
            "/login",
            {"email": unverified["email"], "password": "valid-password"},
        )
        self.assertEqual(blocked.status_code, 403)

        legacy_id = ObjectId()
        self.users.documents.append({
            "_id": legacy_id,
            "email": "legacy@example.com",
            "full_name": "Legacy Student",
            "password_hash": generate_password_hash("legacy-password", method="scrypt"),
        })
        accepted = self.post(
            "/login",
            {"email": "legacy@example.com", "password": "legacy-password"},
        )
        self.assertEqual(accepted.status_code, 200)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["user_id"], str(legacy_id))
            self.assertEqual(browser_session["auth_version"], 0)

    def test_forgot_password_is_generic_and_reset_revokes_auth_version(self):
        user_id = ObjectId()
        self.users.documents.append({
            "_id": user_id,
            "email": "legacy@example.com",
            "full_name": "Legacy Student",
            "password_hash": generate_password_hash("old-password", method="scrypt"),
        })
        unknown = self.post(
            "/forgot-password",
            {"email": "unknown@example.com"},
        )
        known = self.post(
            "/forgot-password",
            {"email": "legacy@example.com"},
        )
        self.assertEqual(unknown.status_code, 200)
        self.assertEqual(known.get_json(), unknown.get_json())
        reset_code = self.sent_codes[-1][1]

        verified = self.post(
            "/verify-reset-otp",
            {"email": "legacy@example.com", "otp": reset_code},
        )
        self.assertEqual(verified.status_code, 200)
        updated = self.post(
            "/reset-password",
            {
                "password": "new-valid-password",
                "confirm_password": "new-valid-password",
            },
        )
        self.assertEqual(updated.status_code, 200)
        user = self.users.find_one({"_id": user_id})
        self.assertTrue(check_password_hash(user["password_hash"], "new-valid-password"))
        self.assertEqual(user["auth_version"], 1)
        self.assertNotIn("reset_otp_hash", user)
        with self.client.session_transaction() as browser_session:
            self.assertNotIn("password_reset_user_id", browser_session)
            self.assertNotIn("user_id", browser_session)

    def test_auth_mutations_require_csrf_or_same_origin(self):
        response = self.client.post(
            "/forgot-password",
            json={"email": "student@example.com"},
        )
        self.assertEqual(response.status_code, 403)

    def test_rate_limit_caps_requests_in_a_fixed_window(self):
        with self.app.app_context():
            now = auth_backend._now()
            self.assertTrue(auth_backend._rate_limit_allows("test", "client", 2, 60, now))
            self.assertTrue(auth_backend._rate_limit_allows("test", "client", 2, 60, now))
            self.assertFalse(auth_backend._rate_limit_allows("test", "client", 2, 60, now))

    def test_email_service_uses_configured_smtp_and_html_template(self):
        smtp = MagicMock()
        smtp_context = smtp.__enter__.return_value
        environment = {
            "MAIL_SERVER": "smtp.gmail.com",
            "MAIL_PORT": "587",
            "MAIL_USERNAME": "study@example.com",
            "MAIL_PASSWORD": "test-app-password",
        }
        with self.app.app_context(), patch.dict(os.environ, environment, clear=True):
            with patch.object(email_service.smtplib, "SMTP", return_value=smtp):
                smtp_context.send_message.return_value = {}
                email_service.send_otp_email(
                    "student@example.com",
                    "Study Student",
                    "123456",
                    "verification",
                )
        message = smtp_context.send_message.call_args.args[0]
        self.assertEqual(message["To"], "student@example.com")
        self.assertIn("123456", message.get_payload()[0].get_content())
        self.assertIn("5 minutes", message.get_payload()[1].get_content())
        smtp_context.login.assert_called_once_with("study@example.com", "test-app-password")


if __name__ == "__main__":
    unittest.main()
