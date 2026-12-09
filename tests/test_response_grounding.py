from datetime import date
from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character
from holiday_characters.response_grounding import claims_persistent_memory_change
from holiday_characters.storage import ConversationStore


class StubInference:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.calls = []

    def chat(self, messages, options):
        self.calls.append(messages)
        return next(self.answers, "A cheerful answer.")


@pytest.mark.parametrize(
    "response",
    [
        "Right you are. I've taken the smartwatch off your list.",
        "I've removed the piano from your list.",
        "I've added enough gingerbread to the list.",
        "Excellent! I've made a note of it.",
        "I'll remember that you like gingerbread.",
        "Your Christmas list now includes a microscope.",
        "You mentioned gingerbread cookies earlier.",
        "I've updated your favorite cookie to gingerbread.",
        "I've added your birthday to my records.",
        "Noted! A brass compass – a fine addition to your list.",
    ],
)
def test_unsupported_persistent_memory_claims_are_detected(response):
    assert claims_persistent_memory_change(response)


def test_ordinary_santa_activity_is_not_flagged():
    assert not claims_persistent_memory_change(
        "The elves have added a fresh row of toys to the sleigh."
    )


def test_exact_add_confirmation_without_pending_cannot_create_memory(tmp_path):
    store = ConversationStore(tmp_path / "no-pending.db")
    false_ack = "Noted! A brass compass – a fine addition to your list."
    inference = StubInference(false_ack)
    session = Conversation(
        load_character(Path("characters/santa")), inference, store, "alice"
    )
    answer = session.reply("Yes, please add it to my Christmas list")
    assert answer == session._grounding_fallback()
    assert store.christmas_wishes(session.conversation_id, 2026) == []
    assert store.active_pending(session.conversation_id) is None


@pytest.mark.parametrize(
    "response",
    [
        "Right you are. I've taken the smartwatch off your list.",
        "I've removed the piano from your list.",
        "I've added enough gingerbread to the list.",
        "Excellent! I've made a note of it.",
    ],
)
def test_rejected_model_claim_is_not_persisted_and_uses_one_inference(
    tmp_path, response
):
    store = ConversationStore(tmp_path / "grounding.db")
    inference = StubInference(response)
    session = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store,
        "alice",
        lambda: date(2026, 12, 1),
    )
    answer = session.reply("I don't want a smartwatch for Christmas")
    assert answer == session._grounding_fallback()
    assert len(inference.calls) == 1
    with store.connect() as db:
        history = [
            r[0]
            for r in db.execute("SELECT content FROM messages WHERE role='assistant'")
        ]
    assert response not in history
    assert answer in history
    assert store.active_memories(session.conversation_id) == []


def test_authoritative_wish_recall_excludes_cancelled_proposal(tmp_path):
    store = ConversationStore(tmp_path / "recall.db")
    inference = StubInference("I remember you wanted binoculars.")
    session = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store,
        "alice",
        lambda: date(2026, 12, 1),
    )
    session.reply("I want a binoculars for Christmas")
    session.reply("No")
    for item in ("telescope", "wooden train set"):
        session.reply(f"I'd like a {item} for Christmas")
        session.reply("Yes")
    answer = session.reply("Do you remember what I want for Christmas?")
    assert (
        answer
        == "So far, you've got telescope and wooden train set on your Christmas list!"
    )
    assert not inference.calls


def test_all_recall_phrasings_use_active_confirmed_wishes_only(tmp_path):
    store = ConversationStore(tmp_path / "recall-all.db")
    inference = StubInference()
    session = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store,
        "alice",
        lambda: date(2026, 12, 1),
    )
    session.reply("I'd like a telescope for Christmas")
    session.reply("Yes")
    session.reply("I want a chemistry set for Christmas")
    session.reply("Yes")
    expected = "So far, you've got telescope and chemistry set on your Christmas list!"
    questions = (
        "Do you remember what I want for Christmas?",
        "What do I want for Christmas?",
        "What have I asked for this Christmas?",
        "What gifts are on my Christmas list?",
        "Can you remind me what's on my Christmas list?",
    )
    for question in questions:
        assert session.reply(question) == expected
    assert not inference.calls


