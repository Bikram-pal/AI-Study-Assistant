import hashlib
import hmac
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from flask import Blueprint, current_app, jsonify, request, session
from pymongo.errors import DuplicateKeyError
from werkzeug.security import generate_password_hash, check_password_hash

from email_service import send_otp_email
from mongodb_client import auth_rate_limits_collection, users_collection

auth_bp = Blueprint("auth", __name__)

OTP_LIFETIME = timedelta(minutes=5)
OTP_RESEND_COOLDOWN = timedelta(seconds=60)
OTP_MAX_ATTEMPTS = 5
_rate_limit_index_ready = False
_rate_limit_index_lock = threading.Lock()


def valid_email(email):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email or ""))


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def _csrf_request_is_valid():
    expected = session.get("_csrf_token")
    supplied = request.headers.get("X-CSRF-Token", "")
    if expected and supplied and hmac.compare_digest(expected, supplied):
        return True

    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
        return False

    try:
        parsed_source = urlparse(source)
        parsed_host = urlparse(request.host_url)
    except ValueError:
        return False
    return (
        parsed_source.scheme == parsed_host.scheme
        and parsed_source.netloc.lower() == parsed_host.netloc.lower()
    )


@auth_bp.before_request
def protect_auth_mutations():
    if request.method == "POST" and not _csrf_request_is_valid():
        return jsonify({"error": "Your session expired. Refresh the page and try again."}), 403
    return None


def _now():
    return datetime.now(timezone.utc)


def _as_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _secret_key():
    key = current_app.config.get("SECRET_KEY")
    if not key:
        raise RuntimeError("The Flask secret key is not configured.")
    return key.encode("utf-8") if isinstance(key, str) else key


def _otp_digest(otp):
    return hmac.new(_secret_key(), otp.encode("ascii"), hashlib.sha256).hexdigest()


def _ensure_rate_limit_index():
    global _rate_limit_index_ready
    if _rate_limit_index_ready:
        return
    with _rate_limit_index_lock:
        if not _rate_limit_index_ready:
            auth_rate_limits_collection.create_index(
                "expires_at",
                expireAfterSeconds=0,
                name="auth_rate_limits_ttl",
            )
            _rate_limit_index_ready = True


