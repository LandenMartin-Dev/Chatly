import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO

from cryptography.fernet import Fernet
from flask import Flask, g, jsonify, request, session
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.security import generate_password_hash

from database import (
    cleanup_global_messages,
    connect,
    decode_message,
    get_attachment,
    get_key,
    init_db,
    now,
    save_attachment,
    save_message,
)
from .init import (
    ADMIN_PASSWORD,
    ADMIN_USERNAME,
    MESSAGE_PAGE_SIZE,
    SECRET_KEY,
)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

app = Flask(__name__, root_path=BASE_DIR)
app.secret_key = SECRET_KEY
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = False
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

UPLOAD_DIR = os.path.join(BASE_DIR, "uploads", "images")
THUMBNAIL_DIR = os.path.join(BASE_DIR, "uploads", "thumbnails")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(THUMBNAIL_DIR, exist_ok=True)

IMAGE_CIPHER = Fernet(get_key())
MAX_IMAGE_DIMENSION = 1920
THUMBNAIL_DIMENSION = 320
IMAGE_QUALITY = 85


def result(data=None, status=200):
    return jsonify(data or {}), status


def error(message, status=400):
    return jsonify({"error": message}), status


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make_token(user_id):
    token = secrets.token_urlsafe(40)

    db = connect()
    db.execute("""
        INSERT INTO api_tokens (user_id, token_hash, created_at)
        VALUES (?, ?, ?)
    """, (user_id, token_hash(token), now()))
    db.commit()
    db.close()

    return token


def log_admin(admin_id, action, details=""):
    db = connect()
    db.execute("""
        INSERT INTO admin_logs (admin_id, action, details, created_at)
        VALUES (?, ?, ?, ?)
    """, (admin_id, action, details, now()))
    db.commit()
    db.close()


def login_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        user = None

        authorization = request.headers.get("Authorization", "")

        if authorization.startswith("Bearer "):
            token = authorization[7:]

            db = connect()
            row = db.execute("""
                SELECT users.*
                FROM api_tokens
                JOIN users ON users.id = api_tokens.user_id
                WHERE api_tokens.token_hash = ?
            """, (token_hash(token),)).fetchone()
            db.close()

            user = row

        elif session.get("user_id"):
            db = connect()
            user = db.execute("""
                SELECT * FROM users WHERE id = ?
            """, (session["user_id"],)).fetchone()
            db.close()

        if not user:
            return error("Login required", 401)

        if user["banned_until"]:
            try:
                expiry = datetime.strptime(
                    user["banned_until"], "%Y-%m-%d %H:%M:%S"
                )
                if expiry > datetime.now():
                    return error("Account suspended: " +
                                 (user["ban_reason"] or "No reason given"), 403)
            except ValueError:
                return error("Invalid account suspension record", 403)

        g.user = user
        return function(*args, **kwargs)

    return wrapper


def admin_required(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        if g.user["role"] != "admin":
            return error("Website administrator permission required", 403)
        return function(*args, **kwargs)

    return wrapper


def get_room(room_id):
    db = connect()
    room = db.execute(
        "SELECT * FROM rooms WHERE id = ?", (room_id,)
    ).fetchone()
    db.close()
    return room


def room_role(room_id, user_id):
    db = connect()
    row = db.execute("""
        SELECT role FROM room_members
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id)).fetchone()
    db.close()
    return row["role"] if row else None


def is_room_banned(room_id, user_id):
    db = connect()
    row = db.execute("""
        SELECT 1 FROM room_bans
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id)).fetchone()
    db.close()
    return row is not None


def can_manage_room(room, user):
    return (
        user["role"] == "admin"
        or room["owner_id"] == user["id"]
        or room_role(room["id"], user["id"]) == "moderator"
    )


def is_room_owner(room, user):
    return (
        user["role"] == "admin"
        or room["owner_id"] == user["id"]
    )


def room_member(room_id, user_id):
    return room_role(room_id, user_id) is not None


def message_rows(query, params):
    db = connect()
    rows = db.execute(query, params).fetchall()
    db.close()
    return rows


