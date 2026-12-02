from flask import g, request
from werkzeug.security import check_password_hash, generate_password_hash

from .common import (
    app,
    can_manage_room,
    connect,
    create_access_key,
    create_room_code,
    error,
    get_room,
    is_room_banned,
    is_room_owner,
    login_required,
    now,
    result,
    room_member,
    room_role,
)


@app.get("/api/rooms")
@login_required
def my_rooms():
    db = connect()

    rows = db.execute("""
        SELECT rooms.*, room_members.role AS my_role
        FROM rooms
        JOIN room_members ON room_members.room_id = rooms.id
        WHERE room_members.user_id = ?
        ORDER BY rooms.name
    """, (g.user["id"],)).fetchall()

    db.close()

    return result({"rooms": [dict(row) for row in rows]})


@app.get("/api/rooms/public")
@login_required
def public_rooms():
    db = connect()

    rows = db.execute("""
        SELECT rooms.id, rooms.room_code, rooms.name,
               rooms.description, rooms.avatar, rooms.created_at,
               COUNT(room_members.user_id) AS member_count
        FROM rooms
        LEFT JOIN room_members ON room_members.room_id = rooms.id
        WHERE rooms.visibility = 'public' AND rooms.id != 1
        GROUP BY rooms.id
        ORDER BY rooms.name
    """).fetchall()

    db.close()

    return result({"rooms": [dict(row) for row in rows]})


