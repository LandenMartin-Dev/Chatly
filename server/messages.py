import os
from io import BytesIO

from flask import g, request, send_file

from .common import (
    MESSAGE_PAGE_SIZE,
    THUMBNAIL_DIR,
    UPLOAD_DIR,
    app,
    can_access_attachment,
    can_manage_room,
    cleanup_global_messages,
    connect,
    decrypt_image_file,
    error,
    format_messages,
    get_attachment,
    get_room,
    is_room_banned,
    login_required,
    message_rows,
    result,
    room_member,
    save_message,
    upload_image_message,
    validate_reply_target,
)


@app.get("/api/messages/global")
@login_required
def get_global_messages():
    room_id = request.args.get("room_id", 1, type=int)
    after = request.args.get("after", 0, type=int)
    before = request.args.get("before", type=int)
    limit = min(request.args.get("limit", MESSAGE_PAGE_SIZE, type=int), 100)

    room = get_room(room_id)

    if not room:
        return error("Room not found", 404)

    if room_id != 1:
        if is_room_banned(room_id, g.user["id"]):
            return error("You are banned from this room", 403)

        if not room_member(room_id, g.user["id"]):
            return error("Join this room first", 403)

    if room_id == 1:
        cleanup_global_messages()

    if before:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ? AND messages.id < ?
            ORDER BY messages.id DESC LIMIT ?
        """, (room_id, before, limit))
        rows = list(reversed(rows))
    
    elif after:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ? AND messages.id > ?
            ORDER BY messages.id ASC LIMIT ?
        """, (room_id, after, limit))
    else:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ?
            ORDER BY messages.id DESC LIMIT ?
        """, (room_id, limit))
        rows = list(reversed(rows))


    return result({"messages": format_messages(rows)})


@app.post("/api/messages/global")
@login_required
def send_global_message():
    data = request.get_json(silent=True) or {}

    room_id = data.get("room_id", 1)
    message = data.get("message", "").strip()
    reply_to_id = data.get("reply_to_id")

    if not isinstance(room_id, int):
        return error("Invalid room ID")

    if not message or len(message) > 1000:
        return error("Message must be 1-1000 characters")

    room = get_room(room_id)

    if not room:
        return error("Room not found", 404)

    if room_id != 1:
        if is_room_banned(room_id, g.user["id"]):
            return error("You are banned from this room", 403)

        if not room_member(room_id, g.user["id"]):
            return error("Join this room first", 403)

    try:
        reply_to_id = validate_reply_target(
            reply_to_id, room_id, None
        )
    except ValueError as exc:
        return error(str(exc))

    message_id = save_message(
        room_id, g.user["id"], None, message
    )

    if reply_to_id:
        db = connect()
        db.execute("""
            UPDATE messages
            SET reply_to_id = ?
            WHERE id = ?
        """, (reply_to_id, message_id))
        db.commit()
        db.close()

    return result({
        "success": True,
        "message_id": message_id
    }, 201)


@app.get("/api/messages/private/<int:user_id>")
@login_required
def get_private_messages(user_id):
    after = request.args.get("after", 0, type=int)
    before = request.args.get("before", type=int)
    limit = min(request.args.get("limit", MESSAGE_PAGE_SIZE, type=int), 100)

    db = connect()
    other = db.execute(
        "SELECT id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    db.close()

    if not other:
        return error("User not found", 404)

    if before:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
              AND messages.id < ?
              AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
              )
            ORDER BY messages.id DESC LIMIT ?
        """, (
            before,
            g.user["id"], user_id,
            user_id, g.user["id"],
            limit
        ))
        rows = list(reversed(rows))
    
    elif after:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
              AND messages.id > ?
              AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
              )
            ORDER BY messages.id ASC LIMIT ?
        """, (
            after,
            g.user["id"], user_id,
            user_id, g.user["id"],
            limit
        ))
    else:
        rows = message_rows("""
            SELECT
                messages.*,
                users.username AS sender_name,
                users.username AS sender_username,
                users.display_name AS sender_display_name,
                users.avatar AS sender_avatar
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
              AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
              )
            ORDER BY messages.id DESC LIMIT ?
        """, (
            g.user["id"], user_id,
            user_id, g.user["id"],
            limit
        ))
        rows = list(reversed(rows))


    return result({"messages": format_messages(rows)})


@app.post("/api/messages/private/<int:user_id>")
@login_required
def send_private_message(user_id):
    data = request.get_json(silent=True) or {}

    message = data.get("message", "").strip()
    reply_to_id = data.get("reply_to_id")

    if user_id == g.user["id"]:
        return error("Cannot message yourself")

    if not message or len(message) > 1000:
        return error("Message must be 1-1000 characters")

    db = connect()
    recipient = db.execute(
        "SELECT id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    db.close()

    if not recipient:
        return error("User not found", 404)

    try:
        reply_to_id = validate_reply_target(
            reply_to_id, None, user_id
        )
    except ValueError as exc:
        return error(str(exc))

    message_id = save_message(
        None, g.user["id"], user_id, message
    )

    if reply_to_id:
        db = connect()
        db.execute("""
            UPDATE messages
            SET reply_to_id = ?
            WHERE id = ?
        """, (reply_to_id, message_id))
        db.commit()
        db.close()

    return result({
        "success": True,
        "message_id": message_id
    }, 201)


@app.post("/api/messages/global/image")
@login_required
def send_global_image():
    room_id = request.form.get("room_id", "1", type=int)

    if room_id is None:
        return error("Invalid room ID")

    room = get_room(room_id)

    if not room:
        return error("Room not found", 404)

    if room_id != 1:
        if is_room_banned(room_id, g.user["id"]):
            return error("You are banned from this room", 403)

        if not room_member(room_id, g.user["id"]):
            return error("Join this room first", 403)

    return upload_image_message(room_id, None)


@app.post("/api/messages/private/<int:user_id>/image")
@login_required
def send_private_image(user_id):
    if user_id == g.user["id"]:
        return error("Cannot message yourself")

    db = connect()

    recipient = db.execute(
        "SELECT id FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()

    db.close()

    if not recipient:
        return error("User not found", 404)

    return upload_image_message(None, user_id)


@app.get("/api/attachments/<int:attachment_id>")
@login_required
def view_attachment(attachment_id):
    attachment = get_attachment(attachment_id)

    if not attachment:
        return error("Image not found", 404)

    if not can_access_attachment(attachment):
        return error("You cannot access this image", 403)

    thumbnail = request.args.get("thumbnail") == "1"
    download = request.args.get("download") == "1"

    if thumbnail:
        filename = attachment["thumbnail_filename"]
        directory = THUMBNAIL_DIR
    else:
        filename = attachment["filename"]
        directory = UPLOAD_DIR

    if not filename:
        return error("Image file not found", 404)

    filename = os.path.basename(filename)
    path = os.path.join(directory, filename)

    if not os.path.isfile(path):
        return error("Image file is missing", 404)

    try:
        with open(path, "rb") as file:
            encrypted = file.read()

        image_data = decrypt_image_file(encrypted)

    except Exception:
        app.logger.exception("Unable to decrypt image")
        return error("Unable to load image", 500)

    response = send_file(
        BytesIO(image_data),
        mimetype="image/webp",
        as_attachment=download,
        download_name=(
            attachment["original_filename"] or "image.webp"
            if download else "image.webp"
        ),
        max_age=0
    )

    response.headers["Cache-Control"] = "private, no-store"

    return response


@app.delete("/api/messages/<int:message_id>")
@login_required
def delete_message(message_id):
    db = connect()

    message = db.execute(
        "SELECT * FROM messages WHERE id = ?",
        (message_id,)
    ).fetchone()

    if not message:
        db.close()
        return error("Message not found", 404)

    allowed = message["sender_id"] == g.user["id"]

    if message["room_id"]:
        room = db.execute(
            "SELECT * FROM rooms WHERE id = ?",
            (message["room_id"],)
        ).fetchone()

        if room and can_manage_room(room, g.user):
            allowed = True

    if g.user["role"] == "admin":
        allowed = True

    if not allowed:
        db.close()
        return error("Permission denied", 403)

    db.execute(
        "DELETE FROM messages WHERE id = ?", (message_id,)
    )

    db.commit()
    db.close()

    return result({"success": True})
