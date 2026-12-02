import os
import uuid
from datetime import datetime, timedelta
from io import BytesIO

from flask import g, request, send_file

from .common import (
    UPLOAD_DIR,
    app,
    connect,
    decrypt_image_file,
    error,
    login_required,
    now,
    process_image,
    result,
    save_encrypted_file,
)


@app.put("/api/profile")
@login_required
def update_profile():
    data = request.get_json(silent=True) or {}

    display_name = data.get(
        "display_name", g.user["display_name"]
    )

    about = data.get(
        "about", g.user["about"]
    )

    avatar = data.get(
        "avatar", g.user["avatar"]
    )

    if not all(isinstance(x, str) for x in (
        display_name, about, avatar
    )):
        return error("Invalid profile information")

    display_name = display_name.strip()
    about = about.strip()
    avatar = avatar.strip()

    if not display_name or len(display_name) > 32:
        return error("Display name must be 1-32 characters")

    if len(about) > 200:
        return error("Description must not exceed 200 characters")

    if len(avatar) > 500:
        return error("Avatar URL is too long")

    settings = data.get("settings", {})

    if not isinstance(settings, dict):
        return error("Invalid settings")

    notify_private = settings.get(
        "notify_private_messages",
        g.user["notify_private_messages"]
    )

    notify_mentions = settings.get(
        "notify_mentions",
        g.user["notify_mentions"]
    )

    notify_replies = settings.get(
        "notify_replies",
        g.user["notify_replies"]
    )

    notification_sound = settings.get(
        "notification_sound",
        g.user["notification_sound"]
    )

    theme = settings.get(
        "theme",
        g.user["theme"]
    )

    for value in (
        notify_private,
        notify_mentions,
        notify_replies,
        notification_sound
    ):
        if value not in (True, False, 0, 1):
            return error("Invalid notification setting")

    if theme not in ("light", "dark"):
        return error("Theme must be light or dark")

    db = connect()

    db.execute("""
        UPDATE users
        SET
            display_name = ?,
            about = ?,
            avatar = ?,
            notify_private_messages = ?,
            notify_mentions = ?,
            notify_replies = ?,
            notification_sound = ?,
            theme = ?
        WHERE id = ?
    """, (
        display_name,
        about,
        avatar,
        int(notify_private),
        int(notify_mentions),
        int(notify_replies),
        int(notification_sound),
        theme,
        g.user["id"]
    ))

    db.commit()
    db.close()

    return result({"success": True})


@app.post("/api/profile/avatar")
@login_required
def upload_profile_avatar():
    file = request.files.get("image")

    if not file:
        return error("No image selected")

    try:
        image_data, _ = process_image(file)
    except ValueError as exc:
        return error(str(exc))

    filename = uuid.uuid4().hex + ".webp.enc"

    try:
        save_encrypted_file(
            UPLOAD_DIR,
            filename,
            image_data
        )

        avatar_url = f"/api/avatars/{filename}"

        db = connect()
        db.execute("""
            UPDATE users
            SET avatar = ?
            WHERE id = ?
        """, (avatar_url, g.user["id"]))
        db.commit()
        db.close()

        return result({
            "success": True,
            "avatar": avatar_url
        })

    except Exception:
        path = os.path.join(UPLOAD_DIR, filename)

        if os.path.exists(path):
            os.remove(path)

        app.logger.exception("Avatar upload failed")
        return error("Avatar upload failed", 500)


@app.get("/api/avatars/<filename>")
@login_required
def get_profile_avatar(filename):
    filename = os.path.basename(filename)
    avatar_url = f"/api/avatars/{filename}"

    db = connect()
    user = db.execute("""
        SELECT id FROM users
        WHERE avatar = ?
    """, (avatar_url,)).fetchone()
    db.close()

    if not user:
        return error("Avatar not found", 404)

    path = os.path.join(UPLOAD_DIR, filename)

    if not os.path.isfile(path):
        return error("Avatar file not found", 404)

    try:
        with open(path, "rb") as file:
            encrypted = file.read()

        image_data = decrypt_image_file(encrypted)

        response = send_file(
            BytesIO(image_data),
            mimetype="image/webp",
            max_age=0
        )

        response.headers["Cache-Control"] = "private, no-store"
        return response

    except Exception:
        app.logger.exception("Unable to load avatar")
        return error("Unable to load avatar", 500)


@app.get("/api/users")
@login_required
def users():
    db = connect()

    rows = db.execute("""
        SELECT id, username, display_name, avatar
        FROM users
        WHERE id != ?
        ORDER BY username
    """, (g.user["id"],)).fetchall()

    db.close()

    return result({
        "users": [dict(row) for row in rows]
    })


@app.get("/api/conversations")
@login_required
def conversations():
    db = connect()

    rows = db.execute("""
        SELECT
            users.id,
            users.username,
            users.display_name,
            users.avatar,
            MAX(messages.id) AS last_message_id,
            MAX(messages.created_at) AS last_message_at
        FROM messages
        JOIN users ON users.id = CASE
            WHEN messages.sender_id = ?
            THEN messages.recipient_id
            ELSE messages.sender_id
        END
        WHERE messages.room_id IS NULL
          AND (
              messages.sender_id = ?
              OR messages.recipient_id = ?
          )
        GROUP BY users.id
        ORDER BY MAX(messages.id) DESC
    """, (
        g.user["id"],
        g.user["id"],
        g.user["id"]
    )).fetchall()

    db.close()

    return result({
        "conversations": [dict(row) for row in rows]
    })


@app.get("/api/users/<int:user_id>")
@login_required
def user_profile(user_id):
    db = connect()

    user = db.execute("""
        SELECT id, username, display_name, about, avatar, created_at
        FROM users WHERE id = ?
    """, (user_id,)).fetchone()

    db.close()

    if not user:
        return error("User not found", 404)

    return result(dict(user))


@app.post("/api/heartbeat")
@login_required
def heartbeat():
    db = connect()

    db.execute("""
        INSERT INTO presence (user_id, last_seen)
        VALUES (?, ?)
        ON CONFLICT(user_id)
        DO UPDATE SET last_seen = excluded.last_seen
    """, (g.user["id"], now()))

    db.commit()
    db.close()

    return result({"success": True})


@app.get("/api/status")
@login_required
def status():
    cutoff = (
        datetime.now() - timedelta(seconds=90)
    ).strftime("%Y-%m-%d %H:%M:%S")

    db = connect()

    count = db.execute("""
        SELECT COUNT(*) AS total
        FROM presence
        WHERE last_seen >= ?
    """, (cutoff,)).fetchone()["total"]

    db.close()

    return result({"online": count})
