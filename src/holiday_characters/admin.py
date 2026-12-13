"""Local administrative commands for the private SQLite database."""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

from holiday_characters.storage import SCHEMA_VERSION, ConversationStore, _mkdir_private


def _database_path() -> Path:
    return Path(
        os.getenv(
            "DATABASE_PATH",
            str(Path.home() / ".holiday-characters" / "characters.db"),
        )
    ).expanduser()


def _existing_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"Database does not exist: {path}")
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _writable_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(f"Database does not exist: {path}")
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=rw", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _integrity(connection: sqlite3.Connection) -> tuple[str, list[tuple]]:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    foreign_keys = [
        tuple(row) for row in connection.execute("PRAGMA foreign_key_check")
    ]
    return integrity, foreign_keys


def status(path: Path) -> int:
    with _existing_connection(path) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        integrity, foreign_keys = _integrity(db)
        print(f"Database: {path}")
        print(f"Schema version: {version} (application supports {SCHEMA_VERSION})")
        print(f"Integrity check: {integrity}")
        print(f"Foreign key violations: {len(foreign_keys)}")
        for table in (
            "users",
            "conversations",
            "messages",
            "memories",
            "pending_operations",
            "conversation_episodes",
            "sms_consent",
            "sms_consent_events",
            "sms_identities",
            "sms_jobs",
        ):
            try:
                count = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.OperationalError:
                count = 0
            print(f"{table}: {count}")
        try:
            for state, count in db.execute(
                "SELECT state,COUNT(*) FROM sms_consent GROUP BY state ORDER BY state"
            ):
                print(f"sms consent {state}: {count}")
        except sqlite3.OperationalError:
            pass
        try:
            for state, count in db.execute(
                "SELECT state,COUNT(*) FROM sms_jobs GROUP BY state ORDER BY state"
            ):
                print(f"sms jobs {state}: {count}")
        except sqlite3.OperationalError:
            pass
        if foreign_keys:
            print("Foreign key check details:")
            for violation in foreign_keys:
                print(f"  {violation}")
        return 0 if integrity == "ok" and not foreign_keys else 1


def initialize(path: Path) -> int:
    store = ConversationStore(path)
    store.initialize()
    print(f"Database initialized or migrated: {store.path}")
    return 0


def revoke_sms(path: Path, phone: str, confirmed: bool) -> int:
    from holiday_characters.sms import is_canonical_e164

    if not is_canonical_e164(phone):
        raise ValueError("SMS revocation requires a canonical E.164 number")
    if not confirmed:
        raise ValueError("SMS revocation requires exact phone confirmation")
    from holiday_characters.storage import ConversationStore

    store = ConversationStore(path)
    store.revoke_sms_consent(phone)
    print("SMS consent revoked.")
    return 0


def _validate_database(path: Path) -> None:
    with _existing_connection(path) as db:
        integrity, foreign_keys = _integrity(db)
    if integrity != "ok" or foreign_keys:
        raise sqlite3.DatabaseError(
            f"database validation failed (integrity={integrity}, foreign_key_violations={len(foreign_keys)})"
        )


def backup(source: Path, destination: Path) -> int:
    source = source.expanduser()
    destination = destination.expanduser()
    if destination.exists():
        raise FileExistsError(f"Backup destination already exists: {destination}")
    _mkdir_private(destination.parent)
    temporary = destination.parent / f".{destination.name}.{os.urandom(12).hex()}.tmp"
    try:
        descriptor = os.open(
            temporary,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
        )
        os.fchmod(descriptor, 0o600)
        os.close(descriptor)
        with _existing_connection(source) as source_db:
            target_db = sqlite3.connect(temporary)
            try:
                source_db.backup(target_db)
            finally:
                target_db.close()
        _validate_database(temporary)
        # Hard-link publication is atomic and fails if destination appeared meanwhile.
        os.link(temporary, destination)
        temporary.unlink()
        print(f"Backup created and validated: {destination}")
        return 0
    finally:
        for path in (
            temporary,
            *(Path(f"{temporary}{suffix}") for suffix in ("-wal", "-shm", "-journal")),
        ):
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def users(path: Path) -> int:
    with _existing_connection(path) as db:
        for row in db.execute("SELECT id FROM users ORDER BY id"):
            print(row[0])
    return 0


def delete_user(path: Path, user_id: str, confirmed: bool) -> int:
    if not user_id:
        raise ValueError("A non-empty exact user identifier is required")
    if not confirmed:
        raise ValueError(
            "Deletion requires --confirm-user to exactly match the user identifier"
        )
    with _writable_connection(path) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
            if row is None:
                db.rollback()
                print("No matching user found; nothing deleted.")
                return 1
            phones = [
                row[0]
                for row in db.execute(
                    "SELECT phone FROM sms_identities WHERE user_id=?", (user_id,)
                )
            ]
            for phone in phones:
                db.execute(
                    "DELETE FROM sms_consent WHERE phone=? AND state!='blocked'",
                    (phone,),
                )
                db.execute(
                    "UPDATE sms_consent_events SET phone='' WHERE phone=?", (phone,)
                )
            conversation_ids = [
                row[0]
                for row in db.execute(
                    "SELECT id FROM conversations WHERE user_id=?", (user_id,)
                )
            ]
            for conversation_id in conversation_ids:
                db.execute(
                    "DELETE FROM conversation_episodes WHERE conversation_id=?",
                    (conversation_id,),
                )
                db.execute(
                    "DELETE FROM pending_operations WHERE conversation_id=?",
                    (conversation_id,),
                )
                db.execute(
                    "DELETE FROM memories WHERE conversation_id=?", (conversation_id,)
                )
                db.execute(
                    "DELETE FROM messages WHERE conversation_id=?", (conversation_id,)
                )
                db.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
            db.execute("DELETE FROM users WHERE id=?", (user_id,))
            db.execute("DELETE FROM sms_identities WHERE user_id=?", (user_id,))
            db.execute(
                "UPDATE sms_jobs SET state='cancelled',body='',reply=NULL,user_id=NULL,updated_at=datetime('now') WHERE user_id=?",
                (user_id,),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
    print(f"Deleted all application data for user {user_id!r}.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=_database_path(),
        help="SQLite database path (defaults to DATABASE_PATH)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Create or migrate the database schema")
    commands.add_parser(
        "status", help="Inspect schema, integrity and aggregate record counts"
    )
    backup_parser = commands.add_parser(
        "backup", help="Create a validated SQLite online backup"
    )
    backup_parser.add_argument("destination", type=Path)
    commands.add_parser("users", help="List persistent user identifiers only")
    delete_parser = commands.add_parser(
        "delete-user", help="Delete all application data for one user"
    )
    delete_parser.add_argument("user_id", help="Exact persistent user identifier")
    delete_parser.add_argument(
        "--confirm-user", required=True, help="Must exactly match user_id"
    )
    revoke_parser = commands.add_parser(
        "revoke-sms", help="Locally revoke a participant's SMS consent"
    )
    revoke_parser.add_argument("phone", help="Canonical E.164 participant number")
    revoke_parser.add_argument(
        "--confirm-phone", required=True, help="Must exactly match phone"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            return status(args.database)
        if args.command == "init":
            return initialize(args.database)
        if args.command == "backup":
            return backup(args.database, args.destination)
        if args.command == "users":
            return users(args.database)
        if args.command == "revoke-sms":
            return revoke_sms(
                args.database, args.phone, args.confirm_phone == args.phone
            )
        return delete_user(
            args.database, args.user_id, args.confirm_user == args.user_id
        )
    except (OSError, sqlite3.Error, ValueError) as error:
        print(
            f"Administrative command failed: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
