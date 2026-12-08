import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character
from holiday_characters.storage import ConversationStore, StorageError


class Clock:
    def __init__(self):
        self.value = datetime(2026, 12, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


class NoInference:
    def __init__(self):
        self.calls = []

    def chat(self, messages, options):
        self.calls.append(messages)
        return "A cheerful ordinary reply."


def new_session(store, user="alice", character="santa", inference=None, day=None):
    from datetime import date

    return Conversation(
        load_character(Path(f"characters/{character}")),
        inference or NoInference(),
        store,
        user,
        lambda: day or date(2026, 12, 1),
    )


@pytest.mark.parametrize("version", [1, 2, 3])
def test_migrate_v1_and_v2_idempotently(tmp_path, version):
    store = ConversationStore(tmp_path / f"v{version}.db")
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store._schema_v1(db)
        if version >= 2:
            store._schema_v2(db)
        if version >= 3:
            store._schema_v3(db)
        db.commit()
    store.initialize()
    store.initialize()
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v3_migration_preserves_history_without_fabricating_authorization(tmp_path):
    store = ConversationStore(tmp_path / "v3-data.db")
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        store._schema_v1(db)
        store._schema_v2(db)
        store._schema_v3(db)
        db.execute("INSERT INTO users VALUES('alice','now')")
        db.execute(
            "INSERT INTO conversations(id,user_id,character_id,created_at,next_sequence) VALUES(1,'alice','santa','now',2)"
        )
        db.execute("UPDATE conversations SET next_sequence=4 WHERE id=1")
        db.execute(
            "INSERT INTO messages(id,conversation_id,sequence,role,content,created_at) VALUES(1,1,0,'user','I want a telescope','now'),(2,1,1,'assistant','Telescope?','now'),(3,1,2,'user','Yes','now'),(4,1,3,'assistant','Removed','now')"
        )
        db.execute(
            "INSERT INTO memories(id,conversation_id,category,key,value,source_message_id,holiday,season_year,status,created_at,updated_at) VALUES(1,1,'holiday_wish','telescope','telescope',3,'christmas',2026,'inactive','now','now')"
        )
        db.execute(
            "INSERT INTO pending_operations(id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,created_at,expires_at,status) VALUES('old-op',1,'remove','telescope',1,'christmas',2026,1,2,'now','later','completed')"
        )
        db.commit()
    store.initialize()
    with store.connect() as db:
        operation = db.execute(
            "SELECT authorization_message_id,status FROM pending_operations WHERE id='old-op'"
        ).fetchone()
        memory = db.execute(
            "SELECT source_message_id,deactivated_by_message_id,status FROM memories WHERE id=1"
        ).fetchone()
        assert operation[0] is None
        assert operation[1] == "completed"
        assert memory[0] == 3
        assert memory[1] is None
        assert memory[2] == "inactive"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_restart_provenance_and_fixed_expiration(tmp_path):
    clock = Clock()
    store = ConversationStore(tmp_path / "restart.db", clock)
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    resumed = new_session(store)
    pending = store.active_pending(resumed.conversation_id)
    assert (
        pending
        and pending["expires_at"] == (clock.value + timedelta(hours=24)).isoformat()
    )
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
        assert (
            db.execute(
                "SELECT count(*) FROM messages WHERE id IN (?,?)",
                (pending["source_message_id"], pending["confirmation_message_id"]),
            ).fetchone()[0]
            == 2
        )
    clock.value += timedelta(hours=24, seconds=1)
    assert store.active_pending(resumed.conversation_id) is None


def test_correction_resets_expiration_and_uncertainty_does_not(tmp_path):
    clock = Clock()
    store = ConversationStore(tmp_path / "expiry-reset.db", clock)
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    original = store.active_pending(session.conversation_id)
    clock.value += timedelta(hours=3)
    session.reply("Maybe")
    clarified = store.active_pending(session.conversation_id)
    assert clarified["expires_at"] == original["expires_at"]
    clock.value += timedelta(hours=1)
    session.reply("Actually, a microscope instead")
    corrected = store.active_pending(session.conversation_id)
    assert corrected["expires_at"] == (clock.value + timedelta(hours=24)).isoformat()
    assert corrected["expires_at"] > original["expires_at"]


def test_proposal_and_resolution_rollback_on_injected_storage_failure(
    tmp_path, monkeypatch
):
    store = ConversationStore(tmp_path / "atomic.db")
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    pending = store.active_pending(session.conversation_id)
    before = store.next_sequence(session.conversation_id)
    original = store._insert_message

    def fail_second(connection, conversation_id, sequence, role, content):
        if role == "assistant" and sequence == before + 1:
            raise RuntimeError("injected failure")
        return original(connection, conversation_id, sequence, role, content)

    monkeypatch.setattr(store, "_insert_message", fail_second)
    with pytest.raises(RuntimeError, match="injected"):
        store.resolve_pending(
            session.conversation_id,
            before,
            pending["id"],
            "Yes",
            "Done",
            "completed",
            current_season=2026,
        )
    assert store.next_sequence(session.conversation_id) == before
    assert store.active_pending(session.conversation_id)["status"] == "active"
    assert store.christmas_wishes(session.conversation_id, 2026) == []


def test_concurrent_confirmations_apply_once(tmp_path):
    store = ConversationStore(tmp_path / "concurrent-confirm.db")
    first = new_session(store)
    first.reply("I want a telescope for Christmas")
    second = new_session(store)

    def confirm(session):
        try:
            return session.reply("Yes")
        except StorageError:
            return "stale"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, (first, second)))
    assert sum("added" in result for result in results) == 1
    assert len(store.christmas_wishes(first.conversation_id, 2026)) == 1


