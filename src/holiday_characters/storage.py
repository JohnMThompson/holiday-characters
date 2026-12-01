"""SQLite persistence for complete, isolated user-character conversations."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1


class StorageError(RuntimeError):
    """A persistence operation failed or encountered stale concurrent state."""


class ConversationStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self):
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema version {version} is newer than supported version {SCHEMA_VERSION}"
                )
            if version < 1:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    connection.executescript(
                        """
                        CREATE TABLE users (
                            id TEXT PRIMARY KEY,
                            created_at TEXT NOT NULL
                        );
                        CREATE TABLE conversations (
                            id INTEGER PRIMARY KEY,
                            user_id TEXT NOT NULL REFERENCES users(id),
                            character_id TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            next_sequence INTEGER NOT NULL DEFAULT 0,
                            UNIQUE(user_id, character_id)
                        );
                        CREATE TABLE messages (
                            id INTEGER PRIMARY KEY,
                            conversation_id INTEGER NOT NULL REFERENCES conversations(id),
                            sequence INTEGER NOT NULL,
                            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                            content TEXT NOT NULL,
                            created_at TEXT NOT NULL,
                            UNIQUE(conversation_id, sequence)
                        );
                        PRAGMA user_version = 1;
                        """
                    )
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    def open_conversation(
        self, user_id: str, character_id: str
    ) -> tuple[int, list[dict[str, str]]]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO users(id, created_at) VALUES(?, ?) ON CONFLICT(id) DO NOTHING",
                    (user_id, self._now()),
                )
                connection.execute(
                    "INSERT INTO conversations(user_id, character_id, created_at) VALUES(?, ?, ?) ON CONFLICT(user_id, character_id) DO NOTHING",
                    (user_id, character_id, self._now()),
                )
                row = connection.execute(
                    "SELECT id, next_sequence FROM conversations WHERE user_id = ? AND character_id = ?",
                    (user_id, character_id),
                ).fetchone()
                messages = connection.execute(
                    "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY sequence",
                    (row["id"],),
                ).fetchall()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return row["id"], [
            {"role": r["role"], "content": r["content"]} for r in messages
        ]

    def append_turn(
        self, conversation_id: int, expected_count: int, user_text: str, answer: str
    ):
        now = self._now()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    "UPDATE conversations SET next_sequence = next_sequence + 2 WHERE id = ? AND next_sequence = ?",
                    (conversation_id, expected_count),
                )
                if cursor.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                connection.executemany(
                    "INSERT INTO messages(conversation_id, sequence, role, content, created_at) VALUES(?, ?, ?, ?, ?)",
                    [
                        (conversation_id, expected_count, "user", user_text, now),
                        (conversation_id, expected_count + 1, "assistant", answer, now),
                    ],
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
