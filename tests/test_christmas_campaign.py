import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CAMPAIGN = (
    Path(__file__).resolve().parents[1]
    / "characters"
    / "santa"
    / "campaigns"
    / "days-before-christmas-2026"
)


def test_days_before_christmas_package():
    manifest = json.loads((CAMPAIGN / "campaign.json").read_text(encoding="utf-8"))
    assert manifest["id"] == CAMPAIGN.name
    assert manifest["character"] == "santa"
    assert manifest["timezone"] == "America/Chicago"
    timezone = ZoneInfo(manifest["timezone"])
    scenes = manifest["scenes"]
    assert [scene["number"] for scene in scenes] == list(range(1, 10))
    assert len({scene["id"] for scene in scenes}) == len(scenes)

    previous_end = None
    assets = set()
    days = []
    for scene in scenes:
        assert scene["message"].strip()
        window = scene["send_window"]
        start = datetime.fromisoformat(window["start"])
        end = datetime.fromisoformat(window["end"])
        assert start.tzinfo is end.tzinfo is None
        start = start.replace(tzinfo=timezone)
        end = end.replace(tzinfo=timezone)
        assert start < end
        assert start.date() == end.date()
        assert previous_end is None or previous_end <= start
        previous_end = end
        days.append(start.date().isoformat())

        if scene["number"] in {1, 8}:
            assert scene["channel"] == "sms"
            assert "image" not in scene
            continue

        assert scene["channel"] == "mms"
        asset = CAMPAIGN / scene["image"]
        assert asset.parent == CAMPAIGN / "images"
        assert asset.name == f"scene-{scene['number']:02}.jpg"
        assert asset not in assets
        data = asset.read_bytes()
        assert data.startswith(b"\xff\xd8\xff")
        assert data.endswith(b"\xff\xd9")
        assets.add(asset)

    assert days == [
        "2026-12-20",
        "2026-12-21",
        "2026-12-22",
        "2026-12-23",
        "2026-12-24",
        "2026-12-24",
        "2026-12-24",
        "2026-12-24",
        "2026-12-25",
    ]
    assert assets == set((CAMPAIGN / "images").iterdir())


def test_preview_selects_each_window_and_resolves_mms_attachments():
    from holiday_characters.campaign import preview

    manifest = json.loads((CAMPAIGN / "campaign.json").read_text(encoding="utf-8"))
    for scene in manifest["scenes"]:
        instant = datetime.fromisoformat(scene["send_window"]["start"]).replace(
            tzinfo=ZoneInfo(manifest["timezone"])
        )
        output = preview(instant)
        assert f"Scene {scene['number']}: {scene['id']}" in output
        assert f"Channel: {scene['channel'].upper()}" in output
        assert scene["message"] in output
        if scene["number"] in {1, 8}:
            assert "Attachment:" not in output
        else:
            assert str(CAMPAIGN / scene["image"]) in output
            assert (CAMPAIGN / scene["image"]).is_file()


def test_preview_converts_utc_and_observes_exclusive_window_end():
    from holiday_characters.campaign import preview

    output = preview(datetime.fromisoformat("2026-12-25T01:30:00+00:00"))
    assert "Scene 7: from-santas-seat" in output
    assert str(CAMPAIGN / "images/scene-07.jpg") in output

    end = datetime.fromisoformat("2026-12-24T21:00:00-06:00")
    assert "No scene due" in preview(end)
    assert "Scene 7:" in preview(end - timedelta(minutes=1))


def test_preview_reports_gap_and_rejects_naive_timestamp():
    import pytest

    from holiday_characters.campaign import preview

    gap = datetime.fromisoformat("2026-12-24T21:15:00-06:00")
    assert "No scene due" in preview(gap)
    with pytest.raises(ValueError, match="explicit UTC offset"):
        preview(datetime.fromisoformat("2026-12-24T19:30:00"))
