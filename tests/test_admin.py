import os
import shutil
import sqlite3

import pytest

from holiday_characters import admin
from holiday_characters.storage import ConversationStore


def make_store(path):
    store = ConversationStore(path)
    store.initialize()
    return store


def add_conversation_data(store, user_id, character_id, *, with_pending=False):
    conversation_id, _, _ = store.open_conversation_snapshot(user_id, character_id)
    with store.connect() as db:
        db.execute(
            "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,0,'user','private text','now')",
            (conversation_id,),
        )
        db.execute(
            "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,1,'assistant','private response','now')",
            (conversation_id,),
        )
        db.execute(
            "UPDATE conversations SET next_sequence=2 WHERE id=?", (conversation_id,)
        )
        if with_pending:
            user_message, assistant_message = db.execute(
                "SELECT id, role FROM messages WHERE conversation_id=? ORDER BY sequence",
                (conversation_id,),
            ).fetchall()
            db.execute(
                "INSERT INTO pending_operations(id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,current_prompt_message_id,created_at,expires_at,status) VALUES('pending',?,'add','sled',NULL,'Christmas',2026,?,?,?,'now','later','active')",
                (
                    conversation_id,
                    user_message[0],
                    assistant_message[0],
                    assistant_message[0],
                ),
            )
        else:
            user_message = db.execute(
                "SELECT id FROM messages WHERE conversation_id=? AND role='user'",
                (conversation_id,),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO memories(conversation_id,category,key,value,source_message_id,status,created_at,updated_at) VALUES(?,'preference','color','blue',?,'active','now','now')",
                (conversation_id, user_message),
            )
        db.execute(
            "INSERT INTO conversation_episodes(conversation_id,start_sequence,end_sequence,summary,created_at,model_name,prompt_version) VALUES(?,0,1,'- private summary','now','test','v1')",
            (conversation_id,),
        )
    return conversation_id


def counts(path):
    with sqlite3.connect(path) as db:
        return {
            table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in (
                "users",
                "conversations",
                "messages",
                "memories",
                "pending_operations",
                "conversation_episodes",
            )
        }


def test_backup_restore_and_open_source_consistency(tmp_path):
    database = tmp_path / "source.db"
    store = make_store(database)
    add_conversation_data(store, "alice", "santa")
    source = store.connect()
    destination = tmp_path / "backup.db"
    try:
        assert admin.backup(database, destination) == 0
    finally:
        source.close()
    assert counts(destination) == counts(database)
    restored = tmp_path / "restored.db"
    shutil.copyfile(destination, restored)
    with sqlite3.connect(restored) as db:
        assert (
            db.execute("SELECT content FROM messages WHERE sequence=0").fetchone()[0]
            == "private text"
        )
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_backup_missing_source_and_existing_destination_are_safe(tmp_path):
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        admin.backup(missing, tmp_path / "backup.db")
    assert not missing.exists()
    missing_inspection = tmp_path / "missing-inspection.db"
    with pytest.raises(FileNotFoundError):
        admin.status(missing_inspection)
    assert not missing_inspection.exists()
    database = tmp_path / "source.db"
    make_store(database)
    destination = tmp_path / "existing.db"
    destination.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        admin.backup(database, destination)
    assert destination.read_bytes() == b"keep"


def test_failed_backup_cleans_temporary_file(tmp_path, monkeypatch):
    database = tmp_path / "source.db"
    make_store(database)

    real_connect = sqlite3.connect

    class FailedBackupConnection(sqlite3.Connection):
        def backup(self, target, *args, **kwargs):
            raise sqlite3.OperationalError("injected backup failure")

    def connect_with_failing_backup(*args, **kwargs):
        kwargs["factory"] = FailedBackupConnection
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(admin.sqlite3, "connect", connect_with_failing_backup)
    with pytest.raises(sqlite3.OperationalError):
        admin.backup(database, tmp_path / "backup.db")
    assert list(tmp_path.glob(".*.tmp")) == []
    assert not (tmp_path / "backup.db").exists()


def test_delete_user_across_characters_preserves_other_users(tmp_path):
    database = tmp_path / "source.db"
    store = make_store(database)
    add_conversation_data(store, "alice", "santa")
    add_conversation_data(store, "alice", "pip", with_pending=True)
    add_conversation_data(store, "bob", "santa")
    assert admin.delete_user(database, "alice", True) == 0
    assert counts(database) == {
        "users": 1,
        "conversations": 1,
        "messages": 2,
        "memories": 1,
        "pending_operations": 0,
        "conversation_episodes": 1,
    }
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT id FROM users").fetchall() == [("bob",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_delete_user_rolls_back_fully_on_failure(tmp_path):
    database = tmp_path / "source.db"
    store = make_store(database)
    add_conversation_data(store, "alice", "santa")
    before = counts(database)
    with sqlite3.connect(database) as db:
        db.execute(
            "CREATE TRIGGER fail_message_delete BEFORE DELETE ON messages "
            "BEGIN SELECT RAISE(ABORT, 'injected deletion failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        admin.delete_user(database, "alice", True)
    assert counts(database) == before
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_integrity_validation_reports_corrupt_database(tmp_path):
    database = tmp_path / "broken.db"
    database.write_bytes(b"not sqlite")
    with pytest.raises(sqlite3.DatabaseError):
        admin._validate_database(database)


def test_explicit_init_creates_schema_and_concurrent_initialization_is_safe(
    tmp_path,
):
    from concurrent.futures import ThreadPoolExecutor

    database = tmp_path / "nested" / "characters.db"
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: admin.initialize(database), range(2)))
    assert results == [0, 0]
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_private_database_and_backup_files_without_global_permission_side_effects(
    tmp_path,
):
    parent = tmp_path / "preexisting"
    parent.mkdir(mode=0o751)
    parent.chmod(0o751)
    old_umask = os.umask(0o002)
    try:
        database = parent / "characters.db"
        make_store(database)
        assert database.stat().st_mode & 0o777 == 0o600
        assert parent.stat().st_mode & 0o777 == 0o751
        assert os.umask(0o002) == 0o002
        os.umask(0o002)
        ordinary_directory = tmp_path / "ordinary"
        ordinary_directory.mkdir()
        (ordinary_directory / "file.txt").write_text("ok")
        assert (ordinary_directory / "file.txt").read_text() == "ok"
        backup = tmp_path / "backup.db"
        admin.backup(database, backup)
        assert backup.stat().st_mode & 0o777 == 0o600
        app_directory = tmp_path / "new" / "private"
        make_store(app_directory / "database.db")
        assert app_directory.stat().st_mode & 0o777 == 0o700
    finally:
        os.umask(old_umask)


def test_sms_admin_status_and_confirmed_local_revocation(tmp_path, capsys):
    database = tmp_path / "sms-admin.db"
    store = make_store(database)
    store.sms_transition("+15551234567", "SM" + "1" * 32, "join", confirmation="later")
    assert admin.status(database) == 0
    status_output = capsys.readouterr().out
    assert "sms_consent: 1" in status_output
    assert "sms consent pending: 1" in status_output
    with pytest.raises(ValueError, match="confirmation"):
        admin.revoke_sms(database, "+15551234567", False)
    assert admin.revoke_sms(database, "+15551234567", True) == 0
    assert "15551234567" not in capsys.readouterr().out
    assert not store.sms_is_eligible("+15551234567", ("+15551234567",))