def format_messages(rows):
    messages = []

    db = connect()

    for row in rows:
        message = decode_message(row)
        keys = row.keys()

        message["sender_username"] = (
            row["sender_username"]
            if "sender_username" in keys
            else row["sender_name"]
        )

        message["sender_display_name"] = (
            row["sender_display_name"]
            if "sender_display_name" in keys
            else message["sender_username"]
        )

        message["sender_avatar"] = (
            row["sender_avatar"]
            if "sender_avatar" in keys
            else ""
        )

        message["reply_to"] = None

        reply_to_id = (
            row["reply_to_id"]
            if "reply_to_id" in keys
            else None
        )

        if reply_to_id:
            original = db.execute("""
                SELECT
                    messages.*,
                    users.username AS sender_name,
                    users.username AS sender_username,
                    users.display_name AS sender_display_name,
                    users.avatar AS sender_avatar
                FROM messages
                JOIN users ON users.id = messages.sender_id
                WHERE messages.id = ?
            """, (reply_to_id,)).fetchone()

            if original:
                original_message = decode_message(original)

                message["reply_to"] = {
                    "id": original["id"],
                    "sender_id": original["sender_id"],
                    "sender_username": original["sender_username"],
                    "sender_display_name": original["sender_display_name"],
                    "message": original_message["message"]
                }

        messages.append(message)

    db.close()

    return messages


