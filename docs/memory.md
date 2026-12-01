# Conversation persistence and future memory

## Current SQLite conversation history

Persistent mode uses Python's standard `sqlite3` module. `users` stores stable local user IDs; `conversations` stores one row per `(user_id, character_id)` pair with a database uniqueness constraint; and `messages` stores role, content, monotonically increasing sequence, and UTC timestamp. Foreign keys are enabled on every connection. `PRAGMA user_version` tracks schema migrations. Migrations are additive and transactional; a database with a newer unsupported schema is rejected, never reset.

Character IDs are stable identifiers from each character's `config.yaml` `id` field (`santa`, `pip`); the character directory name is a fallback for older configs. Display names may change without splitting identity. User IDs are selected with `--user`. This is a trusted local identity selector, not authentication.

On startup the console initializes the schema and loads all messages for the selected user-character pair in sequence order. Inference receives the latest 12 messages plus the system prompt and current user turn. The full successful history remains stored. The system prompt and rejected model drafts are never stored. Inference completes before the write transaction begins; the user and assistant messages and sequence update commit atomically. A failed inference persists nothing. If the database write fails, the console reports a database error and in-memory history remains unchanged.

Concurrent sessions use an optimistic sequence check. A stale session cannot append over a newer turn: it receives an error and must be reopened to load current history. SQLite serializes individual writes, but two sessions can still generate answers from the same prior context before one wins the write. Applications needing strict turn ordering should add conversation-level coordination. Database and WAL backup/retention policies are not implemented.

Raw transcript retention is distinct from selective long-term memory. This milestone retains complete transcripts indefinitely. Selective memory, when implemented, will be grounded in user-provided information, correctable, discreet, isolated by user-character relationship, and deletable. Approved future categories are Preferences, Favorites, Personal details, Traditions, Important events, and Holiday wishes, including season-aware Christmas lists. Christmas list accuracy is a v0.2.0 release acceptance criterion. Selective memory extraction, retrieval, summarization, and deletion controls are future work; none are implemented here.
