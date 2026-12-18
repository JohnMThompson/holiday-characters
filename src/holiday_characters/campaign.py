"""Offline dry-run preview for the authored Christmas campaign."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

CAMPAIGN = (
    Path("characters").resolve() / "santa" / "campaigns" / "days-before-christmas-2026"
)


def campaign_path() -> Path:
    """Resolve the merged campaign directory from the repository working root."""
    return CAMPAIGN


def preview(at: datetime, campaign_dir: Path | None = None) -> str:
    """Render the scene due at an aware instant, or a no-scene message."""
    campaign_dir = campaign_dir or campaign_path()
    manifest = json.loads((campaign_dir / "campaign.json").read_text(encoding="utf-8"))
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamp must include an explicit UTC offset (ISO 8601)")

    local_at = at.astimezone(ZoneInfo(manifest["timezone"]))
    for scene in manifest["scenes"]:
        window = scene["send_window"]
        start = datetime.fromisoformat(window["start"]).replace(
            tzinfo=ZoneInfo(manifest["timezone"])
        )
        end = datetime.fromisoformat(window["end"]).replace(
            tzinfo=ZoneInfo(manifest["timezone"])
        )
        if start <= local_at < end:
            lines = [
                f"Scene {scene['number']}: {scene['id']}",
                f"Channel: {scene['channel'].upper()}",
                f"Message: {scene['message']}",
            ]
            if scene["channel"] == "mms":
                lines.append(f"Attachment: {campaign_dir / scene['image']}")
            return "\n".join(lines)
    return f"No scene due at {local_at.isoformat()} ({manifest['timezone']})."


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preview the offline Christmas campaign."
    )
    parser.add_argument(
        "--at", required=True, help="ISO 8601 timestamp with UTC offset"
    )
    args = parser.parse_args()
    try:
        at = datetime.fromisoformat(args.at)
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("timestamp must include an explicit UTC offset (ISO 8601)")
        print(preview(at))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
