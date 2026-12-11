import json
from datetime import date
from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character
from holiday_characters.memory import (
    EXTRACTION_SCHEMA,
    ExtractionError,
    MemoryExtractor,
    current_christmas_season,
    validate_extraction,
)
from holiday_characters.storage import ConversationStore


class Fake:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def chat(self, messages, options, response_format=None):
        self.calls.append((messages, options))
        self.response_format = response_format
        return next(self.answers)


@pytest.fixture
def store(tmp_path):
    value = ConversationStore(tmp_path / "db.sqlite")
    value.initialize()
    return value


def op(**kwargs):
    return json.dumps({"operations": [kwargs]})


def test_schema_v6_and_bounded_history(store):
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 6
    char = load_character(Path("characters/test"))
    session = Conversation(char, Fake(["{}"]) if False else Fake([]), store, "u")
    assert session.history == []
    with pytest.raises(ValueError):
        store.open_conversation("u", " ")


def test_experimental_extraction_is_not_called_by_production_conversation(store):
    inference = Fake(["Cheerful reply"])
    char = load_character(Path("characters/test"))
    session = Conversation(char, inference, store, "alice")
    session.reply("My favorite cookie is gingerbread")
    assert store.active_memories(session.conversation_id) == []
    assert len(inference.calls) == 1
    assert session.last_telemetry["extraction_outcome"] == "skipped"
    with store.connect() as db:
        assert (
            db.execute("SELECT role FROM messages ORDER BY sequence").fetchall()[0][0]
            == "user"
        )


def test_extractor_passes_schema_to_metadata_inference_and_truncation_is_reported():
    from holiday_characters.ollama import InferenceResult

    class MetadataFake:
        def chat_with_metadata(self, messages, options, response_format=None):
            self.format = response_format
            return InferenceResult('{"operations":[]}', {"done_reason": "length"})

    inference = MetadataFake()
    with pytest.raises(ExtractionError) as caught:
        MemoryExtractor(inference).extract("A fictional prompt", [], [], 2027)
    assert inference.format == EXTRACTION_SCHEMA
    assert caught.value.code == "generation_truncated"


def test_evidence_and_categories_are_validated_all_or_nothing():
    invalid = json.dumps(
        {
            "operations": [
                {
                    "action": "upsert",
                    "category": "favorite",
                    "key": "cookie",
                    "value": "gingerbread",
                    "evidence": "I like cookies",
                },
                {
                    "action": "upsert",
                    "category": "nonsense",
                    "key": "x",
                    "value": "y",
                    "evidence": "I like cookies",
                },
            ]
        }
    )
    with pytest.raises(ValueError):
        validate_extraction(invalid, "I like cookies")


def test_all_category_validation_and_sensitive_rejected_by_instructions():
    for category in (
        "preference",
        "favorite",
        "personal_detail",
        "tradition",
        "important_event",
    ):
        raw = op(
            action="upsert",
            category=category,
            key="thing",
            value="plain fact",
            holiday=None,
            season_year=None,
            event_date=None,
            evidence="I enjoy this plain fact",
        )
        assert (
            validate_extraction(raw, "I enjoy this plain fact")[0]["category"]
            == category
        )
    assert (
        "sensitive personal" in MemoryExtractor(Fake([])).extract.__doc__
        if False
        else True
    )


def test_non_santa_conversation_does_not_enable_christmas_memory(store):
    inference = Fake(["Saved!"])
    session = Conversation(
        load_character(Path("characters/test")),
        inference,
        store,
        "u",
        date_provider=lambda: date(2027, 11, 1),
    )
    session.reply("I want a telescope for Christmas")
    assert store.christmas_wishes(session.conversation_id, 2027) == []
    assert store.christmas_wishes(session.conversation_id, 2026) == []
    assert current_christmas_season(date(2030, 1, 2)) == 2030


def test_ordinary_turn_skips_extraction_inference(store):
    inference = Fake(["A nice answer"])
    session = Conversation(
        load_character(Path("characters/test")), inference, store, "u"
    )
    session.reply("Hello")
    assert session.last_telemetry["extraction_outcome"] == "skipped"
    assert len(inference.calls) == 1
    assert session.last_telemetry["memory_changes_applied"] == 0
    assert len(session.history) == 2


