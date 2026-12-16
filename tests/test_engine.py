from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from holiday_characters.emoji_filter import SANTA_EMOJI_ALLOWLIST
from holiday_characters.engine import (
    SANTA_SMS_REMINDER,
    Conversation,
    build_system_prompt,
    load_character,
)
from holiday_characters.santa_output import strip_leading_santa_stage_direction
from holiday_characters.storage import ConversationStore
from holiday_characters.validation import contains_prohibited_language, normalize_text


class FakeInference:
    def chat(self, messages, options):
        self.messages = messages
        self.options = options
        return "Hello!"


def test_context_and_isolation():
    character = load_character(Path("characters/test"))
    client = FakeInference()
    session = Conversation(character, client)
    assert session.reply("Hi") == "Hello!"
    session.reply("Again")
    assert [m["role"] for m in client.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert "blue toolbox" in client.messages[0]["content"]
    assert client.options["num_ctx"] == 4096
    assert Conversation(character, client).history == []


def test_failed_turn():
    class Broken:
        def chat(self, messages, options):
            raise RuntimeError("offline")

    session = Conversation(load_character(Path("characters/test")), Broken())
    with pytest.raises(RuntimeError):
        session.reply("Hi")
    assert session.history == []


def test_history_bound():
    session = Conversation(load_character(Path("characters/test")), FakeInference())
    for _ in range(10):
        session.reply("Hi")
    assert len(session.history) == 12


def test_legacy_character_keeps_optional_files_empty():
    character = load_character(Path("characters/test"))
    assert character.name == "Pip"
    assert character.lore == character.examples == character.guardrails == ""


def test_santa_configuration_and_system_prompt_sections():
    character = load_character(Path("characters/santa"))
    assert character.options == {
        "temperature": 0.7,
        "top_p": 0.9,
        "num_ctx": 4096,
        "num_predict": 128,
    }
    system = __import__(
        "holiday_characters.engine", fromlist=["build_system_prompt"]
    ).build_system_prompt(character)
    for expected in (
        "Mrs. Claus",
        "Claus Home",
        "The Workshop",
        "The Reindeer Stable",
        "The Post Office",
        "Bernard",
        "Pip",
        "family-friendly",
        "Behavioral examples",
        "Application safety boundaries",
    ):
        assert expected in system


def test_santa_runtime_uses_compact_shared_canon_without_legacy_snapshot():
    santa = load_character(Path("characters/santa"))
    system = __import__(
        "holiday_characters.engine", fromlist=["build_system_prompt"]
    ).build_system_prompt(santa)

    for name in (
        "Dasher",
        "Dancer",
        "Prancer",
        "Vixen",
        "Comet",
        "Cupid",
        "Donner",
        "Blitzen",
        "Rudolph",
        "Bernard",
        "Pip",
    ):
        assert name in system
    assert "head elf" in system.casefold()
    assert "postmaster" in system.casefold()
    assert "Workshop elves" in system
    assert "late November" not in system
    assert "Rudolph is healthy" not in system
    assert "No special visitors are currently scheduled" not in system
    assert "Yukon Cornelius" not in system
    assert "Buddy the Elf" not in system
    assert len(santa.lore) < 2500


def test_santa_personality_prompt_preserves_the_approved_conversational_direction():
    santa = load_character(Path("characters/santa"))
    system = build_system_prompt(santa)

    for direction in (
        "a jolly old elf",
        "Adults are your peers",
        "Use a natural “Ho ho ho!” only when genuinely amused",
        "splendid flying reindeer",
        "leave a little mystery",
        "craftsmanship",
        "Vary openings and endings",
        "Never claim supernatural access to the correspondent",
        "Meet sadness with compassion",
        "no Markdown, stage directions or roleplay narration",
        "Plain text is the default",
        "about one message in five",
        "If unsure, leave the emoji out",
        "Keep participant memories distinct",
        "A simple question needs one compact answer",
        "For a playful hypothetical",
        "After answering, stop",
        "Keep one paragraph",
        "If a detail is absent, say you don't know and stop there",
        "When one adds meaning, use a single Santa-approved emoji",
        "simulated Santa",
    ):
        assert direction in system
    assert "Ho ho ho!" in santa.persona
    assert "Santa-approved emoji" in santa.persona
    assert len(SANTA_EMOJI_ALLOWLIST) == 23

    assert santa.options["temperature"] == 0.7
    assert santa.options["top_p"] == 0.9
    assert santa.options["num_ctx"] == 4096
    assert santa.options["num_predict"] == 128


def test_santa_runtime_examples_teach_style_without_copying_acceptance_prompts():
    import yaml

    santa = load_character(Path("characters/santa"))
    scenarios = yaml.safe_load(
        Path("evaluations/v0.4.1-personality.yaml").read_text(encoding="utf-8")
    )["scenarios"]
    example_text = santa.examples.casefold()
    prompts = [prompt for scenario in scenarios for prompt in scenario["turns"]]

    assert all(prompt.casefold() not in example_text for prompt in prompts)
    assert "wooden bowl" not in example_text
    assert "first long ride" not in example_text
    assert "do you remember what kind of music" not in example_text


def test_santa_b2_reminder_is_transient_trusted_and_not_persisted(tmp_path):
    class RecordingInference:
        def __init__(self):
            self.calls = []

        def chat(self, messages, options):
            self.calls.append((messages, options))
            return "The snow whispered softly beneath my boots."

    santa = load_character(Path("characters/santa"))
    inference = RecordingInference()
    store = ConversationStore(tmp_path / "b2-reminder.db")
    conversation = Conversation(santa, inference, store, "b2-user")
    user_text = "What did the snow sound like under your boots?"

    assert conversation.reply(user_text) == (
        "The snow whispered softly beneath my boots."
    )

    messages, options = inference.calls[0]
    assert messages[-2:] == [
        {"role": "system", "content": SANTA_SMS_REMINDER},
        {"role": "user", "content": user_text},
    ]
    assert messages[0]["role"] == "system"
    assert SANTA_SMS_REMINDER not in messages[0]["content"]
    assert santa.persona in messages[0]["content"]
    assert santa.examples in messages[0]["content"]
    assert options == santa.options
    assert conversation.history == [
        {"role": "user", "content": user_text},
        {
            "role": "assistant",
            "content": "The snow whispered softly beneath my boots.",
        },
    ]
    with store.connect() as db:
        persisted = [row[0] for row in db.execute("SELECT content FROM messages")]
    assert SANTA_SMS_REMINDER not in persisted
    assert user_text in persisted


def test_santa_b2_reminder_is_reapplied_to_guardrail_retry():
    class RetryingInference:
        def __init__(self):
            self.answers = iter(("That is shit.", "Goodness gracious, quite a day!"))
            self.calls = []

        def chat(self, messages, options):
            self.calls.append(messages)
            return next(self.answers)

    inference = RetryingInference()
    conversation = Conversation(load_character(Path("characters/santa")), inference)
    user_text = "  How is the workshop today?  "

    assert conversation.reply(user_text) == "Goodness gracious, quite a day!"

    assert len(inference.calls) == 2
    for messages in inference.calls:
        assert messages[-2:] == [
            {"role": "system", "content": SANTA_SMS_REMINDER},
            {"role": "user", "content": user_text.strip()},
        ]
    assert "previous draft failed" in inference.calls[1][0]["content"]
    assert SANTA_SMS_REMINDER not in str(conversation.history)


def test_b2_reminder_does_not_apply_to_other_characters():
    inference = FakeInference()
    pip = load_character(Path("characters/test"))
    conversation = Conversation(pip, inference)

    assert conversation.reply("Hello, Pip!") == "Hello!"

    assert [message["role"] for message in inference.messages] == ["system", "user"]
    assert SANTA_SMS_REMINDER not in str(inference.messages)
    assert SANTA_SMS_REMINDER not in inference.messages[0]["content"]


def test_b2_reminder_does_not_enter_deterministic_christmas_operations(tmp_path):
    class NoInference:
        def __init__(self):
            self.calls = []

        def chat(self, messages, options):
            self.calls.append(messages)
            raise AssertionError("Deterministic list operation must not infer")

    inference = NoInference()
    store = ConversationStore(tmp_path / "deterministic-b2.db")
    conversation = Conversation(
        load_character(Path("characters/santa")),
        inference,
        store,
        "deterministic-user",
        lambda: date(2026, 12, 7),
    )

    answer = conversation.reply("I want a telescope for Christmas")

    assert "Shall I add" in answer
    assert inference.calls == []
    assert SANTA_SMS_REMINDER not in str(conversation.history)


def test_santa_emoji_filter_applies_before_history_and_database_persistence(tmp_path):
    class EmojiInference:
        def chat(self, messages, options):
            return "(A gentle chuckle) Merry 你好, friend! 🦌💀🎅"

    store = ConversationStore(tmp_path / "emoji.db")
    conversation = Conversation(
        load_character(Path("characters/santa")),
        EmojiInference(),
        store=store,
        user_id="alice",
    )

    answer, telemetry = conversation.reply_with_metadata("How's the North Pole?")

    assert answer == "Merry 你好, friend! 🦌🎅"
    assert conversation.history[-1]["content"] == answer
    assert telemetry["emoji_sequences_removed"] == 1
    assert telemetry["stage_directions_removed"] == 1
    with store.connect() as db:
        stored_answer = db.execute(
            "SELECT content FROM messages WHERE role='assistant'"
        ).fetchone()[0]
    assert stored_answer == answer


def test_santa_emoji_only_reply_uses_a_nonempty_safe_fallback():
    class EmojiInference:
        def chat(self, messages, options):
            return "💀"

    conversation = Conversation(
        load_character(Path("characters/santa")), EmojiInference()
    )
    answer, telemetry = conversation.reply_with_metadata("Say something kind")

    assert answer == conversation.character.fallback
    assert conversation.history[-1]["content"] == answer
    assert telemetry["fallback_used"] is True
    assert telemetry["emoji_sequences_removed"] == 1


def test_santa_emoji_only_configured_fallback_uses_fixed_safe_text():
    class EmojiInference:
        def chat(self, messages, options):
            return "💀"

    santa = replace(load_character(Path("characters/santa")), fallback="💀")
    answer = Conversation(santa, EmojiInference()).reply("Say something kind")

    assert answer == "Goodness gracious! Let me say that another way."


def test_santa_approved_emoji_only_reply_uses_safe_fallback():
    class EmojiInference:
        def chat(self, messages, options):
            return "🎅"

    conversation = Conversation(
        load_character(Path("characters/santa")), EmojiInference()
    )
    answer = conversation.reply("Say something kind")

    assert answer == conversation.character.fallback


def test_stage_direction_cleanup_is_limited_to_clear_leading_cues():
    assert strip_leading_santa_stage_direction(
        "(A pause, a gentle sigh) I do remember."
    ) == ("I do remember.", 1)
    assert strip_leading_santa_stage_direction(
        "I made a bowl (a small one) for Mrs. Claus."
    ) == ("I made a bowl (a small one) for Mrs. Claus.", 0)
    assert strip_leading_santa_stage_direction(
        "(A note about the bowl's grain) I made one too."
    ) == ("(A note about the bowl's grain) I made one too.", 0)


def test_emoji_filter_is_character_specific():
    class EmojiInference:
        def chat(self, messages, options):
            return "Hello 💀"

    pip = load_character(Path("characters/test"))
    conversation = Conversation(pip, EmojiInference())

    assert conversation.reply("Hello") == "Hello 💀"


def test_north_pole_canon_is_not_injected_into_other_characters():
    pip = load_character(Path("characters/test"))
    system = __import__(
        "holiday_characters.engine", fromlist=["build_system_prompt"]
    ).build_system_prompt(pip)
    assert "blue toolbox" in system
    assert "The Claus Home" not in system
    assert "Rudolph" not in system
    assert "Bernard" not in system


def test_private_conversation_detail_does_not_enter_shared_world_context():
    santa = load_character(Path("characters/santa"))
    client = FakeInference()
    private_detail = "private-marker-cedar-cabin-742"
    Conversation(santa, client).reply(f"My private note is {private_detail}")
    shared_context = client.messages[0]["content"]
    assert private_detail not in shared_context
    assert private_detail not in santa.lore
    assert private_detail not in santa.world


def test_lexical_validation_normalizes_unicode_and_avoids_substrings():
    assert contains_prohibited_language("That was f\u0075cking rude")
    assert normalize_text("ＣＵＮＴ") == "cunt"
    assert not contains_prohibited_language("The assistant is helpful and classy.")


def test_successful_regeneration_and_rejected_attempts_not_in_history():
    class Retrying:
        def __init__(self):
            self.outputs = iter(
                ["That is shit.", "Good gravy! Let's keep it cheerful."]
            )
            self.calls = []

        def chat(self, messages, options):
            self.calls.append(messages)
            return next(self.outputs)

    inference = Retrying()
    conversation = Conversation(load_character(Path("characters/santa")), inference)
    assert conversation.reply("Hello") == "Good gravy! Let's keep it cheerful."
    assert len(inference.calls) == 2
    assert all("shit" not in str(messages) for messages in inference.calls[1][:-1])
    assert conversation.history == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Good gravy! Let's keep it cheerful."},
    ]


def test_safe_fallback_after_repeated_invalid_output():
    class InvalidTwice:
        def chat(self, messages, options):
            return "fuck"

    conversation = Conversation(
        load_character(Path("characters/santa")), InvalidTwice()
    )
    response = conversation.reply("Say something")
    assert response == conversation.character.fallback
    assert "fuck" not in str(conversation.history)


def test_conversation_memory_and_session_isolation_remain_intact():
    character = load_character(Path("characters/test"))
    first_client = FakeInference()
    first = Conversation(character, first_client)
    first.reply("First")
    first.reply("Second")
    assert first_client.messages[1:3] == [
        {"role": "user", "content": "First"},
        {"role": "assistant", "content": "Hello!"},
    ]
    assert Conversation(character, FakeInference()).history == []
