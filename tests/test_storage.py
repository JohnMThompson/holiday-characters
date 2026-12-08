import sqlite3
from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character
from holiday_characters.storage import ConversationStore, StorageError


class FakeInference:
    def __init__(self, response="Hello!"):
        self.response = response
        self.calls = []

    def chat(self, messages, options):
        self.calls.append(messages)
        return self.response


@pytest.fixture
def store(tmp_path):
    value = ConversationStore(tmp_path / "memory.db")
    value.initialize()
    return value


def conversation(store, user="alice", character="test"):
    return Conversation(
        load_character(Path(f"characters/{character}")), FakeInference(), store, user
    )


def test_fresh_database_and_idempotent_initialization(tmp_path):
    store = ConversationStore(tmp_path / "new.db")
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        } >= {"users", "conversations", "messages"}


def test_persistence_across_instances_identity_and_order(store):
    first = conversation(store)
    assert first.character.character_id == "pip"
    first.reply("first")
    first.reply("second")
    resumed = conversation(store)
    assert resumed.history == [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "Hello!"},
        {"role": "user", "content": "second"},
        {"role": "assistant", "content": "Hello!"},
    ]


def test_user_and_character_isolation(store):
    conversation(store, "alice", "test").reply("private")
    assert conversation(store, "bob", "test").history == []
    assert conversation(store, "alice", "santa").history == []


def test_complete_storage_bounded_inference_history(store):
    session = conversation(store)
    for i in range(8):
        session.reply(f"turn {i}")
    assert len(session.history) == 12
    assert (
        len(session.inference.calls[-2]) == 14
    )  # conversation system + 12 recent + current user
    assert len(conversation(store).history) == 12


def test_inference_failure_does_not_persist_partial_turn(store):
    class Broken:
        def chat(self, messages, options):
            raise RuntimeError("inference failed")

    session = Conversation(
        load_character(Path("characters/test")), Broken(), store, "alice"
    )
    with pytest.raises(RuntimeError, match="inference failed"):
        session.reply("not stored")
    assert session.history == []
    assert conversation(store).history == []


def test_storage_failure_does_not_claim_success_or_mutate_history(store, monkeypatch):
    session = conversation(store)

    def fail(*args):
        raise StorageError("write failed")

    monkeypatch.setattr(store, "append_turn", fail)
    with pytest.raises(StorageError, match="write failed"):
        session.reply("not committed")
    assert session.history == []


def test_atomic_turn_and_foreign_keys(store):
    session = conversation(store)
    session.reply("one")
    with store.connect() as db:
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        rows = db.execute("SELECT role FROM messages ORDER BY sequence").fetchall()
        assert [r[0] for r in rows] == ["user", "assistant"]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO conversations(user_id, character_id, created_at) VALUES(?, ?, ?)",
                ("missing", "x", "now"),
            )


def test_parameterized_user_text_and_concurrent_sessions(store):
    first = conversation(store, "user '); DROP TABLE users; --")
    first.reply("hello'); DROP TABLE messages; --")
    stale = conversation(store, "user '); DROP TABLE users; --")
    first.reply("next")
    with pytest.raises(StorageError, match="changed in another session"):
        stale.reply("stale turn")
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 4


def test_ephemeral_mode_remains_session_local():
    character = load_character(Path("characters/test"))
    ephemeral = Conversation(character, FakeInference())
    ephemeral.reply("hello")
    assert len(ephemeral.history) == 2
    assert Conversation(character, FakeInference()).history == []