def validate_reply_target(reply_to_id, room_id, recipient_id):
    if reply_to_id in (None, "", 0):
        return None

    try:
        reply_to_id = int(reply_to_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid reply message")

    db = connect()

    if room_id is not None:
        target = db.execute("""
            SELECT id
            FROM messages
            WHERE id = ?
              AND room_id = ?
              AND recipient_id IS NULL
        """, (reply_to_id, room_id)).fetchone()

    else:
        target = db.execute("""
            SELECT id
            FROM messages
            WHERE id = ?
              AND room_id IS NULL
              AND (
                  (sender_id = ? AND recipient_id = ?)
                  OR
                  (sender_id = ? AND recipient_id = ?)
              )
        """, (
            reply_to_id,
            g.user["id"], recipient_id,
            recipient_id, g.user["id"]
        )).fetchone()

    db.close()

    if not target:
        raise ValueError("Original message not found in this conversation")

    return reply_to_id


def create_room_code(db):
    # 6 characters, excluding easily confused characters.
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

    for _ in range(20):
        code = "".join(
            secrets.choice(alphabet) for _ in range(6)
        )

        existing = db.execute(
            "SELECT 1 FROM rooms WHERE room_code = ?",
            (code,)
        ).fetchone()

        if not existing:
            return code

    raise RuntimeError("Unable to generate a unique room ID")


def create_access_key():
    # Six-digit numeric access code.
    return f"{secrets.randbelow(1000000):06d}"


def encrypt_image_file(data):
    return IMAGE_CIPHER.encrypt(data)


def decrypt_image_file(data):
    return IMAGE_CIPHER.decrypt(data)


def save_encrypted_file(directory, filename, data):
    path = os.path.join(directory, filename)

    encrypted = encrypt_image_file(data)

    with open(path, "wb") as file:
        file.write(encrypted)

    return path


def delete_image_files(filename, thumbnail_filename=None):
    if filename:
        path = os.path.join(UPLOAD_DIR, os.path.basename(filename))

        if os.path.exists(path):
            os.remove(path)

    if thumbnail_filename:
        path = os.path.join(
            THUMBNAIL_DIR,
            os.path.basename(thumbnail_filename)
        )

        if os.path.exists(path):
            os.remove(path)


def process_image(file):
    raw_data = file.read()

    if not raw_data:
        raise ValueError("Empty image file")

    if len(raw_data) > 10 * 1024 * 1024:
        raise ValueError("Image exceeds the 10 MB upload limit")

    try:
        image = Image.open(BytesIO(raw_data))

        if image.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError("Only JPEG, PNG and WebP images are supported")

        image.load()
        image = ImageOps.exif_transpose(image)

        # Preserve transparency where possible.
        if "A" in image.getbands():
            image = image.convert("RGBA")
        else:
            image = image.convert("RGB")

        # Resize the main image.
        image.thumbnail(
            (MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION),
            Image.Resampling.LANCZOS
        )

        output = BytesIO()

        image.save(
            output,
            format="WEBP",
            quality=IMAGE_QUALITY,
            method=5
        )

        image_data = output.getvalue()

        # Generate thumbnail.
        thumbnail = image.copy()

        thumbnail.thumbnail(
            (THUMBNAIL_DIMENSION, THUMBNAIL_DIMENSION),
            Image.Resampling.LANCZOS
        )

        thumbnail_output = BytesIO()

        thumbnail.save(
            thumbnail_output,
            format="WEBP",
            quality=80,
            method=4
        )

        thumbnail_data = thumbnail_output.getvalue()

        return image_data, thumbnail_data

    except UnidentifiedImageError:
        raise ValueError("Invalid image file")

    except OSError:
        raise ValueError("Unable to process this image")


def upload_image_message(room_id, recipient_id):
    file = request.files.get("image")

    if not file:
        return error("No image selected")

    caption = request.form.get("message", "").strip()
    reply_to_id = request.form.get("reply_to_id")

    try:
        reply_to_id = validate_reply_target(
            reply_to_id, room_id, recipient_id
        )
    except ValueError as exc:
        return error(str(exc))

    if len(caption) > 1000:
        return error("Caption must not exceed 1000 characters")

    try:
        image_data, thumbnail_data = process_image(file)

    except ValueError as exc:
        return error(str(exc))

    filename = uuid.uuid4().hex + ".webp.enc"
    thumbnail_filename = uuid.uuid4().hex + ".webp.enc"

    image_path = None
    thumbnail_path = None
    message_id = None

    try:
        image_path = save_encrypted_file(
            UPLOAD_DIR,
            filename,
            image_data
        )

        thumbnail_path = save_encrypted_file(
            THUMBNAIL_DIR,
            thumbnail_filename,
            thumbnail_data
        )


        reply_to_id = request.form.get("reply_to_id")

        if reply_to_id:
            reply_to_id = validate_reply_target(
                reply_to_id,
                room_id,
                recipient_id
            )


        # Create a normal message record.
        message_id = save_message(
            room_id,
            g.user["id"],
            recipient_id,
            caption
        )

        # Link to the original message if this is a reply.
        if reply_to_id:
            db = connect()
            db.execute("""
                UPDATE messages
                SET reply_to_id = ?
                WHERE id = ?
            """, (reply_to_id, message_id))
            db.commit()
            db.close()

        attachment_id = save_attachment(
            message_id=message_id,
            filename=filename,
            thumbnail_filename=thumbnail_filename,
            original_filename=os.path.basename(file.filename or "image"),
            mime_type="image/webp",
            file_size=len(image_data),
            encrypted=True
        )

        return result({
            "success": True,
            "message_id": message_id,
            "attachment_id": attachment_id
        }, 201)

    except Exception:
        # Clean up files if the database operation fails.
        if image_path and os.path.exists(image_path):
            os.remove(image_path)

        if thumbnail_path and os.path.exists(thumbnail_path):
            os.remove(thumbnail_path)

        if message_id:
            db = connect()
            db.execute(
                "DELETE FROM messages WHERE id = ?",
                (message_id,)
            )
            db.commit()
            db.close()

        app.logger.exception("Image upload failed")
        return error("Image upload failed", 500)


def can_access_attachment(attachment):
    user_id = g.user["id"]

    room_id = attachment["room_id"]

    # Global Chat.
    if room_id == 1:
        return True

    # Chatroom image.
    if room_id is not None:
        if is_room_banned(room_id, user_id):
            return False

        if g.user["role"] == "admin":
            return True

        return room_member(room_id, user_id)

    # Private message image.
    return (
        attachment["sender_id"] == user_id
        or attachment["recipient_id"] == user_id
    )


def ensure_user_settings_columns():
    db = connect()

    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(users)"
        ).fetchall()
    }

    additions = {
        "notify_private_messages": "INTEGER NOT NULL DEFAULT 1",
        "notify_mentions": "INTEGER NOT NULL DEFAULT 1",
        "notify_replies": "INTEGER NOT NULL DEFAULT 1",
        "notification_sound": "INTEGER NOT NULL DEFAULT 1",
        "theme": "TEXT NOT NULL DEFAULT 'light'",
        "notification_enabled": "INTEGER NOT NULL DEFAULT 1",
}

    for column, definition in additions.items():
        if column not in columns:
            db.execute(
                f"ALTER TABLE users ADD COLUMN {column} {definition}"
            )

    db.commit()
    db.close()


def ensure_message_reply_column():
    db = connect()

    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(messages)"
        ).fetchall()
    }

    if "reply_to_id" not in columns:
        db.execute("""
            ALTER TABLE messages
            ADD COLUMN reply_to_id INTEGER
        """)

    db.commit()
    db.close()


def create_default_admin():
    db = connect()

    existing = db.execute(
        "SELECT id FROM users WHERE username = ?",
        (ADMIN_USERNAME,)
    ).fetchone()

    if not existing:
        db.execute("""
            INSERT INTO users
            (username, password_hash, display_name, role, created_at)
            VALUES (?, ?, ?, 'admin', ?)
        """, (
            ADMIN_USERNAME,
            generate_password_hash(ADMIN_PASSWORD),
            ADMIN_USERNAME,
            now()
        ))

    db.commit()
    db.close()

init_db()
ensure_user_settings_columns()
ensure_message_reply_column()
create_default_admin()
cleanup_global_messages()