@app.post("/api/rooms")
@login_required
def create_room():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return error("Invalid room details")

    name = data.get("name", "")
    description = data.get("description", "")
    visibility = data.get("visibility", "public")

    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
        return error("Room name must be 1-40 characters")

    if not isinstance(description, str) or len(description.strip()) > 200:
        return error("Description is too long")

    if visibility not in ("public", "private"):
        return error("Invalid room visibility")

    name = name.strip()
    description = description.strip()

    access_key = None
    key_hash = None

    if visibility == "private":
        access_key = create_access_key()
        key_hash = generate_password_hash(access_key)

    db = connect()
    room_code = create_room_code(db)

    cursor = db.execute("""
        INSERT INTO rooms
        (room_code, name, description, owner_id,
         visibility, access_key_hash, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        room_code, name, description, g.user["id"],
        visibility, key_hash, now()
    ))

    room_id = cursor.lastrowid

    db.execute("""
        INSERT INTO room_members
        (room_id, user_id, role, joined_at)
        VALUES (?, ?, 'owner', ?)
    """, (room_id, g.user["id"], now()))

    db.commit()
    db.close()

    response = {
        "success": True,
        "room_id": room_id,
        "room_code": room_code
    }

    if access_key:
        response["access_key"] = access_key

    return result(response, 201)


@app.post("/api/rooms/<int:room_id>/join")
@login_required
def join_public_room(room_id):
    room = get_room(room_id)

    if not room or room_id == 1:
        return error("Room not found", 404)

    if room["visibility"] != "public":
        return error("This room is private", 403)

    if is_room_banned(room_id, g.user["id"]):
        return error("You are banned from this room", 403)

    db = connect()

    db.execute("""
        INSERT OR IGNORE INTO room_members
        (room_id, user_id, role, joined_at)
        VALUES (?, ?, 'member', ?)
    """, (room_id, g.user["id"], now()))

    db.commit()
    db.close()

    return result({"success": True})


@app.post("/api/rooms/join-private")
@login_required
def join_private_room():
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return error("Invalid room credentials")

    room_code = data.get("room_code", "")
    access_key = data.get("access_key", "")

    if not isinstance(room_code, str) or not isinstance(access_key, str):
        return error("Invalid room credentials")

    room_code = room_code.strip().upper()
    access_key = access_key.strip()

    db = connect()
    room = db.execute("""
        SELECT * FROM rooms
        WHERE room_code = ? AND visibility = 'private'
    """, (room_code,)).fetchone()
    db.close()

    if not room:
        return error("Private room not found", 404)

    if is_room_banned(room["id"], g.user["id"]):
        return error("You are banned from this room", 403)

    if (
        not room["access_key_hash"]
        or not check_password_hash(room["access_key_hash"], access_key)
    ):
        return error("Incorrect access key", 403)

    db = connect()

    db.execute("""
        INSERT OR IGNORE INTO room_members
        (room_id, user_id, role, joined_at)
        VALUES (?, ?, 'member', ?)
    """, (room["id"], g.user["id"], now()))

    db.commit()
    db.close()

    return result({
        "success": True,
        "room_id": room["id"],
        "room_name": room["name"]
    })


@app.post("/api/rooms/<int:room_id>/leave")
@login_required
def leave_room(room_id):
    room = get_room(room_id)

    if not room or room_id == 1:
        return error("Room cannot be left", 400)

    if room["owner_id"] == g.user["id"]:
        return error("Transfer ownership before leaving", 403)

    db = connect()
    db.execute("""
        DELETE FROM room_members
        WHERE room_id = ? AND user_id = ?
    """, (room_id, g.user["id"]))
    db.commit()
    db.close()

    return result({"success": True})


@app.get("/api/rooms/<int:room_id>")
@login_required
def room_information(room_id):
    room = get_room(room_id)

    if not room:
        return error("Room not found", 404)

    if room["visibility"] == "private":
        if not room_member(room_id, g.user["id"]) and g.user["role"] != "admin":
            return error("Private room", 403)

    db = connect()

    count = db.execute("""
        SELECT COUNT(*) AS total FROM room_members
        WHERE room_id = ?
    """, (room_id,)).fetchone()["total"]

    owner = db.execute("""
        SELECT username, display_name
        FROM users WHERE id = ?
    """, (room["owner_id"],)).fetchone() if room["owner_id"] else None

    db.close()

    return result({
        "id": room["id"],
        "room_code": room["room_code"],
        "name": room["name"],
        "description": room["description"],
        "visibility": room["visibility"],
        "avatar": room["avatar"],
        "owner": dict(owner) if owner else None,
        "member_count": count,
        "created_at": room["created_at"],
        "my_role": room_role(room_id, g.user["id"])
    })


@app.put("/api/rooms/<int:room_id>")
@login_required
def edit_room(room_id):
    room = get_room(room_id)

    if not room or room_id == 1:
        return error("Room not found", 404)

    if not is_room_owner(room, g.user):
        return error("Only the room owner or website admin can change settings", 403)

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return error("Invalid room details")

    name = data.get("name", room["name"])
    description = data.get("description", room["description"] or "")
    avatar = data.get("avatar", room["avatar"] or "")
    visibility = data.get("visibility", room["visibility"])

    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
        return error("Invalid room name")

    if (
        not isinstance(description, str)
        or not isinstance(avatar, str)
        or len(description.strip()) > 200
        or len(avatar.strip()) > 500
    ):
        return error("Room profile field is too long")

    if visibility not in ("public", "private"):
        return error("Invalid visibility")

    name = name.strip()
    description = description.strip()
    avatar = avatar.strip()
    access_key = None
    access_key_hash = room["access_key_hash"]

    if visibility == "private" and room["visibility"] != "private":
        access_key = create_access_key()
        access_key_hash = generate_password_hash(access_key)

    db = connect()

    db.execute("""
        UPDATE rooms
        SET name = ?, description = ?, avatar = ?, visibility = ?,
            access_key_hash = ?
        WHERE id = ?
    """, (name, description, avatar, visibility, access_key_hash, room_id))

    db.commit()
    db.close()

    response = {"success": True}
    if access_key:
        response["access_key"] = access_key

    return result(response)


@app.post("/api/rooms/<int:room_id>/regenerate-key")
@login_required
def regenerate_room_key(room_id):
    room = get_room(room_id)

    if not room or room["visibility"] != "private":
        return error("Private room not found", 404)

    if not is_room_owner(room, g.user):
        return error("Room owner permission required", 403)

    new_key = create_access_key()

    db = connect()
    db.execute("""
        UPDATE rooms SET access_key_hash = ? WHERE id = ?
    """, (generate_password_hash(new_key), room_id))
    db.commit()
    db.close()

    return result({
        "success": True,
        "access_key": new_key
    })


@app.delete("/api/rooms/<int:room_id>")
@login_required
def delete_room(room_id):
    room = get_room(room_id)

    if not room or room_id == 1:
        return error("This room cannot be deleted", 403)

    if not is_room_owner(room, g.user):
        return error("Room owner permission required", 403)

    db = connect()
    db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    db.commit()
    db.close()

    return result({"success": True})


@app.get("/api/rooms/<int:room_id>/members")
@login_required
def room_members(room_id):
    room = get_room(room_id)

    if not room:
        return error("Room not found", 404)

    if not room_member(room_id, g.user["id"]) and g.user["role"] != "admin":
        return error("You are not a room member", 403)

    db = connect()

    rows = db.execute("""
        SELECT users.id, users.username, users.display_name,
               users.avatar, room_members.role, room_members.joined_at
        FROM room_members
        JOIN users ON users.id = room_members.user_id
        WHERE room_members.room_id = ?
        ORDER BY room_members.role, users.username
    """, (room_id,)).fetchall()

    db.close()

    return result({"members": [dict(row) for row in rows]})


@app.put("/api/rooms/<int:room_id>/members/<int:user_id>")
@login_required
def change_room_role(room_id, user_id):
    room = get_room(room_id)

    if not room or not is_room_owner(room, g.user):
        return error("Room owner permission required", 403)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error("Invalid room role")

    role = data.get("role")

    if role not in ("member", "moderator"):
        return error("Invalid room role")

    if user_id == room["owner_id"]:
        return error("Cannot change the owner's role")

    db = connect()

    member = db.execute("""
        SELECT role FROM room_members
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id)).fetchone()

    if not member:
        db.close()
        return error("User is not a room member", 404)

    db.execute("""
        UPDATE room_members SET role = ?
        WHERE room_id = ? AND user_id = ?
    """, (role, room_id, user_id))

    db.commit()
    db.close()

    return result({"success": True})


