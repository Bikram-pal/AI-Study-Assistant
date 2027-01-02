
import re
from datetime import datetime, timezone

from flask import Blueprint, request, jsonify, session, current_app
from pymongo.errors import DuplicateKeyError
from werkzeug.security import generate_password_hash, check_password_hash

from mongodb_client import users_collection

auth_bp = Blueprint("auth", __name__)


def valid_email(email):
    return bool(
        re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            email
        )
    )


# STUDENT REGISTRATION
@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}

    full_name = data.get("full_name", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")

    if not full_name or not email or not password:
        return jsonify({
            "error": "Please complete all fields."
        }), 400

    if len(full_name) > 100:
        return jsonify({
            "error": "Name must be 100 characters or fewer."
        }), 400

    if not valid_email(email):
        return jsonify({
            "error": "Please enter a valid email address."
        }), 400

    if len(password) < 8:
        return jsonify({
            "error": "Password must contain at least 8 characters."
        }), 400

    try:
        users_collection.insert_one({
            "full_name": full_name,
            "email": email,
            "password_hash": generate_password_hash(
                password,
                method="scrypt"
            ),
            "role": "student",
            "created_at": datetime.now(timezone.utc),
            "last_seen": None
        })

        return jsonify({
            "success": True,
            "message": (
                "Account created successfully! "
                "You can now log in."
            ),
            "redirect": "/login"
        })

    except DuplicateKeyError:
        return jsonify({
            "error": "An account with this email already exists."
        }), 409

    except Exception as error:
        current_app.logger.exception(
            "MongoDB registration failed: %s",
            type(error).__name__
        )

        return jsonify({
            "error": "Registration could not be completed."
        }), 500


# STUDENT LOGIN
@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}

    email = data.get("email", "").strip().lower()
    password = data.get("password", "")

    if not email or not password:
        return jsonify({
            "error": "Enter your email and password."
        }), 400

    try:
        user = users_collection.find_one({
            "email": email
        })

        if (
            not user
            or not check_password_hash(
                user.get("password_hash", ""),
                password
            )
        ):
            return jsonify({
                "error": "Invalid email or password."
            }), 401

        session.clear()
        session.permanent = True

        session["user_id"] = str(user["_id"])
        session["email"] = user["email"]
        session["full_name"] = user["full_name"]
        session["role"] = user.get("role", "student")

        users_collection.update_one(
            {"_id": user["_id"]},
            {"$set": {
                "last_seen": datetime.now(timezone.utc)
            }}
        )

        return jsonify({
            "success": True,
            "redirect": "/dashboard"
        })

    except Exception as error:
        current_app.logger.exception(
            "MongoDB login failed: %s",
            type(error).__name__
        )

        return jsonify({
            "error": "Login could not be completed."
        }), 500


# LOGOUT
@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()

    return jsonify({
        "success": True,
        "redirect": "/login"
    })
