import time

import aiosqlite

_db: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    username TEXT NOT NULL,
    moderator_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    rule TEXT NOT NULL,
    note TEXT,
    duration INTEGER,
    created_at INTEGER NOT NULL,
    auto_detected INTEGER NOT NULL DEFAULT 0,
    log_message_id INTEGER,
    forum_thread_id INTEGER,
    forum_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_cases_user ON cases(user_id);
CREATE TABLE IF NOT EXISTS forum_threads (
    user_id INTEGER PRIMARY KEY,
    thread_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS temp_bans (
    user_id INTEGER PRIMARY KEY,
    unban_at INTEGER NOT NULL,
    case_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    message_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    author_id INTEGER NOT NULL,
    author_name TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
"""

CASE_COLUMNS = {"rule", "note", "log_message_id", "forum_thread_id", "forum_message_id"}


async def init(path: str = "modbot.db") -> None:
    global _db
    _db = await aiosqlite.connect(path)
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _db.commit()


def _d(row):
    return dict(row) if row else None


# ---- cases ----
async def create_case(*, user_id, username, moderator_id, action, rule, note, duration, auto) -> int:
    cur = await _db.execute(
        "INSERT INTO cases (user_id, username, moderator_id, action, rule, note, duration, created_at, auto_detected)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (user_id, username, moderator_id, action, rule, note, duration, int(time.time()), int(auto)),
    )
    await _db.commit()
    return cur.lastrowid


async def get_case(case_id: int):
    cur = await _db.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,))
    return _d(await cur.fetchone())


async def get_case_by_log_message(message_id: int):
    cur = await _db.execute("SELECT * FROM cases WHERE log_message_id = ?", (message_id,))
    return _d(await cur.fetchone())


async def update_case(case_id: int, **fields) -> None:
    fields = {k: v for k, v in fields.items() if k in CASE_COLUMNS}
    if not fields:
        return
    sets = ", ".join(f"{k} = ?" for k in fields)
    await _db.execute(f"UPDATE cases SET {sets} WHERE case_id = ?", (*fields.values(), case_id))
    await _db.commit()


# ---- forum threads ----
async def get_thread(user_id: int):
    cur = await _db.execute("SELECT thread_id FROM forum_threads WHERE user_id = ?", (user_id,))
    row = await cur.fetchone()
    return row["thread_id"] if row else None


async def set_thread(user_id: int, thread_id: int) -> None:
    await _db.execute(
        "INSERT INTO forum_threads (user_id, thread_id) VALUES (?, ?)"
        " ON CONFLICT(user_id) DO UPDATE SET thread_id = excluded.thread_id",
        (user_id, thread_id),
    )
    await _db.commit()


# ---- temp bans ----
async def add_temp_ban(user_id: int, unban_at: int, case_id: int) -> None:
    await _db.execute(
        "INSERT INTO temp_bans (user_id, unban_at, case_id) VALUES (?,?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET unban_at = excluded.unban_at, case_id = excluded.case_id",
        (user_id, unban_at, case_id),
    )
    await _db.commit()


async def due_temp_bans(now: int):
    cur = await _db.execute("SELECT * FROM temp_bans WHERE unban_at <= ?", (now,))
    return [dict(r) for r in await cur.fetchall()]


async def remove_temp_ban(user_id: int) -> None:
    await _db.execute("DELETE FROM temp_bans WHERE user_id = ?", (user_id,))
    await _db.commit()


# ---- message cache (for edit/delete logs) ----
async def cache_message(message_id, channel_id, author_id, author_name, content, attachments) -> None:
    await _db.execute(
        "INSERT OR REPLACE INTO messages VALUES (?,?,?,?,?,?,?)",
        (message_id, channel_id, author_id, author_name, content, attachments, int(time.time())),
    )
    await _db.commit()


async def get_message(message_id: int):
    cur = await _db.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,))
    return _d(await cur.fetchone())


async def update_message_content(message_id: int, content: str) -> None:
    await _db.execute("UPDATE messages SET content = ? WHERE message_id = ?", (content, message_id))
    await _db.commit()


async def delete_message(message_id: int) -> None:
    await _db.execute("DELETE FROM messages WHERE message_id = ?", (message_id,))
    await _db.commit()


async def prune_messages(older_than: int) -> None:
    await _db.execute("DELETE FROM messages WHERE created_at < ?", (older_than,))
    await _db.commit()


async def close() -> None:
    if _db is not None:
        await _db.close()


async def count_cases(user_id: int, action: str, since: int) -> int:
    cur = await _db.execute(
        "SELECT COUNT(*) AS n FROM cases WHERE user_id = ? AND action = ? AND created_at >= ?",
        (user_id, action, since),
    )
    return (await cur.fetchone())["n"]
