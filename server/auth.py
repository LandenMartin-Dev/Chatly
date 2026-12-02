from datetime import datetime

from flask import g, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .common import (
    app,
    connect,
    error,
    login_required,
    make_token,
    now,
    result,
    token_hash,
)


@app.post("/api/register")
def register():
    data = request.get_json(silent=True) or {}

    username = data.get("username", "").strip()
    password = data.get("password", "")

    if len(username) < 3 or len(username) > 24:
        return error("Username must be 3-24 characters")

    if not username.replace("_", "").isalnum():
        return error("Username can only contain letters, numbers and underscores")

    if len(password) < 8:
        return error("Password must be at least 8 characters")

    db = connect()

    try:
        cursor = db.execute("""
            INSERT INTO users
            (username, password_hash, display_name, created_at)
            VALUES (?, ?, ?, ?)
        """, (
            username,
            generate_password_hash(password),
            username,
            now()
        ))

        user_id = cursor.lastrowid
        db.commit()

    except Exception:
        db.close()
        return error("Username is already taken")

    db.close()

    session["user_id"] = user_id
    session.permanent = True
    token = make_token(user_id)

    return result({
        "user": {
            "id": user_id,
            "username": username,
            "display_name": username,
            "role": "user"
        },
        "token": token
    }, 201)


@app.post("/api/login")
def login():
    data = request.get_json(silent=True) or {}

    username = data.get("username", "").strip()
    password = data.get("password", "")

    db = connect()
    user = db.execute(
        "SELECT * FROM users WHERE username = ?",
        (username,)
    ).fetchone()
    db.close()

    if not user or not check_password_hash(
        user["password_hash"], password
    ):
        return error("Incorrect username or password", 401)

    if user["banned_until"]:
        try:
            expiry = datetime.strptime(
                user["banned_until"], "%Y-%m-%d %H:%M:%S"
            )
            if expiry > datetime.now():
                return error("Your account is suspended", 403)
        except ValueError:
            return error("Account suspension record is invalid", 403)

    session["user_id"] = user["id"]
    session.permanent = True
    token = make_token(user["id"])

    return result({
        "user": {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "role": user["role"]
        },
        "token": token
    })


@app.post("/api/logout")
@login_required
def logout():
    authorization = request.headers.get("Authorization", "")

    if authorization.startswith("Bearer "):
        db = connect()
        db.execute(
            "DELETE FROM api_tokens WHERE token_hash = ?",
            (token_hash(authorization[7:]),)
        )
        db.commit()
        db.close()

    session.clear()
    return result({"success": True})


@app.get("/api/me")
@login_required
def me():
    user = g.user

    return result({
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "about": user["about"],
        "avatar": user["avatar"],
        "role": user["role"],
        "created_at": user["created_at"],

        "settings": {
            "notify_private_messages": bool(user["notify_private_messages"]),
            "notify_mentions": bool(user["notify_mentions"]),
            "notify_replies": bool(user["notify_replies"]),
            "notification_sound": bool(user["notification_sound"]),
            "theme": user["theme"],
            "notification_enabled": bool(user["notification_enabled"]),
        }
    })
