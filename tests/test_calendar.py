from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from holiday_characters.calendar import CENTRAL, temporal_context, thanksgiving
from holiday_characters.engine import Conversation, load_character


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 11, 28)),
        (2025, date(2025, 11, 27)),
        (2026, date(2026, 11, 26)),
    ],
)
def test_thanksgiving(year, expected):
    assert thanksgiving(year) == expected


@pytest.mark.parametrize(
    ("instant", "phase", "active"),
    [
        (datetime(2025, 11, 27, 17, 59, tzinfo=CENTRAL), "Off-season", False),
        (datetime(2025, 11, 27, 18, 0, tzinfo=CENTRAL), "Thanksgiving evening", True),
        (datetime(2025, 11, 28, 12, 0, tzinfo=CENTRAL), "Christmas preparations", True),
        (datetime(2025, 11, 30, 12, 0, tzinfo=CENTRAL), "Christmas preparations", True),
        (datetime(2025, 12, 23, 12, tzinfo=CENTRAL), "Christmas preparations", True),
        (datetime(2025, 12, 24, 12, tzinfo=CENTRAL), "Christmas Eve", True),
        (datetime(2025, 12, 25, 12, tzinfo=CENTRAL), "Christmas Day", True),
        (datetime(2025, 12, 26, 12, tzinfo=CENTRAL), "Holiday wind-down", True),
        (datetime(2026, 1, 1, 23, 59, tzinfo=CENTRAL), "Holiday wind-down", True),
        (datetime(2026, 1, 2, 0, 0, tzinfo=CENTRAL), "Off-season", False),
    ],
)
def test_season_boundaries(instant, phase, active):
    context = temporal_context(instant)
    assert context.phase == phase
    assert context.active_communication_season is active


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (5, "overnight"),
        (6, "morning"),
        (11, "morning"),
        (12, "afternoon"),
        (16, "afternoon"),
        (17, "evening"),
        (21, "evening"),
        (22, "overnight"),
    ],
)
def test_daily_boundaries(hour, expected):
    assert (
        temporal_context(datetime(2025, 12, 20, hour, tzinfo=CENTRAL)).time_of_day
        == expected
    )


def test_central_conversion_across_daylight_saving_time():
    before = temporal_context(datetime(2025, 7, 1, 17, tzinfo=timezone.utc))
    after = temporal_context(datetime(2025, 1, 1, 17, tzinfo=timezone.utc))
    assert before.local_datetime.hour == 12
    assert after.local_datetime.hour == 11


def test_christmas_eve_overrides_daily_activity_without_departure_time():
    context = temporal_context(datetime(2025, 12, 24, 2, tzinfo=CENTRAL))
    assert "Final preparations" in context.activities
    assert "exact departure time" in context.activities


def test_temporal_context_refreshes_each_turn_and_is_santa_only():
    class Capture:
        def __init__(self):
            self.systems = []

        def chat(self, messages, options):
            self.systems.append(messages[0]["content"])
            return "Hello!"

    moments = iter(
        [
            datetime(2025, 12, 24, 23, 59, tzinfo=CENTRAL),
            datetime(2025, 12, 25, 0, 1, tzinfo=CENTRAL),
        ]
    )
    inference = Capture()
    santa = Conversation(
        load_character(Path("characters/santa")),
        inference,
        clock_provider=lambda: next(moments),
    )
    santa.reply("Hi")
    santa.reply("Again")
    assert "phase: Christmas Eve" in inference.systems[0]
    assert "phase: Christmas Day" in inference.systems[1]

    pip_inference = Capture()
    pip = Conversation(load_character(Path("characters/test")), pip_inference)
    pip.reply("Hi")
    assert "TEMPORAL CONTEXT" not in pip_inference.systems[0]


def test_default_clock_provider_uses_current_time(monkeypatch):
    class Capture:
        def chat(self, messages, options):
            self.system = messages[0]["content"]
            return "Hello!"

    current = datetime(2025, 11, 27, 18, 30, tzinfo=CENTRAL)
    monkeypatch.setattr(
        "holiday_characters.engine.datetime",
        type(
            "FixedDateTime",
            (),
            {"now": classmethod(lambda cls, tz=None: current.astimezone(tz))},
        ),
    )
    inference = Capture()
    conversation = Conversation(load_character(Path("characters/santa")), inference)
    conversation.reply("Hi")
    assert "time: evening" in inference.system
    assert "phase: Thanksgiving evening" in inference.system
