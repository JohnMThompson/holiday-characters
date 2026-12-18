"""SQLite persistence for conversations and grounded long-term memories."""

import os
import sqlite3
import stat
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from holiday_characters.sms import is_canonical_e164

SCHEMA_VERSION = 8
MEMORY_KEY_MAX_LENGTH = 80
MEMORY_CATEGORIES = {
    "preference",
    "favorite",
    "personal_detail",
    "tradition",
    "important_event",
    "holiday_wish",
}


class StorageError(RuntimeError):
    """A persistence operation failed or encountered stale concurrent state."""


def _mkdir_private(directory: Path) -> None:
    """Create missing application directories privately without chmodding existing ones."""
    missing = []
    current = directory
    while not current.exists():
        missing.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent
    for path in reversed(missing):
        try:
            path.mkdir(mode=0o700)
            os.chmod(path, 0o700)
        except FileExistsError:
            # Another initializer won the race; retain its directory and mode.
            if not path.is_dir():
                raise


def _create_private_database(path: str) -> None:
    """Atomically create an absent SQLite file at 0600; never truncate an existing file."""
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise OSError(f"Database path is not a regular file: {path}")
    else:
        os.fchmod(descriptor, 0o600)
        os.close(descriptor)


class ConversationStore:
    def __init__(self, path: str | Path, clock=None):
        self.path = str(path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if self.path != ":memory:":
            expanded = Path(self.path).expanduser()
            _mkdir_private(expanded.parent)
            self.path = str(expanded)

    def connect(self):
        if self.path != ":memory:":
            _create_private_database(self.path)
            connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        else:
            connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @staticmethod
    def _schema_v1(connection):
        connection.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, created_at TEXT NOT NULL)"
        )
        connection.execute("""CREATE TABLE conversations (
            id INTEGER PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            character_id TEXT NOT NULL CHECK(length(trim(character_id)) > 0),
            created_at TEXT NOT NULL, next_sequence INTEGER NOT NULL DEFAULT 0,
            UNIQUE(user_id, character_id))""")
        connection.execute("""CREATE TABLE messages (
            id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id),
            sequence INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            content TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE(conversation_id, sequence), UNIQUE(id, conversation_id))""")
        connection.execute("PRAGMA user_version = 1")

    @staticmethod
    def _schema_v2(connection):
        connection.execute("""CREATE TABLE memories (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            category TEXT NOT NULL CHECK(category IN ('preference','favorite','personal_detail','tradition','important_event','holiday_wish')),
            key TEXT NOT NULL CHECK(length(key) BETWEEN 1 AND 80),
            value TEXT NOT NULL CHECK(length(value) BETWEEN 1 AND 500),
            source_message_id INTEGER NOT NULL,
            holiday TEXT,
            season_year INTEGER CHECK(season_year IS NULL OR season_year BETWEEN 1900 AND 2200),
            event_date TEXT,
            status TEXT NOT NULL CHECK(status IN ('active','inactive')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(source_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            CHECK(event_date IS NULL OR (length(event_date)=10 AND date(event_date) IS NOT NULL)),
            CHECK(category = 'holiday_wish' OR (holiday IS NULL AND season_year IS NULL)))""")
        connection.execute("""CREATE UNIQUE INDEX memories_logical_unique ON memories
            (conversation_id, category, key, COALESCE(holiday,''), COALESCE(season_year,-1))""")
        connection.execute(
            "CREATE INDEX memories_active_lookup ON memories(conversation_id, status, category, holiday, season_year)"
        )
        connection.execute("PRAGMA user_version = 2")

    @staticmethod
    def _schema_v3(connection):
        connection.execute("""CREATE TABLE pending_operations (
            id TEXT PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            operation_type TEXT NOT NULL CHECK(operation_type IN ('add','remove')),
            proposed_item TEXT NOT NULL CHECK(length(trim(proposed_item)) BETWEEN 1 AND 100),
            memory_id INTEGER REFERENCES memories(id),
            holiday TEXT NOT NULL CHECK(lower(holiday)='christmas'),
            season_year INTEGER NOT NULL CHECK(season_year BETWEEN 1900 AND 2200),
            source_message_id INTEGER NOT NULL,
            confirmation_message_id INTEGER,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('active','completed','declined','cancelled','expired','superseded')),
            FOREIGN KEY(source_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            FOREIGN KEY(confirmation_message_id, conversation_id) REFERENCES messages(id, conversation_id))""")
        connection.execute(
            "CREATE UNIQUE INDEX one_active_pending_per_conversation ON pending_operations(conversation_id) WHERE status='active'"
        )
        connection.execute(
            "CREATE INDEX pending_expiration ON pending_operations(status, expires_at)"
        )
        connection.execute("PRAGMA user_version = 3")

    @staticmethod
    def _schema_v4(connection):
        """Rebuild memory tables to add authorization and same-conversation target FKs."""
        connection.execute("DROP INDEX IF EXISTS memories_logical_unique")
        connection.execute("DROP INDEX IF EXISTS memories_active_lookup")
        connection.execute("DROP INDEX IF EXISTS one_active_pending_per_conversation")
        connection.execute("DROP INDEX IF EXISTS pending_expiration")
        connection.execute("""CREATE TABLE memories_v4 (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            category TEXT NOT NULL CHECK(category IN ('preference','favorite','personal_detail','tradition','important_event','holiday_wish')),
            key TEXT NOT NULL CHECK(length(key) BETWEEN 1 AND 80),
            value TEXT NOT NULL CHECK(length(value) BETWEEN 1 AND 500),
            source_message_id INTEGER NOT NULL,
            deactivated_by_message_id INTEGER,
            holiday TEXT,
            season_year INTEGER CHECK(season_year IS NULL OR season_year BETWEEN 1900 AND 2200),
            event_date TEXT,
            status TEXT NOT NULL CHECK(status IN ('active','inactive')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(source_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            FOREIGN KEY(deactivated_by_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            UNIQUE(id, conversation_id),
            CHECK(deactivated_by_message_id IS NULL OR status='inactive'),
            CHECK(event_date IS NULL OR (length(event_date)=10 AND date(event_date) IS NOT NULL)),
            CHECK(category='holiday_wish' OR (holiday IS NULL AND season_year IS NULL)))""")
        connection.execute("""INSERT INTO memories_v4
            (id,conversation_id,category,key,value,source_message_id,deactivated_by_message_id,holiday,season_year,event_date,status,created_at,updated_at)
            SELECT id,conversation_id,category,key,value,source_message_id,NULL,holiday,season_year,event_date,status,created_at,updated_at FROM memories""")
        connection.execute("""CREATE TABLE pending_operations_v4 (
            id TEXT PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            operation_type TEXT NOT NULL CHECK(operation_type IN ('add','remove')),
            proposed_item TEXT NOT NULL CHECK(length(trim(proposed_item)) BETWEEN 1 AND 100),
            memory_id INTEGER,
            holiday TEXT NOT NULL CHECK(lower(holiday)='christmas'),
            season_year INTEGER NOT NULL CHECK(season_year BETWEEN 1900 AND 2200),
            source_message_id INTEGER NOT NULL,
            confirmation_message_id INTEGER,
            current_prompt_message_id INTEGER NOT NULL,
            authorization_message_id INTEGER,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('active','completed','declined','cancelled','expired','superseded')),
            FOREIGN KEY(memory_id, conversation_id) REFERENCES memories_v4(id, conversation_id),
            FOREIGN KEY(source_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            FOREIGN KEY(confirmation_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            FOREIGN KEY(current_prompt_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            FOREIGN KEY(authorization_message_id, conversation_id) REFERENCES messages(id, conversation_id),
            CHECK((operation_type='remove' AND memory_id IS NOT NULL) OR (operation_type='add' AND memory_id IS NULL)),
            CHECK(authorization_message_id IS NULL OR status='completed'))""")
        connection.execute("""INSERT INTO pending_operations_v4
            (id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,current_prompt_message_id,authorization_message_id,created_at,expires_at,status)
            SELECT id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,confirmation_message_id,NULL,created_at,expires_at,status FROM pending_operations""")
        connection.execute("DROP TABLE pending_operations")
        connection.execute("DROP TABLE memories")
        connection.execute("ALTER TABLE memories_v4 RENAME TO memories")
        connection.execute(
            "ALTER TABLE pending_operations_v4 RENAME TO pending_operations"
        )
        connection.execute(
            "CREATE UNIQUE INDEX memories_logical_unique ON memories (conversation_id, category, key, COALESCE(holiday,''), COALESCE(season_year,-1))"
        )
        connection.execute(
            "CREATE INDEX memories_active_lookup ON memories(conversation_id,status,category,holiday,season_year)"
        )
        connection.execute(
            "CREATE UNIQUE INDEX one_active_pending_per_conversation ON pending_operations(conversation_id) WHERE status='active'"
        )
        connection.execute(
            "CREATE INDEX pending_expiration ON pending_operations(status,expires_at)"
        )
        connection.execute("""CREATE TRIGGER pending_authorization_role_insert BEFORE INSERT ON pending_operations
            WHEN NEW.authorization_message_id IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM messages WHERE id=NEW.authorization_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'authorization must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER pending_prompt_role_insert BEFORE INSERT ON pending_operations
            WHEN NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.confirmation_message_id AND conversation_id=NEW.conversation_id AND role='assistant')
              OR NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.current_prompt_message_id AND conversation_id=NEW.conversation_id AND role='assistant')
            BEGIN SELECT RAISE(ABORT,'confirmation prompts must reference assistant messages in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER pending_prompt_role_update BEFORE UPDATE OF confirmation_message_id,current_prompt_message_id ON pending_operations
            WHEN NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.confirmation_message_id AND conversation_id=NEW.conversation_id AND role='assistant')
              OR NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.current_prompt_message_id AND conversation_id=NEW.conversation_id AND role='assistant')
            BEGIN SELECT RAISE(ABORT,'confirmation prompts must reference assistant messages in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER pending_source_role_insert BEFORE INSERT ON pending_operations
            WHEN NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.source_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'operation source must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER pending_completed_insert_requires_authorization BEFORE INSERT ON pending_operations
            WHEN NEW.status='completed' AND NEW.authorization_message_id IS NULL
            BEGIN SELECT RAISE(ABORT,'completed operation requires authorization provenance'); END""")
        connection.execute("""CREATE TRIGGER memory_source_role_insert BEFORE INSERT ON memories
            WHEN NOT EXISTS (SELECT 1 FROM messages WHERE id=NEW.source_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'memory source must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER pending_authorization_role_update BEFORE UPDATE OF authorization_message_id,status ON pending_operations
            WHEN NEW.authorization_message_id IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM messages WHERE id=NEW.authorization_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'authorization must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER memory_deactivation_role_insert BEFORE INSERT ON memories
            WHEN NEW.deactivated_by_message_id IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM messages WHERE id=NEW.deactivated_by_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'deactivation must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER memory_deactivation_role_update BEFORE UPDATE OF deactivated_by_message_id,status ON memories
            WHEN NEW.deactivated_by_message_id IS NOT NULL AND NOT EXISTS
            (SELECT 1 FROM messages WHERE id=NEW.deactivated_by_message_id AND conversation_id=NEW.conversation_id AND role='user')
            BEGIN SELECT RAISE(ABORT,'deactivation must reference a user message in the same conversation'); END""")
        connection.execute("""CREATE TRIGGER completed_operation_requires_authorization BEFORE UPDATE OF status ON pending_operations
            WHEN OLD.status='active' AND NEW.status='completed' AND NEW.authorization_message_id IS NULL
            BEGIN SELECT RAISE(ABORT,'completed operation requires authorization provenance'); END""")
        connection.execute("PRAGMA user_version = 4")

    @staticmethod
    def _schema_v5(connection):
        connection.execute("""CREATE TABLE conversation_episodes (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            start_sequence INTEGER NOT NULL CHECK(start_sequence >= 0),
            end_sequence INTEGER NOT NULL CHECK(end_sequence >= start_sequence),
            summary TEXT NOT NULL CHECK(length(trim(summary)) > 0),
            created_at TEXT NOT NULL,
            model_name TEXT NOT NULL,
            prompt_version TEXT NOT NULL,
            UNIQUE(conversation_id, start_sequence),
            UNIQUE(conversation_id, end_sequence))""")
        connection.execute(
            "CREATE INDEX episode_chronological ON conversation_episodes(conversation_id,start_sequence,end_sequence)"
        )
        connection.execute("""CREATE TRIGGER episode_ranges_do_not_overlap BEFORE INSERT ON conversation_episodes
            WHEN EXISTS (SELECT 1 FROM conversation_episodes
                WHERE conversation_id=NEW.conversation_id
                  AND NOT(end_sequence < NEW.start_sequence OR start_sequence > NEW.end_sequence))
            BEGIN SELECT RAISE(ABORT,'episode ranges cannot overlap'); END""")
        connection.execute("PRAGMA user_version = 5")

    @staticmethod
    def _schema_v6(connection):
        connection.execute("""CREATE TABLE sms_consent (
            phone TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state IN ('pending','active','revoked','blocked')),
            pending_at TEXT, expires_at TEXT, updated_at TEXT NOT NULL)""")
        connection.execute("""CREATE TABLE sms_consent_events (
            id INTEGER PRIMARY KEY, phone TEXT NOT NULL, event_type TEXT NOT NULL,
            occurred_at TEXT NOT NULL, message_sid TEXT NOT NULL UNIQUE)""")
        connection.execute("PRAGMA user_version = 6")

    @staticmethod
    def _schema_v7(connection):
        """Add private SMS identities and a durable, single-worker message queue."""
        connection.execute("""CREATE TABLE sms_identities (
            phone TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            consent_generation INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
        connection.execute("""CREATE TABLE sms_jobs (
            id INTEGER PRIMARY KEY, message_sid TEXT NOT NULL UNIQUE,
            user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
            phone TEXT NOT NULL, consent_generation INTEGER NOT NULL,
            body TEXT NOT NULL CHECK(length(body) BETWEEN 1 AND 1600),
            state TEXT NOT NULL CHECK(state IN ('queued','processing','ready','sending','submitted','failed','uncertain','cancelled')),
            reply TEXT, provider_sid TEXT, provider_status TEXT, failure_kind TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        connection.execute("CREATE INDEX sms_jobs_queue ON sms_jobs(state,id)")
        connection.execute("PRAGMA user_version = 7")

    @staticmethod
    def _schema_v8(connection):
        """Add durable at-most-once claims for authored campaign delivery."""
        connection.execute("""CREATE TABLE IF NOT EXISTS campaign_deliveries (
            campaign_id TEXT NOT NULL, scene_id TEXT NOT NULL, phone TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('claimed','submitted','uncertain','failed','skipped')),
            provider_sid TEXT, provider_status TEXT, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(campaign_id, scene_id, phone))""")
        connection.execute("PRAGMA user_version = 8")

    def initialize(self):
        # Individual DDL statements remain inside BEGIN IMMEDIATE; executescript commits implicitly.
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version > SCHEMA_VERSION:
                    raise RuntimeError(
                        f"Database schema version {version} is newer than supported version {SCHEMA_VERSION}"
                    )
                if version < 1:
                    self._schema_v1(connection)
                    version = 1
                if version < 2:
                    self._schema_v2(connection)
                    version = 2
                if version < 3:
                    self._schema_v3(connection)
                    version = 3
                if version < 4:
                    self._schema_v4(connection)
                    version = 4
                if version < 5:
                    self._schema_v5(connection)
                    version = 5
                if version < 6:
                    self._schema_v6(connection)
                    version = 6
                if version < 7:
                    self._schema_v7(connection)
                    version = 7
                if version < 8:
                    self._schema_v8(connection)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    def _timestamp(self):
        return self.clock().astimezone(timezone.utc).isoformat()

    def sms_transition(
        self, phone: str, sid: str, action: str, *, confirmation: str = ""
    ) -> str:
        """Atomically deduplicate a provider event and update minimal consent state."""
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute(
                    "SELECT 1 FROM sms_consent_events WHERE message_sid=?", (sid,)
                ).fetchone():
                    db.commit()
                    return "duplicate"
                row = db.execute(
                    "SELECT state,pending_at,expires_at FROM sms_consent WHERE phone=?",
                    (phone,),
                ).fetchone()
                state = row["state"] if row else "revoked"
                result = "none"
                if action == "join":
                    if state not in {"active", "blocked"}:
                        db.execute(
                            "INSERT INTO sms_consent(phone,state,pending_at,expires_at,updated_at) VALUES(?,'pending',?,?,?) ON CONFLICT(phone) DO UPDATE SET state='pending',pending_at=excluded.pending_at,expires_at=excluded.expires_at,updated_at=excluded.updated_at",
                            (phone, now, confirmation, now),
                        )
                        result = "join"
                elif (
                    action == "yes"
                    and row
                    and state == "pending"
                    and row["expires_at"]
                    and row["expires_at"] >= now
                ):
                    db.execute(
                        "UPDATE sms_consent SET state='active',pending_at=NULL,expires_at=NULL,updated_at=? WHERE phone=?",
                        (now, phone),
                    )
                    result = "yes"
                elif action == "stop":
                    db.execute(
                        "UPDATE sms_identities SET consent_generation=consent_generation+1,updated_at=? WHERE phone=?",
                        (now, phone),
                    )
                    db.execute(
                        "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE phone=? AND state IN ('queued','ready')",
                        (now, phone),
                    )
                    if state != "blocked":
                        db.execute(
                            "INSERT INTO sms_consent(phone,state,updated_at) VALUES(?,'revoked',?) ON CONFLICT(phone) DO UPDATE SET state='revoked',pending_at=NULL,expires_at=NULL,updated_at=excluded.updated_at",
                            (phone, now),
                        )
                    result = "stop"
                elif action == "provider_stop":
                    db.execute(
                        "UPDATE sms_identities SET consent_generation=consent_generation+1,updated_at=? WHERE phone=?",
                        (now, phone),
                    )
                    db.execute(
                        "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE phone=? AND state IN ('queued','ready')",
                        (now, phone),
                    )
                    db.execute(
                        "INSERT INTO sms_consent(phone,state,updated_at) VALUES(?,'blocked',?) ON CONFLICT(phone) DO UPDATE SET state='blocked',pending_at=NULL,expires_at=NULL,updated_at=excluded.updated_at",
                        (phone, now),
                    )
                elif action == "provider_start" and row and state == "blocked":
                    db.execute(
                        "UPDATE sms_consent SET state='revoked',pending_at=NULL,expires_at=NULL,updated_at=? WHERE phone=?",
                        (now, phone),
                    )
                db.execute(
                    "INSERT INTO sms_consent_events(phone,event_type,occurred_at,message_sid) VALUES(?,?,?,?)",
                    (phone, action, now, sid),
                )
                db.commit()
                return result
            except Exception:
                db.rollback()
                raise

    def open_conversation(
        self, user_id: str, character_id: str
    ) -> tuple[int, list[dict[str, str]]]:
        conversation_id, history, _ = self.open_conversation_snapshot(
            user_id, character_id
        )
        return conversation_id, history

    def open_conversation_snapshot(
        self, user_id: str, character_id: str
    ) -> tuple[int, list[dict[str, str]], int]:
        """Open or resume a conversation with history and sequence from one snapshot."""
        if not isinstance(character_id, str) or not character_id.strip():
            raise ValueError(
                "Persistent conversations require a non-empty character identifier"
            )
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("Persistent conversations require a user identifier")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                now = self._now()
                connection.execute(
                    "INSERT INTO users(id, created_at) VALUES(?, ?) ON CONFLICT(id) DO NOTHING",
                    (user_id, now),
                )
                connection.execute(
                    "INSERT INTO conversations(user_id, character_id, created_at) VALUES(?, ?, ?) ON CONFLICT(user_id, character_id) DO NOTHING",
                    (user_id, character_id.strip(), now),
                )
                row = connection.execute(
                    "SELECT id, next_sequence FROM conversations WHERE user_id=? AND character_id=?",
                    (user_id, character_id.strip()),
                ).fetchone()
                messages = connection.execute(
                    "SELECT role, content FROM messages WHERE conversation_id=? ORDER BY sequence DESC LIMIT 12",
                    (row["id"],),
                ).fetchall()
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return (
            row["id"],
            list(
                reversed(
                    [{"role": r["role"], "content": r["content"]} for r in messages]
                )
            ),
            row["next_sequence"],
        )

    def sms_is_eligible(self, phone: str, allowlist: tuple[str, ...]) -> bool:
        """Require current operator authorization and persisted active consent."""
        if phone not in allowlist:
            return False
        with self.connect() as db:
            row = db.execute(
                "SELECT state FROM sms_consent WHERE phone=?", (phone,)
            ).fetchone()
        return bool(row and row["state"] == "active")

    def claim_campaign_delivery(
        self, campaign_id: str, scene_id: str, phone: str
    ) -> bool:
        """Atomically reserve one submission; existing claims are never replayed."""
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                "INSERT OR IGNORE INTO campaign_deliveries "
                "(campaign_id,scene_id,phone,state,created_at,updated_at) "
                "VALUES(?,?,?,'claimed',?,?)",
                (campaign_id, scene_id, phone, now, now),
            )
            db.commit()
            return cursor.rowcount == 1

    def update_campaign_delivery(
        self,
        campaign_id: str,
        scene_id: str,
        phone: str,
        state: str,
        provider_sid: str | None = None,
        provider_status: str | None = None,
    ) -> None:
        """Record accepted, ambiguous, failed, or skipped submission outcome."""
        if state not in {"submitted", "uncertain", "failed", "skipped"}:
            raise ValueError("invalid campaign delivery state")
        with self.connect() as db:
            db.execute(
                "UPDATE campaign_deliveries SET state=?,provider_sid=?,provider_status=?,updated_at=? "
                "WHERE campaign_id=? AND scene_id=? AND phone=?",
                (
                    state,
                    provider_sid,
                    provider_status,
                    self._timestamp(),
                    campaign_id,
                    scene_id,
                    phone,
                ),
            )

    def enqueue_sms(
        self,
        phone: str,
        sid: str,
        body: str,
        allowlist: tuple[str, ...],
        *,
        max_pending=20,
        max_body=1600,
    ) -> str:
        """Atomically map an enrolled phone and persist one eligible inbound turn."""
        if not body or len(body) > max_body:
            return "invalid"
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if (
                    db.execute(
                        "SELECT 1 FROM sms_jobs WHERE message_sid=?", (sid,)
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM sms_consent_events WHERE message_sid=?", (sid,)
                    ).fetchone()
                ):
                    db.commit()
                    return "duplicate"
                if (
                    phone not in allowlist
                    or not db.execute(
                        "SELECT 1 FROM sms_consent WHERE phone=? AND state='active'",
                        (phone,),
                    ).fetchone()
                ):
                    db.commit()
                    return "ineligible"
                identity = db.execute(
                    "SELECT user_id,consent_generation FROM sms_identities WHERE phone=?",
                    (phone,),
                ).fetchone()
                if identity is None:
                    user_id = str(uuid.uuid4())
                    db.execute(
                        "INSERT INTO users(id,created_at) VALUES(?,?)", (user_id, now)
                    )
                    db.execute(
                        "INSERT INTO sms_identities(phone,user_id,consent_generation,created_at,updated_at) VALUES(?,?,0,?,?)",
                        (phone, user_id, now, now),
                    )
                    generation = 0
                else:
                    user_id, generation = (
                        identity["user_id"],
                        identity["consent_generation"],
                    )
                count = db.execute(
                    "SELECT COUNT(*) FROM sms_jobs WHERE state IN ('queued','processing','ready','sending')"
                ).fetchone()[0]
                if count >= max_pending:
                    db.commit()
                    return "full"
                db.execute(
                    "INSERT INTO sms_jobs(message_sid,user_id,phone,consent_generation,body,state,created_at,updated_at) VALUES(?,?,?,?,?,'queued',?,?)",
                    (sid, user_id, phone, generation, body, now, now),
                )
                db.execute(
                    "INSERT INTO sms_consent_events(phone,event_type,occurred_at,message_sid) VALUES(?,?,?,?)",
                    (phone, "inbound", now, sid),
                )
                db.commit()
                return "queued"
            except Exception:
                db.rollback()
                raise

    def claim_sms_job(self):
        """Claim one queued message; quarantine any crash-left processing/sending work."""
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE sms_jobs SET state='uncertain',failure_kind='worker_restart',updated_at=? WHERE state IN ('processing','sending')",
                (now,),
            )
            job = db.execute(
                "SELECT * FROM sms_jobs WHERE state IN ('queued','ready') ORDER BY id LIMIT 1"
            ).fetchone()
            if not job:
                db.commit()
                return None
            if job["state"] == "queued":
                db.execute(
                    "UPDATE sms_jobs SET state='processing',updated_at=? WHERE id=?",
                    (now, job["id"]),
                )
            db.commit()
            return dict(job)

    def update_sms_job(self, job_id: int, state: str, **fields) -> None:
        allowed = {"reply", "provider_sid", "provider_status", "failure_kind"}
        if set(fields) - allowed:
            raise ValueError("Invalid SMS job field")
        values = {**fields, "state": state, "updated_at": self._timestamp()}
        with self.connect() as db:
            db.execute(
                "UPDATE sms_jobs SET "
                + ",".join(f"{key}=?" for key in values)
                + " WHERE id=?",
                (*values.values(), job_id),
            )

    def _sms_job_is_current(self, db, job_id, allowlist):
        row = db.execute(
            """SELECT j.state,j.phone,j.consent_generation,c.state AS consent_state,
                      i.consent_generation AS current_generation
               FROM sms_jobs j
               JOIN sms_consent c ON c.phone=j.phone
               JOIN sms_identities i ON i.phone=j.phone
               WHERE j.id=?""",
            (job_id,),
        ).fetchone()
        return bool(
            row
            and row["phone"] in allowlist
            and row["consent_state"] == "active"
            and row["consent_generation"] == row["current_generation"]
        ), row

    def mark_sms_ready(
        self, job_id: int, reply: str, allowlist: tuple[str, ...]
    ) -> bool:
        """Persist inference only while the processing job still owns active consent."""
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current, row = self._sms_job_is_current(db, job_id, allowlist)
            if not current or row["state"] != "processing":
                if row and row["state"] == "processing":
                    db.execute(
                        "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE id=? AND state='processing'",
                        (now, job_id),
                    )
                db.commit()
                return False
            changed = db.execute(
                "UPDATE sms_jobs SET state='ready',reply=?,updated_at=? WHERE id=? AND state='processing'",
                (reply, now, job_id),
            )
            db.commit()
            return changed.rowcount == 1

    def begin_sms_sending(
        self, job_id: int, reply: str, allowlist: tuple[str, ...]
    ) -> bool:
        """Atomically fence consent and move a ready reply into sending."""
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current, row = self._sms_job_is_current(db, job_id, allowlist)
            if not current or row["state"] != "ready":
                if row and row["state"] == "ready":
                    db.execute(
                        "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE id=? AND state='ready'",
                        (now, job_id),
                    )
                db.commit()
                return False
            changed = db.execute(
                "UPDATE sms_jobs SET state='sending',reply=?,updated_at=? WHERE id=? AND state='ready'",
                (reply, now, job_id),
            )
            db.commit()
            return changed.rowcount == 1

    def finish_sms_job(self, job_id: int, state: str, **fields) -> bool:
        """Record send outcome only if the job is still in the expected sending state."""
        if state not in {"submitted", "uncertain"}:
            raise ValueError("Invalid SMS send outcome")
        allowed = {"provider_sid", "provider_status", "failure_kind"}
        if set(fields) - allowed:
            raise ValueError("Invalid SMS job field")
        values = {**fields, "state": state, "updated_at": self._timestamp()}
        with self.connect() as db:
            changed = db.execute(
                "UPDATE sms_jobs SET "
                + ",".join(f"{key}=?" for key in values)
                + " WHERE id=? AND state='sending'",
                (*values.values(), job_id),
            )
            return changed.rowcount == 1

    def fail_sms_job(self, job_id: int, expected_state: str, failure_kind: str) -> bool:
        """Fail a job only from the state that encountered the error."""
        if expected_state not in {"processing", "sending"}:
            raise ValueError("Invalid expected SMS job state")
        state = "failed" if expected_state == "processing" else "uncertain"
        with self.connect() as db:
            changed = db.execute(
                "UPDATE sms_jobs SET state=?,failure_kind=?,updated_at=? WHERE id=? AND state=?",
                (state, failure_kind, self._timestamp(), job_id, expected_state),
            )
            return changed.rowcount == 1

    def cancel_sms_job(self, job_id: int, expected_state: str) -> bool:
        if expected_state not in {"processing", "ready"}:
            raise ValueError("Invalid expected SMS job state")
        with self.connect() as db:
            changed = db.execute(
                "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE id=? AND state=?",
                (self._timestamp(), job_id, expected_state),
            )
            return changed.rowcount == 1

    def sms_job_eligible(self, job: dict, allowlist: tuple[str, ...]) -> bool:
        if job["phone"] not in allowlist:
            return False
        with self.connect() as db:
            row = db.execute(
                "SELECT c.state,i.consent_generation FROM sms_consent c JOIN sms_identities i ON i.phone=c.phone WHERE c.phone=?",
                (job["phone"],),
            ).fetchone()
        return bool(
            row
            and row["state"] == "active"
            and row["consent_generation"] == job["consent_generation"]
        )

    def sms_identity_user(self, phone: str) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT user_id FROM sms_identities WHERE phone=?", (phone,)
            ).fetchone()
        return row[0] if row else None

    def sms_queue_status(self) -> dict[str, int]:
        with self.connect() as db:
            return {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT state,COUNT(*) FROM sms_jobs GROUP BY state"
                )
            }

    def revoke_sms_consent(self, phone: str) -> None:
        """Locally revoke consent before removing/re-adding an allowlist entry."""
        if not is_canonical_e164(phone):
            raise ValueError("SMS revocation requires a canonical E.164 number")
        now = self._timestamp()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT state FROM sms_consent WHERE phone=?", (phone,)
                ).fetchone()
                if row and row["state"] == "blocked":
                    db.commit()
                    return
                db.execute(
                    "INSERT INTO sms_consent(phone,state,updated_at) VALUES(?,'revoked',?) ON CONFLICT(phone) DO UPDATE SET state='revoked',pending_at=NULL,expires_at=NULL,updated_at=excluded.updated_at",
                    (phone, now),
                )
                db.execute(
                    "UPDATE sms_identities SET consent_generation=consent_generation+1,updated_at=? WHERE phone=?",
                    (now, phone),
                )
                db.execute(
                    "UPDATE sms_jobs SET state='cancelled',updated_at=? WHERE phone=? AND state IN ('queued','ready')",
                    (now, phone),
                )
                db.commit()
            except Exception:
                db.rollback()
                raise

    def next_sequence(self, conversation_id: int) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT next_sequence FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()
        return row[0]

    def active_memories(self, conversation_id: int, limit: int = 30) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT category,key,value,holiday,season_year,event_date,status FROM memories WHERE conversation_id=? AND status='active' ORDER BY updated_at DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def history_context(
        self, conversation_id: int, limit: int = 20
    ) -> list[dict[str, str]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT role,content FROM messages WHERE conversation_id=? ORDER BY sequence DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        return list(
            reversed([{"role": r["role"], "content": r["content"]} for r in rows])
        )

    def next_eligible_episode(self, episode_size=24, recent_window=12, exclude=()):
        """Return the earliest complete, aged range for one conversation."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id,next_sequence FROM conversations ORDER BY id"
            ).fetchall()
            for conversation in rows:
                if conversation["id"] in exclude:
                    continue
                prior = connection.execute(
                    "SELECT start_sequence,end_sequence FROM conversation_episodes WHERE conversation_id=? ORDER BY start_sequence",
                    (conversation["id"],),
                ).fetchall()
                start = prior[-1]["end_sequence"] + 1 if prior else 0
                end = start + episode_size - 1
                if end > conversation["next_sequence"] - recent_window - 1:
                    continue
                messages = connection.execute(
                    "SELECT sequence,role,content FROM messages WHERE conversation_id=? AND sequence BETWEEN ? AND ? ORDER BY sequence",
                    (conversation["id"], start, end),
                ).fetchall()
                if (
                    len(messages) != episode_size
                    or messages[0]["sequence"] != start
                    or messages[-1]["sequence"] != end
                ):
                    continue
                transcript = "\n".join(
                    f"{row['role'].capitalize()}: {row['content']}" for row in messages
                )
                return {
                    "conversation_id": conversation["id"],
                    "start_sequence": start,
                    "end_sequence": end,
                    "transcript": transcript,
                }
        return None

    def save_episode(
        self,
        conversation_id,
        start_sequence,
        end_sequence,
        summary,
        model_name,
        prompt_version,
    ):
        """Atomically persist an episode, rejecting overlapping ranges."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                overlap = connection.execute(
                    "SELECT 1 FROM conversation_episodes WHERE conversation_id=? AND NOT(end_sequence < ? OR start_sequence > ?) LIMIT 1",
                    (conversation_id, start_sequence, end_sequence),
                ).fetchone()
                if overlap:
                    raise StorageError("Episode range overlaps an existing episode")
                connection.execute(
                    "INSERT INTO conversation_episodes(conversation_id,start_sequence,end_sequence,summary,created_at,model_name,prompt_version) VALUES(?,?,?,?,?,?,?)",
                    (
                        conversation_id,
                        start_sequence,
                        end_sequence,
                        summary,
                        self._timestamp(),
                        model_name,
                        prompt_version,
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def episode_context(self, conversation_id, char_budget=3600):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT start_sequence,end_sequence,summary FROM conversation_episodes WHERE conversation_id=? ORDER BY start_sequence DESC",
                (conversation_id,),
            ).fetchall()
        selected = []
        used = 0
        for row in rows:
            item = f"Episode ({row['start_sequence']}–{row['end_sequence']}): {row['summary']}"
            if used + len(item) > char_budget:
                break
            selected.append((row["start_sequence"], item))
            used += len(item)
        selected.sort()
        return [item for _, item in selected]

    def unsummarized_older_context(self, conversation_id, limit=12):
        """A small bridge for old history not yet covered by a completed episode."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(end_sequence),-1) FROM conversation_episodes WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
            oldest_covered = row[0]
            latest = connection.execute(
                "SELECT next_sequence FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()[0]
            lower = max(oldest_covered + 1, latest - 24)
            upper = latest - 12
            if upper < lower:
                return []
            rows = connection.execute(
                "SELECT role,content FROM messages WHERE conversation_id=? AND sequence BETWEEN ? AND ? ORDER BY sequence LIMIT ?",
                (conversation_id, lower, upper, limit),
            ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in rows]

    def christmas_wishes(self, conversation_id: int, season_year: int) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT key,value,holiday,season_year FROM memories WHERE conversation_id=? AND category='holiday_wish' AND status='active' AND lower(holiday)='christmas' AND season_year=? ORDER BY id",
                (conversation_id, season_year),
            ).fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _validate_removal_target(
        connection, conversation_id, memory_id, item, season_year
    ):
        if memory_id is None:
            raise StorageError("A removal requires an explicitly resolved target")
        row = connection.execute(
            "SELECT category,key,value,holiday,season_year,status FROM memories WHERE id=? AND conversation_id=?",
            (memory_id, conversation_id),
        ).fetchone()
        if row is None:
            raise StorageError("Removal target does not belong to this conversation")
        if (
            row["category"] != "holiday_wish"
            or row["status"] != "active"
            or (row["holiday"] or "").casefold() != "christmas"
            or row["season_year"] != season_year
        ):
            raise StorageError(
                "Removal target is not an active Christmas wish for this season"
            )
        if item.casefold() not in {row["value"].casefold(), row["key"].casefold()}:
            raise StorageError("Removal target does not match the proposed item")
        return row

    @staticmethod
    def _normalized_wish_key(item):
        if not isinstance(item, str) or not item.strip() or len(item) > 100:
            raise StorageError("Invalid Christmas wish item")
        key = item.casefold()
        if not key or len(key) > MEMORY_KEY_MAX_LENGTH:
            raise StorageError("Christmas wish item exceeds the 80-character key limit")
        return key

    def active_pending(self, conversation_id: int):
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM pending_operations WHERE conversation_id=? AND status='active'",
                (conversation_id,),
            ).fetchone()
        if row and row["expires_at"] <= self._timestamp():
            with self.connect() as connection:
                connection.execute(
                    "UPDATE pending_operations SET status='expired' WHERE id=? AND status='active'",
                    (row["id"],),
                )
            return None
        return dict(row) if row else None

    def propose(
        self,
        conversation_id,
        expected_count,
        user_text,
        question,
        operation_type,
        item,
        season_year,
        memory_id=None,
        ttl_hours=24,
    ):
        now = self.clock().astimezone(timezone.utc)
        op_id = str(uuid.uuid4())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._normalized_wish_key(item)
                active = connection.execute(
                    "SELECT id FROM pending_operations WHERE conversation_id=? AND status='active'",
                    (conversation_id,),
                ).fetchone()
                if active:
                    raise StorageError("A pending operation already exists")
                if operation_type == "remove":
                    self._validate_removal_target(
                        connection, conversation_id, memory_id, item, season_year
                    )
                elif operation_type != "add" or memory_id is not None:
                    raise StorageError("Invalid Christmas list operation")
                changed = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence+2 WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if changed.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                user_id = self._insert_message(
                    connection, conversation_id, expected_count, "user", user_text
                )
                confirmation_id = self._insert_message(
                    connection,
                    conversation_id,
                    expected_count + 1,
                    "assistant",
                    question,
                )
                connection.execute(
                    "INSERT INTO pending_operations(id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,current_prompt_message_id,authorization_message_id,created_at,expires_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        op_id,
                        conversation_id,
                        operation_type,
                        item,
                        memory_id,
                        "christmas",
                        season_year,
                        user_id,
                        confirmation_id,
                        confirmation_id,
                        None,
                        now.isoformat(),
                        (now + timedelta(hours=ttl_hours)).isoformat(),
                        "active",
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return op_id

    def supersede_pending(
        self,
        conversation_id,
        expected_count,
        pending_id,
        user_text,
        question,
        item,
        season_year,
        ttl_hours=24,
        memory_id=None,
    ):
        """Atomically record a correction, supersede its proposal, and create a new one."""
        now = self.clock().astimezone(timezone.utc)
        op_id = str(uuid.uuid4())
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._normalized_wish_key(item)
                old = connection.execute(
                    "SELECT * FROM pending_operations WHERE id=? AND conversation_id=? AND status='active'",
                    (pending_id, conversation_id),
                ).fetchone()
                if (
                    not old
                    or old["expires_at"] <= now.isoformat()
                    or old["season_year"] != season_year
                ):
                    raise StorageError(
                        "Pending operation is no longer active for this season"
                    )
                if not self._is_current_confirmation(
                    connection, conversation_id, old["current_prompt_message_id"]
                ):
                    raise StorageError(
                        "Pending confirmation is no longer the latest assistant question"
                    )
                if old["operation_type"] == "remove":
                    self._validate_removal_target(
                        connection, conversation_id, memory_id, item, season_year
                    )
                elif memory_id is not None:
                    raise StorageError("An addition cannot have a removal target")
                changed = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence+2 WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if changed.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                source_id = self._insert_message(
                    connection, conversation_id, expected_count, "user", user_text
                )
                confirmation_id = self._insert_message(
                    connection,
                    conversation_id,
                    expected_count + 1,
                    "assistant",
                    question,
                )
                connection.execute(
                    "UPDATE pending_operations SET status='superseded' WHERE id=? AND status='active'",
                    (pending_id,),
                )
                connection.execute(
                    "INSERT INTO pending_operations(id,conversation_id,operation_type,proposed_item,memory_id,holiday,season_year,source_message_id,confirmation_message_id,current_prompt_message_id,authorization_message_id,created_at,expires_at,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        op_id,
                        conversation_id,
                        old["operation_type"],
                        item,
                        memory_id,
                        "christmas",
                        season_year,
                        source_id,
                        confirmation_id,
                        confirmation_id,
                        None,
                        now.isoformat(),
                        (now + timedelta(hours=ttl_hours)).isoformat(),
                        "active",
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return op_id

    def clarify_pending(
        self, conversation_id, expected_count, pending_id, user_text, question
    ):
        """Persist a clarification while preserving the same pending operation and expiry."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                pending = connection.execute(
                    "SELECT id, expires_at, status, current_prompt_message_id, operation_type, memory_id, proposed_item, season_year FROM pending_operations WHERE id=? AND conversation_id=?",
                    (pending_id, conversation_id),
                ).fetchone()
                if (
                    not pending
                    or pending["status"] != "active"
                    or pending["expires_at"] <= self._timestamp()
                ):
                    raise StorageError("Pending operation is no longer active")
                if not self._is_current_confirmation(
                    connection, conversation_id, pending["current_prompt_message_id"]
                ):
                    raise StorageError(
                        "Pending confirmation is no longer the latest assistant question"
                    )
                if pending["operation_type"] == "remove":
                    self._validate_removal_target(
                        connection,
                        conversation_id,
                        pending["memory_id"],
                        pending["proposed_item"],
                        pending["season_year"],
                    )
                changed = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence+2 WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if changed.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                self._insert_message(
                    connection, conversation_id, expected_count, "user", user_text
                )
                confirmation_id = self._insert_message(
                    connection,
                    conversation_id,
                    expected_count + 1,
                    "assistant",
                    question,
                )
                connection.execute(
                    "UPDATE pending_operations SET current_prompt_message_id=? WHERE id=?",
                    (confirmation_id, pending_id),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def cancel_pending(
        self, pending_id, conversation_id, expected_count, status="cancelled"
    ):
        if status not in {"cancelled", "expired"}:
            raise ValueError("Invalid pending operation status")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                current = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if current.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                updated = connection.execute(
                    "UPDATE pending_operations SET status=? WHERE id=? AND conversation_id=? AND status='active'",
                    (status, pending_id, conversation_id),
                )
                if updated.rowcount != 1:
                    raise StorageError("Pending operation is no longer active")
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _insert_message(connection, conversation_id, sequence, role, content):
        cursor = connection.execute(
            "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,?,?,?,?)",
            (conversation_id, sequence, role, content, ConversationStore._now()),
        )
        return cursor.lastrowid

    @staticmethod
    def _is_current_confirmation(connection, conversation_id, confirmation_message_id):
        latest = connection.execute(
            "SELECT id, role FROM messages WHERE conversation_id=? ORDER BY sequence DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
        return bool(
            latest
            and latest["role"] == "assistant"
            and latest["id"] == confirmation_message_id
        )

    def resolve_pending(
        self,
        conversation_id,
        expected_count,
        pending_id,
        user_text,
        assistant_text,
        outcome,
        current_season=None,
    ):
        """Persist response and, on success, mutation in one serialized transaction."""
        now = self.clock().astimezone(timezone.utc)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                pending = connection.execute(
                    "SELECT * FROM pending_operations WHERE id=? AND conversation_id=? AND status='active'",
                    (pending_id, conversation_id),
                ).fetchone()
                if (
                    not pending
                    or pending["expires_at"] <= now.isoformat()
                    or (
                        current_season is not None
                        and pending["season_year"] != current_season
                    )
                ):
                    if pending:
                        connection.execute(
                            "UPDATE pending_operations SET status='expired' WHERE id=?",
                            (pending_id,),
                        )
                    raise StorageError("Pending operation is no longer active")
                if not self._is_current_confirmation(
                    connection, conversation_id, pending["current_prompt_message_id"]
                ):
                    raise StorageError(
                        "Pending confirmation is no longer the latest assistant question"
                    )
                update = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence+2 WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if update.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                source_id = self._insert_message(
                    connection, conversation_id, expected_count, "user", user_text
                )
                self._insert_message(
                    connection,
                    conversation_id,
                    expected_count + 1,
                    "assistant",
                    assistant_text,
                )
                status = outcome
                if outcome == "completed":
                    if pending["season_year"] != current_season:
                        raise StorageError(
                            "Pending operation belongs to a different Christmas season"
                        )
                    if pending["operation_type"] == "add":
                        key = self._normalized_wish_key(pending["proposed_item"])
                        connection.execute(
                            "INSERT INTO memories(conversation_id,category,key,value,source_message_id,holiday,season_year,status,created_at,updated_at) VALUES(?,'holiday_wish',?,?,?,'christmas',?,'active',?,?) ON CONFLICT DO UPDATE SET status='active', source_message_id=excluded.source_message_id, deactivated_by_message_id=NULL, updated_at=excluded.updated_at",
                            (
                                conversation_id,
                                key,
                                pending["proposed_item"],
                                pending["source_message_id"],
                                pending["season_year"],
                                now.isoformat(),
                                now.isoformat(),
                            ),
                        )
                    else:
                        self._validate_removal_target(
                            connection,
                            conversation_id,
                            pending["memory_id"],
                            pending["proposed_item"],
                            pending["season_year"],
                        )
                        changed = connection.execute(
                            "UPDATE memories SET status='inactive',deactivated_by_message_id=?,updated_at=? WHERE id=? AND conversation_id=? AND status='active'",
                            (
                                source_id,
                                now.isoformat(),
                                pending["memory_id"],
                                conversation_id,
                            ),
                        ).rowcount
                        if changed != 1:
                            raise StorageError("Removal target is no longer active")
                elif outcome == "corrected":
                    connection.execute(
                        "UPDATE pending_operations SET status='superseded' WHERE id=?",
                        (pending_id,),
                    )
                    raise StorageError("Correction requires a new proposal transaction")
                connection.execute(
                    "UPDATE pending_operations SET status=?, authorization_message_id=? WHERE id=? AND status='active'",
                    (status, source_id if status == "completed" else None, pending_id),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def append_turn(
        self,
        conversation_id: int,
        expected_count: int,
        user_text: str,
        answer: str,
        operations: list[dict] | None = None,
    ):
        """Append a turn and optional legacy memory operations.

        The ``operations`` parameter is an internal compatibility interface for
        historical extraction tests and experiments. Production conversation code
        must pass no operations; Christmas wish mutations require the confirmation
        workflow and must not use this method to bypass it.
        """
        now = self._now()
        operations = operations or []
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = connection.execute(
                    "UPDATE conversations SET next_sequence=next_sequence+2 WHERE id=? AND next_sequence=?",
                    (conversation_id, expected_count),
                )
                if cursor.rowcount != 1:
                    raise StorageError(
                        "Conversation changed in another session; reopen it to load the latest history"
                    )
                user_cursor = connection.execute(
                    "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,?, 'user',?,?)",
                    (conversation_id, expected_count, user_text, now),
                )
                connection.execute(
                    "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,?, 'assistant',?,?)",
                    (conversation_id, expected_count + 1, answer, now),
                )
                source_id = user_cursor.lastrowid
                for operation in operations:
                    if operation.get("action") not in {"upsert", "remove"}:
                        raise StorageError("Invalid memory operation")
                    if operation.get("category") not in MEMORY_CATEGORIES:
                        raise StorageError("Invalid memory category")
                    if (
                        not isinstance(operation.get("key"), str)
                        or not operation["key"].strip()
                    ):
                        raise StorageError("Invalid memory key")
                    if operation["action"] == "upsert" and not isinstance(
                        operation.get("value"), str
                    ):
                        raise StorageError("Invalid memory value")
                    common = (
                        conversation_id,
                        operation["category"],
                        operation["key"],
                        operation.get("holiday"),
                        operation.get("season_year"),
                    )
                    if operation["action"] == "remove":
                        connection.execute(
                            "UPDATE memories SET status='inactive', deactivated_by_message_id=?, updated_at=? WHERE conversation_id=? AND category=? AND key=? AND COALESCE(holiday,'')=COALESCE(?,'') AND COALESCE(season_year,-1)=COALESCE(?,-1) AND status='active'",
                            (source_id, now, *common),
                        )
                    else:
                        connection.execute(
                            """INSERT INTO memories(conversation_id,category,key,value,source_message_id,holiday,season_year,event_date,status,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,?,?, 'active',?,?) ON CONFLICT DO UPDATE SET value=excluded.value,source_message_id=excluded.source_message_id,event_date=excluded.event_date,status='active',deactivated_by_message_id=NULL,updated_at=excluded.updated_at""",
                            (
                                conversation_id,
                                operation["category"],
                                operation["key"],
                                operation["value"],
                                source_id,
                                operation.get("holiday"),
                                operation.get("season_year"),
                                operation.get("event_date"),
                                now,
                                now,
                            ),
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