def test_concurrent_proposals_enforce_single_active_operation(tmp_path):
    store = ConversationStore(tmp_path / "concurrent-propose.db")
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    store.cancel_pending(
        store.active_pending(session.conversation_id)["id"], session.conversation_id
    )
    expected = store.next_sequence(session.conversation_id)
    barrier = Barrier(2)

    def propose(item):
        barrier.wait()
        try:
            return store.propose(
                session.conversation_id,
                expected,
                f"I want a {item}",
                f"{item}?",
                "add",
                item,
                2026,
            )
        except StorageError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(propose, ("sled", "microscope")))
    assert sum(outcome is not None for outcome in outcomes) == 1
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM pending_operations WHERE status='active'"
            ).fetchone()[0]
            == 1
        )


def test_old_season_confirmation_cannot_mutate_new_season(tmp_path):
    store = ConversationStore(tmp_path / "season.db")
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    from datetime import date

    next_year = new_session(store, day=date(2027, 1, 2))
    next_year.reply("Yes")
    assert store.christmas_wishes(session.conversation_id, 2026) == []
    assert store.christmas_wishes(session.conversation_id, 2027) == []
    assert store.active_pending(session.conversation_id) is None


def test_stale_removal_target_rolls_back_confirmation(tmp_path):
    store = ConversationStore(tmp_path / "stale-remove.db")
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    session.reply("Yes")
    session.reply("Remove the telescope from my Christmas list")
    pending = store.active_pending(session.conversation_id)
    with store.connect() as db:
        db.execute(
            "UPDATE memories SET status='inactive' WHERE id=?", (pending["memory_id"],)
        )
    with pytest.raises(StorageError, match="no longer active"):
        store.resolve_pending(
            session.conversation_id,
            session._expected_sequence,
            pending["id"],
            "Yes",
            "Done",
            "completed",
            current_season=2026,
        )
    assert store.active_pending(session.conversation_id)["status"] == "active"


def test_database_rejects_cross_conversation_removal_target(tmp_path):
    store = ConversationStore(tmp_path / "target-owner.db")
    store.initialize()
    first, _ = store.open_conversation("alice", "santa")
    second, _ = store.open_conversation("bob", "santa")
    store.append_turn(
        first,
        0,
        "I want a telescope",
        "Saved",
        [
            {
                "action": "upsert",
                "category": "holiday_wish",
                "key": "telescope",
                "value": "telescope",
                "holiday": "christmas",
                "season_year": 2026,
            }
        ],
    )
    with store.connect() as db:
        memory_id = db.execute(
            "SELECT id FROM memories WHERE conversation_id=?", (first,)
        ).fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        store.propose(
            second,
            0,
            "remove telescope",
            "Remove?",
            "remove",
            "telescope",
            2026,
            memory_id,
        )
    assert store.active_pending(second) is None
    assert store.christmas_wishes(first, 2026)


def test_user_character_isolation_and_ordinary_context(tmp_path):
    store = ConversationStore(tmp_path / "isolation.db")
    session = new_session(store)
    session.reply("I want a telescope for Christmas")
    assert store.active_pending(new_session(store, user="bob").conversation_id) is None
    assert (
        store.active_pending(new_session(store, character="test").conversation_id)
        is None
    )
    ordinary = new_session(store, inference=NoInference())
    ordinary.reply("My favorite color is green")
    assert ordinary.inference.calls
    assert "latest" not in str(ordinary.inference.calls[-1])


def test_ordinary_inference_gets_bounded_history_and_confirmed_memories(tmp_path):
    store = ConversationStore(tmp_path / "context.db")
    store.initialize()
    conversation_id, _ = store.open_conversation("alice", "santa")
    store.append_turn(
        conversation_id,
        0,
        "My favorite color is green",
        "I'll keep that in mind.",
        [
            {
                "action": "upsert",
                "category": "favorite",
                "key": "color",
                "value": "green",
            }
        ],
    )
    inference = NoInference()
    session = new_session(store, inference=inference)
    session.reply("Tell me a story")
    system = inference.calls[0][0]["content"]
    assert "favorite color: green" in system
    assert len(inference.calls[0]) <= 14
