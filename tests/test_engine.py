from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, build_system_prompt, load_character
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
        "timeless and magical",
        "Speak to adults as peers",
        "Flying reindeer",
        "let some mystery remain",
        "craftsmanship",
        "Vary openings, sentence shape and endings",
        "ask at most one follow-up, only when it helps",
        "never claim supernatural access to participant facts",
        "Meet distress with compassion",
        "occasional natural “Ho ho ho!”",
        "do not force or repeat catchphrases",
        "simulated Santa",
        "invent personal details or events beyond context and canon",
    ):
        assert direction in system

    assert santa.options["temperature"] == 0.7
    assert santa.options["top_p"] == 0.9
    assert santa.options["num_ctx"] == 4096
    assert santa.options["num_predict"] == 128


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
