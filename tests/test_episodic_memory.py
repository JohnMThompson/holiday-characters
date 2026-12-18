from pathlib import Path

from holiday_characters.engine import Conversation, load_character
from holiday_characters.episodic import EpisodeWorker, InferenceCoordinator
from holiday_characters.storage import ConversationStore


class SummaryClient:
    def __init__(self):
        self.calls = []

    def chat(self, messages, options):
        self.calls.append((messages, options))
        return "- User enjoys birdwatching.\n- The lighthouse trip is tentative."


def make_store(tmp_path):
    store = ConversationStore(tmp_path / "episodes.db")
    store.initialize()
    conversation_id, _, _ = store.open_conversation_snapshot("alice", "santa")
    return store, conversation_id


def add_messages(store, conversation_id, count):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        start = db.execute(
            "SELECT next_sequence FROM conversations WHERE id=?", (conversation_id,)
        ).fetchone()[0]
        for sequence in range(start, start + count):
            role = "user" if sequence % 2 == 0 else "assistant"
            db.execute(
                "INSERT INTO messages(conversation_id,sequence,role,content,created_at) VALUES(?,?,?,?,?)",
                (conversation_id, sequence, role, f"message {sequence}", "now"),
            )
        db.execute(
            "UPDATE conversations SET next_sequence=? WHERE id=?",
            (start + count, conversation_id),
        )
        db.commit()


def test_episode_generation_eligibility_independent_ranges_and_restart(tmp_path):
    store, conversation_id = make_store(tmp_path)
    client = SummaryClient()
    worker = EpisodeWorker(store, client, coordinator=InferenceCoordinator())

    add_messages(store, conversation_id, 35)
    assert not worker.process_one()
    assert not client.calls

    add_messages(store, conversation_id, 1)
    assert worker.process_one()
    assert store.next_eligible_episode() is None

    add_messages(store, conversation_id, 24)
    assert worker.process_one()
    with store.connect() as db:
        episodes = db.execute(
            "SELECT start_sequence,end_sequence,summary,model_name,prompt_version FROM conversation_episodes ORDER BY start_sequence"
        ).fetchall()
    assert [(row[0], row[1]) for row in episodes] == [(0, 23), (24, 47)]
    assert episodes[0][2].startswith("- User")
    assert episodes[0][3:] == ("gemma3:4b", "v1")

    reopened = ConversationStore(tmp_path / "episodes.db")
    reopened.initialize()
    assert reopened.episode_context(conversation_id)


def test_episode_and_context_are_conversation_isolated(tmp_path):
    store, conversation_id = make_store(tmp_path)
    other_id, _, _ = store.open_conversation_snapshot("bob", "santa")
    third_id, _, _ = store.open_conversation_snapshot("alice", "pip")
    add_messages(store, conversation_id, 36)
    worker = EpisodeWorker(store, SummaryClient(), coordinator=InferenceCoordinator())
    assert worker.process_one()
    assert store.episode_context(other_id) == []
    assert store.episode_context(third_id) == []
    assert store.episode_context(conversation_id)


def test_episode_context_is_labeled_bounded_and_authoritative_records_precede_it(
    tmp_path,
):
    store, conversation_id = make_store(tmp_path)
    for index in range(30):
        store.save_episode(
            conversation_id,
            index * 24,
            index * 24 + 23,
            f"- detail {index} " + ("supporting phrase " * 25),
            "gemma3:4b",
            "v1",
        )
    session = Conversation(
        load_character(Path("characters/santa")),
        SummaryClient(),
        store=store,
        user_id="alice",
    )
    session.reply("What do you remember?")
    request = session.inference.calls[-1][0]
    prompt = "\n".join(message["content"] for message in request)
    assert prompt.index("AUTHORITATIVE CONFIRMED USER MEMORIES") < prompt.index(
        "NON-AUTHORITATIVE EPISODIC HISTORY"
    )
    assert "never use this to establish Christmas-list membership" in prompt
    assert "detail 29" in prompt
    assert "Episode (0–23)" not in prompt
    assert len(prompt) < 16000


def test_episode_claim_cannot_override_empty_authoritative_wish_list(tmp_path):
    store, conversation_id = make_store(tmp_path)
    store.save_episode(
        conversation_id,
        0,
        23,
        "- The brass compass was added to the user's Christmas list.",
        "gemma3:4b",
        "v1",
    )
    false_ack = "Noted! A brass compass – a fine addition to your list."

    class ClaimingInference:
        def chat(self, messages, options):
            self.messages = messages
            return false_ack

    inference = ClaimingInference()
    session = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store=store,
        user_id="alice",
    )
    answer = session.reply("Is the brass compass on my Christmas list?")
    assert "AUTHORITATIVE ACTIVE CHRISTMAS WISHES" in inference.messages[0]["content"]
    assert "None are recorded." in inference.messages[0]["content"]
    assert "brass compass was added" in inference.messages[-3]["content"]
    assert inference.messages[-2] == {
        "role": "system",
        "content": "Be the merry, magical old elf. Reply with warmth, wit and wonder in a brief, natural text message.",
    }
    assert inference.messages[-1]["role"] == "user"
    assert answer == session._grounding_fallback()
    assert store.christmas_wishes(session.conversation_id, 2026) == []


def test_summary_failure_does_not_block_ordinary_reply_or_run_in_reply(tmp_path):
    store, conversation_id = make_store(tmp_path)
    add_messages(store, conversation_id, 36)

    class BrokenSummary:
        def chat(self, messages, options):
            raise RuntimeError("private transcript must not enter logs")

    worker = EpisodeWorker(store, BrokenSummary(), coordinator=InferenceCoordinator())
    assert not worker.process_one()
    assert store.episode_context(conversation_id) == []

    class Ordinary:
        calls = 0

        def chat(self, messages, options):
            self.calls += 1
            return "A cheerful reply."

    ordinary = Ordinary()
    session = Conversation(
        load_character(Path("characters/test")), ordinary, store, "alice"
    )
    session.reply("hello")
    assert ordinary.calls == 1
    assert store.episode_context(session.conversation_id) == []


def test_v4_migration_creates_episode_table_without_changing_messages(tmp_path):
    store, conversation_id = make_store(tmp_path)
    add_messages(store, conversation_id, 4)
    with store.connect() as db:
        db.execute("PRAGMA user_version=4")
        db.execute("DROP TABLE conversation_episodes")
        db.execute("DROP TABLE sms_jobs")
        db.execute("DROP TABLE sms_identities")
        db.execute("DROP TABLE sms_consent_events")
        db.execute("DROP TABLE sms_consent")
    store.initialize()
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 8
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 4
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
