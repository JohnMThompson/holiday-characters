from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character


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
