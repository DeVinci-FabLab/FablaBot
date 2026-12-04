"""The `/roles` messages, the roles taken for a limited time and the history of changes, in the database."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fablabot import db
from fablabot.models.self_role import RoleExpiration, SelfRoleAction, SelfRoleEvent, SelfRoleMessage, SelfRoleMode

if TYPE_CHECKING:
    from datetime import datetime
    import sqlite3


def _read(conn: sqlite3.Connection, row: sqlite3.Row) -> SelfRoleMessage:
    """Build a message from its row and its options."""
    roles = conn.execute(
        "SELECT role_id FROM self_role_option WHERE message_id = ? ORDER BY position", (row["message_id"],)
    ).fetchall()
    return SelfRoleMessage(
        message_id=row["message_id"],
        channel_id=row["channel_id"],
        title=row["title"],
        description=row["description"],
        mode=SelfRoleMode(row["mode"]),
        role_ids=[r["role_id"] for r in roles],
        duration_days=row["duration_days"],
    )


def save_message(guild_id: int, config: SelfRoleMessage) -> None:
    """Record a published message and its roles, replacing what was recorded for it.

    Args:
        guild_id (int): The server.
        config (SelfRoleMessage): The message, with its Discord ID.
    """
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO self_role_message (message_id, guild_id, channel_id, title, description, mode, duration_days) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (message_id) DO UPDATE SET channel_id = excluded.channel_id, "
            "title = excluded.title, description = excluded.description, mode = excluded.mode, "
            "duration_days = excluded.duration_days",
            (
                config.message_id,
                guild_id,
                config.channel_id,
                config.title,
                config.description,
                config.mode.value,
                config.duration_days,
            ),
        )
        conn.execute("DELETE FROM self_role_option WHERE message_id = ?", (config.message_id,))
        conn.executemany(
            "INSERT INTO self_role_option (message_id, position, role_id) VALUES (?, ?, ?)",
            [(config.message_id, position, role_id) for position, role_id in enumerate(config.role_ids)],
        )


def get_message(guild_id: int, message_id: int) -> SelfRoleMessage | None:
    """Read one message of a server.

    Args:
        guild_id (int): The server.
        message_id (int): The Discord message ID.

    Returns:
        SelfRoleMessage | None: The message, or None when it is not a `/roles` message of that server.
    """
    conn = db.connection()
    row = conn.execute(
        "SELECT * FROM self_role_message WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)
    ).fetchone()
    return _read(conn, row) if row else None


def list_messages(guild_id: int) -> list[SelfRoleMessage]:
    """List the messages of a server, oldest first.

    Args:
        guild_id (int): The server.

    Returns:
        list[SelfRoleMessage]: The messages.
    """
    conn = db.connection()
    rows = conn.execute("SELECT * FROM self_role_message WHERE guild_id = ? ORDER BY message_id", (guild_id,)).fetchall()
    return [_read(conn, row) for row in rows]


def guild_ids() -> list[int]:
    """List the servers that have at least one message.

    Returns:
        list[int]: Their IDs.
    """
    rows = db.connection().execute("SELECT DISTINCT guild_id FROM self_role_message ORDER BY guild_id")
    return [row["guild_id"] for row in rows]


def forget_message(guild_id: int, message_id: int) -> bool:
    """Forget a message and its roles.

    Args:
        guild_id (int): The server.
        message_id (int): The Discord message ID.

    Returns:
        bool: True when a message was forgotten.
    """
    with db.transaction() as conn:
        deleted = conn.execute(
            "DELETE FROM self_role_message WHERE guild_id = ? AND message_id = ?", (guild_id, message_id)
        ).rowcount
    return deleted > 0


def forget_role(guild_id: int, role_id: int) -> list[int]:
    """Take a deleted role out of every message of a server and drop its pending expiries.

    Args:
        guild_id (int): The server.
        role_id (int): The deleted role.

    Returns:
        list[int]: The messages that offered it.
    """
    with db.transaction() as conn:
        rows = conn.execute(
            "SELECT o.message_id FROM self_role_option AS o JOIN self_role_message AS m ON m.message_id = o.message_id "
            "WHERE m.guild_id = ? AND o.role_id = ?",
            (guild_id, role_id),
        ).fetchall()
        touched = [row["message_id"] for row in rows]
        conn.executemany("DELETE FROM self_role_option WHERE message_id = ? AND role_id = ?", [(m, role_id) for m in touched])
        conn.execute("DELETE FROM self_role_expiry WHERE guild_id = ? AND role_id = ?", (guild_id, role_id))
    return touched


def set_expiry(guild_id: int, member_id: int, role_id: int, expires_at: datetime | None) -> None:
    """Record when a member's role is taken back, or forget it with None.

    Args:
        guild_id (int): The server.
        member_id (int): The member.
        role_id (int): The role.
        expires_at (datetime | None): Timezone-aware end, or None for a permanent role.
    """
    with db.transaction() as conn:
        if expires_at is None:
            conn.execute(
                "DELETE FROM self_role_expiry WHERE guild_id = ? AND member_id = ? AND role_id = ?",
                (guild_id, member_id, role_id),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO self_role_expiry (guild_id, member_id, role_id, expires_at) VALUES (?, ?, ?, ?)",
                (guild_id, member_id, role_id, expires_at.isoformat()),
            )


def take_due_expiries(now: datetime) -> list[RoleExpiration]:
    """Remove and return the expiries whose time is up; an end SQLite cannot read is due at once.

    Args:
        now (datetime): The current time, timezone-aware.

    Returns:
        list[RoleExpiration]: The roles to take back.
    """
    with db.transaction() as conn:
        where = "unixepoch(expires_at) IS NULL OR unixepoch(expires_at) <= ?"
        rows = conn.execute(f"SELECT guild_id, member_id, role_id FROM self_role_expiry WHERE {where}", (int(now.timestamp()),))
        due = [RoleExpiration(row["guild_id"], row["member_id"], row["role_id"]) for row in rows.fetchall()]
        conn.execute(f"DELETE FROM self_role_expiry WHERE {where}", (int(now.timestamp()),))
    return due


def record_event(guild_id: int, user_id: int, role_id: int, action: SelfRoleAction, now: datetime) -> None:
    """Add a change to the history.

    Args:
        guild_id (int): The server.
        user_id (int): The member.
        role_id (int): The role.
        action (SelfRoleAction): What happened.
        now (datetime): When, timezone-aware.
    """
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO self_role_event (guild_id, user_id, role_id, action, ts_iso) VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, role_id, action.value, now.isoformat()),
        )


def events(guild_id: int, user_id: int | None = None, limit: int | None = None) -> list[SelfRoleEvent]:
    """Read the history of a server, oldest first.

    Args:
        guild_id (int): The server.
        user_id (int | None): Only this member's changes when set.
        limit (int | None): Only the newest ``limit`` changes when set.

    Returns:
        list[SelfRoleEvent]: The changes.
    """
    query = "SELECT ts_iso, user_id, role_id, action FROM self_role_event WHERE guild_id = ?"
    params: list[int] = [guild_id]
    if user_id is not None:
        query += " AND user_id = ?"
        params.append(user_id)
    query += " ORDER BY id DESC"
    if limit is not None:
        query += " LIMIT ?"
        params.append(limit)
    rows = db.connection().execute(query, params).fetchall()
    return [SelfRoleEvent(r["ts_iso"], r["user_id"], r["role_id"], SelfRoleAction(r["action"])) for r in reversed(rows)]


def forget_events(cutoff: datetime) -> int:
    """Delete the history from before ``cutoff``; a date SQLite cannot read stays.

    Args:
        cutoff (datetime): The oldest change kept, timezone-aware.

    Returns:
        int: The number of changes deleted.
    """
    with db.transaction() as conn:
        return conn.execute("DELETE FROM self_role_event WHERE unixepoch(ts_iso) < ?", (int(cutoff.timestamp()),)).rowcount
