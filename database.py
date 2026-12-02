
import sqlite3
import os
from datetime import datetime, timedelta
from cryptography.fernet import Fernet

from config import DATABASE, KEY_FILE, GLOBAL_RETENTION_DAYS


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# --------------------------------------------------
# ENCRYPTION
# --------------------------------------------------

def get_key():
    try:
        with open(KEY_FILE, "rb") as file:
            return file.read()

    except FileNotFoundError:
        directory = os.path.dirname(KEY_FILE)

        if directory:
            os.makedirs(directory, exist_ok=True)

        key = Fernet.generate_key()

        with open(KEY_FILE, "wb") as file:
            file.write(key)

        return key


cipher = Fernet(get_key())


def encrypt_message(message):
    return cipher.encrypt(message.encode()).decode()


def decrypt_message(message):
    return cipher.decrypt(message.encode()).decode()


# --------------------------------------------------
# DATABASE CONNECTION
# --------------------------------------------------

def connect():
    db = sqlite3.connect(DATABASE, timeout=10)
    db.row_factory = sqlite3.Row

    db.execute("PRAGMA foreign_keys = ON")

    return db


# --------------------------------------------------
# DATABASE MIGRATION
# --------------------------------------------------

def migrate_database(db):
    """
    Add new columns to existing databases without
    deleting or resetting existing user data.
    """

    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(users)"
        ).fetchall()
    }

    additions = {
        "notification_enabled": "INTEGER NOT NULL DEFAULT 1",
        "notify_private_messages": "INTEGER NOT NULL DEFAULT 1",
        "notify_mentions": "INTEGER NOT NULL DEFAULT 1",
        "notify_replies": "INTEGER NOT NULL DEFAULT 1",
        "notification_sound": "INTEGER NOT NULL DEFAULT 1",
        "theme": "TEXT NOT NULL DEFAULT 'light'"
    }

    for column, definition in additions.items():
        if column not in columns:
            db.execute(
                f"ALTER TABLE users ADD COLUMN {column} {definition}"
            )


# --------------------------------------------------
# DATABASE INITIALIZATION
# --------------------------------------------------