@app.delete("/api/rooms/<int:room_id>/members/<int:user_id>")
@login_required
def remove_room_member(room_id, user_id):
    room = get_room(room_id)

    if not room or not can_manage_room(room, g.user):
        return error("Room moderation permission required", 403)

    if user_id == room["owner_id"]:
        return error("Cannot remove the room owner")

    db = connect()
    db.execute("""
        DELETE FROM room_members
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id))
    db.commit()
    db.close()

    return result({"success": True})


@app.post("/api/rooms/<int:room_id>/ban/<int:user_id>")
@login_required
def ban_room_member(room_id, user_id):
    room = get_room(room_id)

    if not room or not can_manage_room(room, g.user):
        return error("Room moderation permission required", 403)

    if user_id == room["owner_id"] or user_id == g.user["id"]:
        return error("Cannot ban the owner or yourself")

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error("Invalid ban details")

    reason = data.get("reason", "")
    if not isinstance(reason, str):
        return error("Invalid ban reason")
    reason = reason.strip()[:200]

    db = connect()

    db.execute("""
        INSERT OR REPLACE INTO room_bans
        (room_id, user_id, reason, created_at)
        VALUES (?, ?, ?, ?)
    """, (room_id, user_id, reason, now()))

    db.execute("""
        DELETE FROM room_members
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id))

    db.commit()
    db.close()

    return result({"success": True})


@app.delete("/api/rooms/<int:room_id>/ban/<int:user_id>")
@login_required
def unban_room_member(room_id, user_id):
    room = get_room(room_id)

    if not room or not can_manage_room(room, g.user):
        return error("Room moderation permission required", 403)

    db = connect()
    db.execute("""
        DELETE FROM room_bans
        WHERE room_id = ? AND user_id = ?
    """, (room_id, user_id))
    db.commit()
    db.close()

    return result({"success": True})
