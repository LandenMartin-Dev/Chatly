from datetime import datetime, timedelta

from flask import g, request

from .common import (
    admin_required,
    app,
    connect,
    error,
    g,
    log_admin,
    login_required,
    result,
)


@app.get("/api/admin/users")
@login_required
@admin_required
def admin_users():
    db = connect()

    rows = db.execute("""
        SELECT id, username, display_name, role,
               banned_until, ban_reason, created_at
        FROM users
        ORDER BY id DESC
    """).fetchall()

    db.close()

    return result({"users": [dict(row) for row in rows]})


@app.post("/api/admin/users/<int:user_id>/ban")
@login_required
@admin_required
def admin_ban_user(user_id):
    if user_id == g.user["id"]:
        return error("Cannot ban yourself")

    data = request.get_json(silent=True) or {}

    days = data.get("days", 0)
    reason = data.get("reason", "").strip()[:200]

    if not isinstance(days, int) or days < 0 or days > 3650:
        return error("Days must be between 0 and 3650")

    expiry = None

    if days > 0:
        expiry = (
            datetime.now() + timedelta(days=days)
        ).strftime("%Y-%m-%d %H:%M:%S")

    db = connect()

    target = db.execute(
        "SELECT id FROM users WHERE id = ?", (user_id,)
    ).fetchone()

    if not target:
        db.close()
        return error("User not found", 404)

    db.execute("""
        UPDATE users
        SET banned_until = ?, ban_reason = ?
        WHERE id = ?
    """, (expiry, reason, user_id))

    db.commit()
    db.close()

    log_admin(
        g.user["id"],
        "ban_user",
        f"User {user_id}; days={days}; reason={reason}"
    )

    return result({"success": True})


@app.delete("/api/admin/users/<int:user_id>/ban")
@login_required
@admin_required
def admin_unban_user(user_id):
    db = connect()

    db.execute("""
        UPDATE users
        SET banned_until = NULL, ban_reason = ''
        WHERE id = ?
    """, (user_id,))

    db.commit()
    db.close()

    log_admin(g.user["id"], "unban_user", str(user_id))

    return result({"success": True})


@app.put("/api/admin/users/<int:user_id>/role")
@login_required
@admin_required
def admin_change_role(user_id):
    data = request.get_json(silent=True) or {}
    role = data.get("role")

    if role not in ("user", "admin"):
        return error("Invalid account role")

    if user_id == g.user["id"]:
        return error("Cannot change your own administrator role")

    db = connect()

    target = db.execute(
        "SELECT id FROM users WHERE id = ?", (user_id,)
    ).fetchone()

    if not target:
        db.close()
        return error("User not found", 404)

    db.execute(
        "UPDATE users SET role = ? WHERE id = ?",
        (role, user_id)
    )

    db.commit()
    db.close()

    log_admin(g.user["id"], "change_role", f"{user_id} -> {role}")

    return result({"success": True})


@app.delete("/api/admin/users/<int:user_id>")
@login_required
@admin_required
def admin_delete_user(user_id):
    if user_id == g.user["id"]:
        return error("Cannot delete your own account")

    db = connect()

    target = db.execute(
        "SELECT id FROM users WHERE id = ?", (user_id,)
    ).fetchone()

    if not target:
        db.close()
        return error("User not found", 404)

    # Do not allow deleting an account that owns rooms.
    owned = db.execute("""
        SELECT COUNT(*) AS total FROM rooms WHERE owner_id = ?
    """, (user_id,)).fetchone()["total"]

    if owned:
        db.close()
        return error("Transfer or delete this user's rooms first")


    db.execute("""
    DELETE FROM messages
    WHERE sender_id = ? OR recipient_id = ?
""", (user_id, user_id))
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.commit()
    db.close()

    log_admin(g.user["id"], "delete_user", str(user_id))

    return result({"success": True})


@app.get("/api/admin/rooms")
@login_required
@admin_required
def admin_rooms():
    db = connect()

    rows = db.execute("""
        SELECT rooms.*, users.username AS owner_name,
               COUNT(room_members.user_id) AS member_count
        FROM rooms
        LEFT JOIN users ON users.id = rooms.owner_id
        LEFT JOIN room_members ON room_members.room_id = rooms.id
        GROUP BY rooms.id
        ORDER BY rooms.id DESC
    """).fetchall()

    db.close()

    return result({"rooms": [dict(row) for row in rows]})


@app.delete("/api/admin/rooms/<int:room_id>")
@login_required
@admin_required
def admin_delete_room(room_id):
    if room_id == 1:
        return error("Cannot delete Global Chat")

    db = connect()
    db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
    db.commit()
    db.close()

    log_admin(g.user["id"], "delete_room", str(room_id))

    return result({"success": True})


@app.get("/api/admin/logs")
@login_required
@admin_required
def admin_logs():
    db = connect()

    rows = db.execute("""
        SELECT admin_logs.*, users.username AS admin_name
        FROM admin_logs
        LEFT JOIN users ON users.id = admin_logs.admin_id
        ORDER BY admin_logs.id DESC
        LIMIT 100
    """).fetchall()

    db.close()

    return result({"logs": [dict(row) for row in rows]})
