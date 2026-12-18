import json
from datetime import datetime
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
        assert asset.name.startswith(f"{scene['number']} ")
        assert asset not in assets
        data = asset.read_bytes()
        assert data[:4] == b"RIFF"
        assert data[8:12] == b"WEBP"
        assert int.from_bytes(data[4:8], "little") == len(data) - 8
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