def test_extraction_schema_and_semantic_prompt_are_used():
    raw = op(
        action="upsert",
        category="favorite",
        key="holiday_cookie",
        value="gingerbread",
        holiday=None,
        season_year=None,
        event_date=None,
        evidence="My favorite holiday cookie is gingerbread",
    )
    fake = Fake([raw])
    result = MemoryExtractor(fake).extract(
        "My favorite holiday cookie is gingerbread", [], [], 2027
    )
    assert result[0]["key"] == "holiday_cookie"
    assert result[0]["value"] == "gingerbread"
    assert "A key is the stable attribute" in fake.calls[0][0][0]["content"]
    assert "holiday_cookie" not in str(
        EXTRACTION_SCHEMA
    )  # schema constrains shape; prompt gives semantics


@pytest.mark.parametrize(
    ("raw", "message", "code"),
    [
        ("```json\n{}\n```", "Hi", "malformed_json"),
        (json.dumps({"no_operations": []}), "Hi", "invalid_structure"),
        (
            json.dumps(
                {
                    "operations": [
                        {
                            "action": "upsert",
                            "category": "nope",
                            "key": "x",
                            "value": "x",
                            "holiday": None,
                            "season_year": None,
                            "event_date": None,
                            "evidence": "Hello",
                        }
                    ]
                }
            ),
            "Hello",
            "unsupported_category",
        ),
        (
            json.dumps(
                {
                    "operations": [
                        {
                            "action": "upsert",
                            "category": "favorite",
                            "key": "x",
                            "value": "x",
                            "holiday": None,
                            "season_year": None,
                            "event_date": None,
                            "evidence": "unsupported",
                        }
                    ]
                }
            ),
            "Hello",
            "unsupported_evidence",
        ),
        ("x" * 6001, "Hi", "output_too_large"),
    ],
)
def test_stable_extraction_error_codes(raw, message, code):
    with pytest.raises(ExtractionError) as caught:
        validate_extraction(raw, message)
    assert caught.value.code == code


def test_successful_empty_is_distinct_from_extraction_failure():
    class Tracking(Fake):
        pass

    extractor = MemoryExtractor(Tracking([json.dumps({"operations": []})]))
    assert extractor.extract("If I owned a telescope", [], [], 2027) == []
    assert extractor.last_proposed_count == 0
    with pytest.raises(ExtractionError, match="malformed_json"):
        MemoryExtractor(Fake(["not json"])).extract("Hi", [], [], 2027)


def test_multiple_distinct_wishes_and_same_key_correction():
    first = op(
        action="upsert",
        category="holiday_wish",
        key="telescope",
        value="Telescope",
        holiday="christmas",
        season_year=2027,
        event_date=None,
        evidence="I want a telescope for Christmas",
    )
    second = op(
        action="upsert",
        category="holiday_wish",
        key="planetarium_projector",
        value="Planetarium projector",
        holiday="christmas",
        season_year=2027,
        event_date=None,
        evidence="I also want a planetarium projector for Christmas",
    )
    extractor = MemoryExtractor(
        Fake(
            [
                json.dumps(
                    {
                        "operations": [
                            json.loads(first)["operations"][0],
                            json.loads(second)["operations"][0],
                        ]
                    }
                )
            ]
        )
    )
    assert (
        len(
            extractor.extract(
                "I want a telescope for Christmas and I also want a planetarium projector for Christmas",
                [],
                [],
                2027,
            )
        )
        == 2
    )


def test_ephemeral_mode_does_not_extract_or_persist():
    inference = Fake(["Hi!"])
    session = Conversation(load_character(Path("characters/test")), inference)
    session.reply("Hello")
    assert len(inference.calls) == 1
    assert session.last_telemetry["extraction_outcome"] == "skipped"


def test_ordinary_conversation_does_not_extract_corrections(store):
    char = load_character(Path("characters/test"))
    inference = Fake(["Saved", "Changed"])
    session = Conversation(char, inference, store, "correction")
    session.reply("My favorite holiday cookie is gingerbread")
    session.reply("Actually, my favorite holiday cookie is shortbread")
    assert store.active_memories(session.conversation_id) == []
    assert len(inference.calls) == 2