def init_db():
    db = connect()

    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        display_name TEXT,
        about TEXT DEFAULT '',
        avatar TEXT DEFAULT '',
        role TEXT DEFAULT 'user',
        banned_until TEXT,
        ban_reason TEXT DEFAULT '',
        created_at TEXT NOT NULL,

        notification_enabled INTEGER NOT NULL DEFAULT 1,
        notify_private_messages INTEGER NOT NULL DEFAULT 1,
        notify_mentions INTEGER NOT NULL DEFAULT 1,
        notify_replies INTEGER NOT NULL DEFAULT 1,
        notification_sound INTEGER NOT NULL DEFAULT 1,
        theme TEXT NOT NULL DEFAULT 'light'
    );

    CREATE TABLE IF NOT EXISTS rooms (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        description TEXT DEFAULT '',
        owner_id INTEGER,
        visibility TEXT NOT NULL DEFAULT 'public',
        access_key_hash TEXT,
        avatar TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        FOREIGN KEY(owner_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS room_members (
        room_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        role TEXT DEFAULT 'member',
        joined_at TEXT NOT NULL,
        PRIMARY KEY(room_id, user_id),
        FOREIGN KEY(room_id) REFERENCES rooms(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS room_bans (
        room_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        reason TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        PRIMARY KEY(room_id, user_id),
        FOREIGN KEY(room_id) REFERENCES rooms(id) ON DELETE CASCADE,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        room_id INTEGER,
        sender_id INTEGER NOT NULL,
        recipient_id INTEGER,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(room_id) REFERENCES rooms(id) ON DELETE CASCADE,
        FOREIGN KEY(sender_id) REFERENCES users(id),
        FOREIGN KEY(recipient_id) REFERENCES users(id)
    );

    CREATE TABLE IF NOT EXISTS attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id INTEGER NOT NULL,
        filename TEXT NOT NULL,
        thumbnail_filename TEXT,
        original_filename TEXT,
        mime_type TEXT NOT NULL DEFAULT 'image/webp',
        file_size INTEGER NOT NULL DEFAULT 0,
        encrypted INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,

        FOREIGN KEY(message_id)
            REFERENCES messages(id)
            ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS api_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        token_hash TEXT UNIQUE NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS presence (
        user_id INTEGER PRIMARY KEY,
        last_seen TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS admin_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        admin_id INTEGER,
        action TEXT NOT NULL,
        details TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_messages_room
        ON messages(room_id, id);

    CREATE INDEX IF NOT EXISTS idx_messages_private
        ON messages(sender_id, recipient_id, id);

    CREATE INDEX IF NOT EXISTS idx_attachments_message
        ON attachments(message_id);
    """)

    # Migrate existing databases.
    migrate_database(db)

    # Global Chat is always room ID 1.
    db.execute("""
        INSERT OR IGNORE INTO rooms
        (id, room_code, name, description, owner_id, visibility, created_at)
        VALUES (
            1,
            'GLOBAL',
            'Global Chat',
            'The main LiteChat room',
            NULL,
            'public',
            ?
        )
    """, (now(),))

    db.commit()
    db.close()


# --------------------------------------------------
# MESSAGE RETENTION
# --------------------------------------------------

def cleanup_global_messages():
    cutoff = (
        datetime.now() - timedelta(days=GLOBAL_RETENTION_DAYS)
    ).strftime("%Y-%m-%d %H:%M:%S")

    db = connect()

    # Attachments are deleted automatically through ON DELETE CASCADE.
    db.execute("""
        DELETE FROM messages
        WHERE room_id = 1 AND created_at < ?
    """, (cutoff,))

    db.commit()
    db.close()


# --------------------------------------------------
# MESSAGE HANDLING
# --------------------------------------------------

def save_message(room_id, sender_id, recipient_id, message):
    db = connect()

    cursor = db.execute("""
        INSERT INTO messages
        (room_id, sender_id, recipient_id, body, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (
        room_id,
        sender_id,
        recipient_id,
        encrypt_message(message),
        now()
    ))

    message_id = cursor.lastrowid

    db.commit()
    db.close()

    return message_id


# --------------------------------------------------
# GLOBAL AND ROOM MESSAGES
# --------------------------------------------------

def get_global_messages(room_id, after=0, before=None, limit=50):
    db = connect()

    sender_fields = """
        messages.*,
        users.username AS sender_name,
        users.username AS sender_username,
        users.display_name AS sender_display_name,
        users.avatar AS sender_avatar
    """

    if before is not None:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ?
            AND messages.id < ?
            ORDER BY messages.id DESC
            LIMIT ?
        """, (room_id, before, limit)).fetchall()

        rows = list(reversed(rows))

    elif after:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ?
            AND messages.id > ?
            ORDER BY messages.id ASC
            LIMIT ?
        """, (room_id, after, limit)).fetchall()

    else:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id = ?
            ORDER BY messages.id DESC
            LIMIT ?
        """, (room_id, limit)).fetchall()

        rows = list(reversed(rows))

    db.close()

    return [decode_message(row) for row in rows]


# --------------------------------------------------
# PRIVATE MESSAGES
# --------------------------------------------------

def get_private_messages(
    user_id,
    target_user_id,
    after=0,
    before=None,
    limit=50
):
    db = connect()

    sender_fields = """
        messages.*,
        users.username AS sender_name,
        users.username AS sender_username,
        users.display_name AS sender_display_name,
        users.avatar AS sender_avatar
    """

    if before is not None:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
            AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
            )
            AND messages.id < ?
            ORDER BY messages.id DESC
            LIMIT ?
        """, (
            user_id,
            target_user_id,
            target_user_id,
            user_id,
            before,
            limit
        )).fetchall()

        rows = list(reversed(rows))

    elif after:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
            AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
            )
            AND messages.id > ?
            ORDER BY messages.id ASC
            LIMIT ?
        """, (
            user_id,
            target_user_id,
            target_user_id,
            user_id,
            after,
            limit
        )).fetchall()

    else:
        rows = db.execute(f"""
            SELECT {sender_fields}
            FROM messages
            JOIN users ON users.id = messages.sender_id
            WHERE messages.room_id IS NULL
            AND (
                (messages.sender_id = ? AND messages.recipient_id = ?)
                OR
                (messages.sender_id = ? AND messages.recipient_id = ?)
            )
            ORDER BY messages.id DESC
            LIMIT ?
        """, (
            user_id,
            target_user_id,
            target_user_id,
            user_id,
            limit
        )).fetchall()

        rows = list(reversed(rows))

    db.close()

    return [decode_message(row) for row in rows]


# --------------------------------------------------
# IMAGE ATTACHMENTS
# --------------------------------------------------

def save_attachment(
    message_id,
    filename,
    thumbnail_filename=None,
    original_filename=None,
    mime_type="image/webp",
    file_size=0,
    encrypted=True
):
    db = connect()

    cursor = db.execute("""
        INSERT INTO attachments (
            message_id,
            filename,
            thumbnail_filename,
            original_filename,
            mime_type,
            file_size,
            encrypted,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        message_id,
        filename,
        thumbnail_filename,
        original_filename,
        mime_type,
        file_size,
        1 if encrypted else 0,
        now()
    ))

    attachment_id = cursor.lastrowid

    db.commit()
    db.close()

    return attachment_id


def get_attachments(message_id):
    db = connect()

    rows = db.execute("""
        SELECT *
        FROM attachments
        WHERE message_id = ?
        ORDER BY id ASC
    """, (message_id,)).fetchall()

    db.close()

    return [dict(row) for row in rows]


def get_attachment(attachment_id):
    db = connect()

    row = db.execute("""
        SELECT
            attachments.*,
            messages.room_id,
            messages.sender_id,
            messages.recipient_id
        FROM attachments
        JOIN messages
            ON messages.id = attachments.message_id
        WHERE attachments.id = ?
    """, (attachment_id,)).fetchone()

    db.close()

    return dict(row) if row else None


def delete_attachment(attachment_id):
    db = connect()

    row = db.execute("""
        SELECT filename, thumbnail_filename
        FROM attachments
        WHERE id = ?
    """, (attachment_id,)).fetchone()

    if not row:
        db.close()
        return None

    db.execute("""
        DELETE FROM attachments
        WHERE id = ?
    """, (attachment_id,))

    db.commit()
    db.close()

    return dict(row)


# --------------------------------------------------
# MESSAGE DECODING
# --------------------------------------------------

def decode_message(row):
    keys = row.keys()

    username = (
        row["sender_username"]
        if "sender_username" in keys
        else row["sender_name"]
    )

    display_name = (
        row["sender_display_name"]
        if "sender_display_name" in keys
        else username
    )

    avatar = (
        row["sender_avatar"]
        if "sender_avatar" in keys
        else ""
    )

    message = {
        "id": row["id"],
        "sender_id": row["sender_id"],

        # Existing compatibility field
        "sender_name": username,

        # New sender information
        "sender_username": username,
        "sender_display_name": display_name or username,
        "sender_avatar": avatar or "",

        "message": decrypt_message(row["body"]),
        "created_at": row["created_at"]
    }

    message["attachments"] = get_attachments(message["id"])

    return message