def _rate_limit_allows(scope, identity, limit, window_seconds, now=None):
    now = now or _now()
    window = int(now.timestamp()) // window_seconds
    identity_hash = hmac.new(
        _secret_key(),
        str(identity or "unknown").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    key = f"{scope}:{identity_hash}:{window}"
    expires_at = datetime.fromtimestamp(
        (window + 2) * window_seconds,
        tz=timezone.utc,
    )
    _ensure_rate_limit_index()
    try:
        auth_rate_limits_collection.update_one(
            {"_id": key},
            {
                "$inc": {"count": 1},
                "$setOnInsert": {"expires_at": expires_at},
            },
            upsert=True,
        )
    except DuplicateKeyError:
        auth_rate_limits_collection.update_one(
            {"_id": key},
            {"$inc": {"count": 1}},
        )
    record = auth_rate_limits_collection.find_one(
        {"_id": key},
        {"count": 1},
    )
    return bool(record and record.get("count", limit + 1) <= limit)


def _rate_limited_response():
    return jsonify({"error": "Too many requests. Please wait and try again."}), 429


def _field_names(prefix):
    return [
        f"{prefix}_hash",
        f"{prefix}_expiry",
        f"{prefix}_attempts",
        f"{prefix}_last_sent",
    ]


def _issue_otp(user, purpose, now=None):
    now = now or _now()
    prefix = "otp" if purpose == "verification" else "reset_otp"
    code = f"{secrets.randbelow(1_000_000):06d}"
    fields = {
        f"{prefix}_hash": _otp_digest(code),
        f"{prefix}_expiry": now + OTP_LIFETIME,
        f"{prefix}_attempts": 0,
        f"{prefix}_last_sent": now,
    }
    users_collection.update_one({"_id": user["_id"]}, {"$set": fields})
    try:
        send_otp_email(
            user["email"],
            user.get("full_name") or "Student",
            code,
            purpose,
        )
    except Exception as error:
        current_app.logger.error(
            "OTP email delivery failed: %s",
            type(error).__name__,
        )
        users_collection.update_one(
            {"_id": user["_id"]},
            {"$unset": {field: "" for field in fields}},
        )
        raise


def _cooldown_remaining(last_sent, now=None):
    sent_at = _as_utc(last_sent)
    if sent_at is None:
        return 0
    return max(0, int((OTP_RESEND_COOLDOWN - ((now or _now()) - sent_at)).total_seconds() + 0.999))


def _payload():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _email_value(data):
    email = data.get("email", "")
    return email.strip().lower() if isinstance(email, str) else ""


def _valid_otp_user(email, purpose):
    user = users_collection.find_one({"email": email})
    if not user:
        return None
    if purpose == "verification":
        return user if user.get("email_verified") is False else None
    return user if user.get("email_verified") is not False else None


def _verify_otp(user, otp, prefix, now):
    hash_field = f"{prefix}_hash"
    expiry_field = f"{prefix}_expiry"
    attempts_field = f"{prefix}_attempts"
    expected = user.get(hash_field)
    expiry = _as_utc(user.get(expiry_field))
    attempts = user.get(attempts_field, 0)

    if not expected or not expiry or expiry <= now or attempts >= OTP_MAX_ATTEMPTS:
        return "expired"
    if not isinstance(otp, str) or not re.fullmatch(r"\d{6}", otp):
        matches = False
    else:
        matches = hmac.compare_digest(_otp_digest(otp), expected)

    query = {
        "_id": user["_id"],
        hash_field: expected,
        expiry_field: {"$gt": now},
        attempts_field: {"$lt": OTP_MAX_ATTEMPTS},
    }
    if not matches:
        result = users_collection.update_one(query, {"$inc": {attempts_field: 1}})
        return "invalid" if result.matched_count else "expired"
    return "valid" if users_collection.find_one(query, {"_id": 1}) else "expired"


def _request_allowed(scope, email, limit, window_seconds):
    return (
        _rate_limit_allows(f"{scope}:ip", request.remote_addr, limit * 3, window_seconds)
        and _rate_limit_allows(f"{scope}:email", email, limit, window_seconds)
    )


@auth_bp.route("/register", methods=["POST"])
def register():
    data = _payload()
    full_name = data.get("full_name", "")
    password = data.get("password", "")
    email = _email_value(data)

    if not isinstance(full_name, str) or not isinstance(password, str):
        return jsonify({"error": "Please complete all fields."}), 400
    full_name = full_name.strip()
    if not full_name or not email or not password:
        return jsonify({"error": "Please complete all fields."}), 400
    if len(full_name) > 100:
        return jsonify({"error": "Name must be 100 characters or fewer."}), 400
    if not valid_email(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must contain at least 8 characters."}), 400
    if len(password) > 1024:
        return jsonify({"error": "Password is too long."}), 400
    if not _request_allowed("register", email, 5, 3600):
        return _rate_limited_response()

    try:
        user = users_collection.find_one({"email": email})
        if user and user.get("email_verified") is not False:
            return jsonify({"error": "An account with this email already exists."}), 409

        if user:
            remaining = _cooldown_remaining(user.get("otp_last_sent"))
            if user.get("otp_hash") and remaining:
                session["pending_registration_email"] = email
                return jsonify({
                    "success": True,
                    "message": "Check your email for the verification code.",
                    "redirect": "/verify-otp",
                })
        else:
            user_doc = {
                "full_name": full_name,
                "email": email,
                "password_hash": generate_password_hash(password, method="scrypt"),
                "role": "student",
                "email_verified": False,
                "auth_version": 0,
                "created_at": _now(),
                "last_seen": None,
            }
            result = users_collection.insert_one(user_doc)
            user = dict(user_doc, _id=result.inserted_id)

        _issue_otp(user, "verification")
        session["pending_registration_email"] = email
        return jsonify({
            "success": True,
            "message": "Check your email for the verification code.",
            "redirect": "/verify-otp",
        })
    except DuplicateKeyError:
        return jsonify({"error": "An account with this email already exists."}), 409
    except Exception as error:
        current_app.logger.error(
            "MongoDB registration or email delivery failed: %s",
            type(error).__name__,
        )
        return jsonify({"error": "Registration could not be completed."}), 500


@auth_bp.route("/verify-otp", methods=["POST"])
def verify_otp():
    data = _payload()
    email = _email_value(data) or session.get("pending_registration_email", "")
    otp = data.get("otp", "")
    if not valid_email(email):
        return jsonify({"error": "Enter the email address used to register."}), 400
    if not _request_allowed("verify", email, 10, 900):
        return _rate_limited_response()

    try:
        user = _valid_otp_user(email, "verification")
        if not user:
            return jsonify({"error": "The code is invalid or expired."}), 400
        now = _now()
        result = _verify_otp(user, otp, "otp", now)
        if result == "invalid":
            return jsonify({"error": "The code is incorrect."}), 400
        if result != "valid":
            return jsonify({"error": "The code is invalid or expired."}), 400

        update = users_collection.update_one(
            {
                "_id": user["_id"],
                "email_verified": False,
                "otp_hash": user["otp_hash"],
                "otp_expiry": {"$gt": now},
                "otp_attempts": {"$lt": OTP_MAX_ATTEMPTS},
            },
            {
                "$set": {"email_verified": True},
                "$unset": {field: "" for field in _field_names("otp")},
            },
        )
        if not update.matched_count:
            return jsonify({"error": "The code is invalid or expired."}), 400

        session.pop("pending_registration_email", None)
        return jsonify({
            "success": True,
            "message": "Email verified. You can now sign in.",
            "redirect": "/login",
        })
    except Exception as error:
        current_app.logger.error(
            "Email verification failed: %s",
            type(error).__name__,
        )
        return jsonify({"error": "Email verification could not be completed."}), 500


@auth_bp.route("/resend-otp", methods=["POST"])
def resend_otp():
    data = _payload()
    email = _email_value(data) or session.get("pending_registration_email", "")
    purpose = data.get("purpose", "verification")
    if purpose not in ("verification", "password_reset"):
        purpose = "verification"
    if not valid_email(email):
        return jsonify({"error": "Enter a valid email address."}), 400

    rate_allowed = _request_allowed(
        "resend:" + purpose,
        email,
        5,
        3600,
    )
    user = _valid_otp_user(email, purpose)
    if purpose == "password_reset":
        generic = {"success": True, "message": "If that account can receive a code, one has been sent."}
        if not rate_allowed or not user:
            return jsonify(generic)
        if _cooldown_remaining(user.get("reset_otp_last_sent")):
            return jsonify(generic)
    else:
        if not rate_allowed:
            return _rate_limited_response()
        if not user:
            return jsonify({"success": True, "message": "If the account needs verification, a code has been sent."})
        remaining = _cooldown_remaining(user.get("otp_last_sent"))
        if remaining:
            return jsonify({
                "error": "Please wait before requesting another code.",
                "retry_after": remaining,
            }), 429

    try:
        _issue_otp(user, purpose)
        message = (
            "If that account can receive a code, one has been sent."
            if purpose == "password_reset"
            else "A new verification code has been sent."
        )
        return jsonify({"success": True, "message": message})
    except Exception as error:
        current_app.logger.error(
            "OTP resend failed: %s",
            type(error).__name__,
        )
        if purpose == "password_reset":
            return jsonify(generic)
        return jsonify({"error": "A verification code could not be sent."}), 503


@auth_bp.route("/login", methods=["POST"])
def login():
    data = _payload()
    email = _email_value(data)
    password = data.get("password", "")
    if not isinstance(password, str) or not email or not password:
        return jsonify({"error": "Enter your email and password."}), 400
    if not _request_allowed("login", email, 10, 900):
        return _rate_limited_response()

    try:
        user = users_collection.find_one({"email": email})
        if (
            not user
            or not check_password_hash(user.get("password_hash", ""), password)
        ):
            return jsonify({"error": "Invalid email or password."}), 401
        if user.get("email_verified") is False:
            session["pending_registration_email"] = email
            return jsonify({
                "error": "Verify your email before signing in.",
                "redirect": "/verify-otp",
            }), 403

        session.clear()
        session.permanent = True
        session["user_id"] = str(user["_id"])
        session["email"] = user["email"]
        session["full_name"] = user["full_name"]
        session["role"] = user.get("role", "student")
        session["auth_version"] = user.get("auth_version", 0)
        csrf_token()

        users_collection.update_one(
            {"_id": user["_id"]},
            {
                "$set": {
                    "last_seen": _now(),
                    "auth_version": user.get("auth_version", 0),
                }
            },
        )
        return jsonify({"success": True, "redirect": "/dashboard"})
    except Exception as error:
        current_app.logger.error(
            "MongoDB login failed: %s",
            type(error).__name__,
        )
        return jsonify({"error": "Login could not be completed."}), 500


@auth_bp.route("/forgot-password", methods=["POST"])
def forgot_password():
    data = _payload()
    email = _email_value(data)
    generic = {
        "success": True,
        "message": "If that account can receive a code, one has been sent.",
    }
    if not _rate_limit_allows("forgot:ip", request.remote_addr, 20, 900):
        return _rate_limited_response()
    if not valid_email(email):
        return jsonify(generic)

    try:
        if not _rate_limit_allows("forgot:email", email, 5, 3600):
            return jsonify(generic)
        user = users_collection.find_one({"email": email})
        if not user or user.get("email_verified") is False:
            return jsonify(generic)
        if _cooldown_remaining(user.get("reset_otp_last_sent")):
            return jsonify(generic)
        _issue_otp(user, "password_reset")
    except Exception as error:
        current_app.logger.error(
            "Password recovery request failed: %s",
            type(error).__name__,
        )
    return jsonify(generic)


@auth_bp.route("/verify-reset-otp", methods=["POST"])
def verify_reset_otp():
    data = _payload()
    email = _email_value(data)
    otp = data.get("otp", "")
    if not valid_email(email):
        return jsonify({"error": "The code is invalid or expired."}), 400
    if not _request_allowed("verify-reset", email, 10, 900):
        return _rate_limited_response()

    try:
        user = _valid_otp_user(email, "password_reset")
        if not user:
            return jsonify({"error": "The code is invalid or expired."}), 400
        now = _now()
        result = _verify_otp(user, otp, "reset_otp", now)
        if result == "invalid":
            return jsonify({"error": "The code is incorrect."}), 400
        if result != "valid":
            return jsonify({"error": "The code is invalid or expired."}), 400

        update = users_collection.update_one(
            {
                "_id": user["_id"],
                "reset_otp_hash": user["reset_otp_hash"],
                "reset_otp_expiry": {"$gt": now},
                "reset_otp_attempts": {"$lt": OTP_MAX_ATTEMPTS},
            },
            {
                "$set": {"auth_version": user.get("auth_version", 0)},
                "$unset": {field: "" for field in _field_names("reset_otp")},
            },
        )
        if not update.matched_count:
            return jsonify({"error": "The code is invalid or expired."}), 400

        session.clear()
        session["password_reset_user_id"] = str(user["_id"])
        session["password_reset_auth_version"] = user.get("auth_version", 0)
        csrf_token()
        return jsonify({"success": True, "redirect": "/reset-password"})
    except Exception as error:
        current_app.logger.error(
            "Password reset code verification failed: %s",
            type(error).__name__,
        )
        return jsonify({"error": "Password reset could not be completed."}), 500


@auth_bp.route("/reset-password", methods=["POST"])
def reset_password():
    data = _payload()
    password = data.get("password", "")
    confirm_password = data.get("confirm_password", "")
    user_id = session.get("password_reset_user_id")
    if not user_id:
        return jsonify({"error": "Verify a password reset code first."}), 401
    if not isinstance(password, str) or len(password) < 8:
        return jsonify({"error": "Password must contain at least 8 characters."}), 400
    if len(password) > 1024:
        return jsonify({"error": "Password is too long."}), 400
    if password != confirm_password:
        return jsonify({"error": "Passwords do not match."}), 400
    if not _rate_limit_allows("password-reset:ip", request.remote_addr, 10, 900):
        return _rate_limited_response()

    try:
        from bson import ObjectId

        object_id = ObjectId(user_id)
        user = users_collection.find_one({"_id": object_id})
        expected_version = session.get("password_reset_auth_version")
        if (
            not user
            or user.get("auth_version", 0) != expected_version
        ):
            session.clear()
            return jsonify({"error": "This reset request has expired. Request a new code."}), 401

        update = users_collection.update_one(
            {
                "_id": object_id,
                "auth_version": expected_version,
            },
            {
                "$set": {
                    "password_hash": generate_password_hash(password, method="scrypt"),
                    "password_changed_at": _now(),
                },
                "$inc": {"auth_version": 1},
                "$unset": {
                    field: ""
                    for field in _field_names("reset_otp")
                },
            },
        )
        if not update.matched_count:
            session.clear()
            return jsonify({"error": "This reset request has expired. Request a new code."}), 401

        session.clear()
        return jsonify({
            "success": True,
            "message": "Password updated. Sign in with your new password.",
            "redirect": "/login",
        })
    except Exception as error:
        current_app.logger.error(
            "Password reset failed: %s",
            type(error).__name__,
        )
        return jsonify({"error": "Password could not be updated."}), 500


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"success": True, "redirect": "/login"})