def test_guardrail_retry_preserves_authoritative_context_and_still_validates(
    tmp_path,
):
    store = ConversationStore(tmp_path / "retry-grounding.db")
    store.initialize()
    conversation_id, _ = store.open_conversation("retry-user", "santa")
    store.append_turn(
        conversation_id,
        0,
        "My favorite color is RETRY_CONFIRMED_MEMORY_SENTINEL.",
        "I'll keep that in mind.",
        [
            {
                "action": "upsert",
                "category": "favorite",
                "key": "color",
                "value": "RETRY_CONFIRMED_MEMORY_SENTINEL",
            },
        ],
    )
    store.append_turn(
        conversation_id,
        2,
        "I want RETRY_ACTIVE_WISH_SENTINEL for Christmas.",
        "Shall I add it?",
        [
            {
                "action": "upsert",
                "category": "holiday_wish",
                "key": "RETRY_ACTIVE_WISH_SENTINEL",
                "value": "RETRY_ACTIVE_WISH_SENTINEL",
                "holiday": "christmas",
                "season_year": 2026,
            },
        ],
    )

    class RetryInference:
        def __init__(self):
            self.calls = []
            self.answers = iter(("shit", "I've removed the piano from your list."))

        def chat(self, messages, options):
            self.calls.append(messages)
            return next(self.answers)

    inference = RetryInference()
    session = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store,
        "retry-user",
        lambda: date(2026, 12, 1),
    )
    answer = session.reply("Tell me a Christmas story")

    assert len(inference.calls) == 2
    for request in inference.calls:
        system = request[0]["content"]
        assert "RETRY_CONFIRMED_MEMORY_SENTINEL" in system
        assert "RETRY_ACTIVE_WISH_SENTINEL" in system
        assert "dialogue alone never changes that status" in system
    assert "previous draft failed" in inference.calls[1][0]["content"]
    assert inference.calls[0][1:] == inference.calls[1][1:]
    assert answer == session._grounding_fallback()
    persisted = store.history_context(conversation_id, 100)
    contents = [message["content"] for message in persisted]
    assert "shit" not in contents
    assert "I've removed the piano from your list." not in contents
    assert answer in contents
    assert [w["value"] for w in store.christmas_wishes(conversation_id, 2026)] == [
        "RETRY_ACTIVE_WISH_SENTINEL"
    ]
    assert len(inference.calls) == 2


def test_user_character_and_ephemeral_context_are_isolated_at_request_boundary(
    tmp_path,
):
    store = ConversationStore(tmp_path / "isolation.db")
    store.initialize()
    inference = StubInference(
        "A cheerful answer.", "Another cheerful answer.", "A third cheerful answer."
    )
    santa = load_character(Path("characters/santa"))
    user_a, _ = store.open_conversation("user-a", "santa")
    store.append_turn(
        user_a,
        0,
        "My private preference is SENTINEL_A_COOKIE.",
        "Understood.",
        [
            {
                "action": "upsert",
                "category": "favorite",
                "key": "cookie",
                "value": "SENTINEL_A_COOKIE",
            }
        ],
    )
    session_a = Conversation(
        santa, inference, store, "user-a", lambda: date(2026, 12, 1)
    )
    session_a.reply("Continue about that preference")
    context_a = str(inference.calls[-1])
    assert "SENTINEL_A_COOKIE" in context_a

    session_b = Conversation(
        santa, inference, store, "user-b", lambda: date(2026, 12, 1)
    )
    session_b.reply("Tell me about the workshop")
    context_b = str(inference.calls[-1])
    assert "SENTINEL_A_COOKIE" not in context_b

    recall_session = Conversation(
        santa,
        StubInference("You mentioned gingerbread cookies earlier."),
        store,
        "user-b",
        lambda: date(2026, 12, 1),
    )
    recall_answer = recall_session.reply("What's my favorite Christmas cookie?")
    assert "gingerbread" not in recall_answer.casefold()

    pip = load_character(Path("characters/test"))
    other_character = Conversation(pip, inference, store, "user-a")
    other_character.reply("How are things?")
    context_other_character = str(inference.calls[-1])
    assert "SENTINEL_A_COOKIE" not in context_other_character
    assert "Character: Pip" in context_other_character

    ephemeral = Conversation(santa, inference)
    ephemeral.reply("Hello")
    ephemeral_context = str(inference.calls[-1])
    assert "SENTINEL_A_COOKIE" not in ephemeral_context
    assert "My private preference" not in ephemeral_context

    second_ephemeral = Conversation(santa, inference)
    second_ephemeral.reply("What were we discussing?")
    second_ephemeral_context = str(inference.calls[-1])
    assert "SENTINEL_A_COOKIE" not in second_ephemeral_context
    assert "Hello" not in second_ephemeral_context
