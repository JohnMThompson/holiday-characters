"""At-most-once delivery of the authored Christmas campaign."""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Response

from holiday_characters.campaign import campaign_path
from holiday_characters.sms import (
    SMSConfig,
    SMSProviderError,
    is_canonical_e164,
    send_campaign_message,
)
from holiday_characters.storage import ConversationStore, StorageError

CAMPAIGN_DIR = campaign_path()


def campaign_media(image_name: str, *, head: bool = False):
    """Serve only approved JPEG assets with the correct MIME type."""
    if (
        Path(image_name).name != image_name
        or not image_name.startswith("scene-")
        or not image_name.endswith(".jpg")
    ):
        raise HTTPException(status_code=404)
    image = CAMPAIGN_DIR / "images" / image_name
    if not image.is_file():
        raise HTTPException(status_code=404)
    size = image.stat().st_size
    return Response(
        content=b"" if head else image.read_bytes(),
        media_type="image/jpeg",
        headers={"Content-Length": str(size)},
    )


def due_scene(
    at: datetime, campaign_dir: Path | None = None
) -> tuple[dict | None, dict]:
    campaign_dir = campaign_dir or campaign_path()
    manifest = json.loads((campaign_dir / "campaign.json").read_text(encoding="utf-8"))
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamp must include an explicit UTC offset")
    zone = ZoneInfo(manifest["timezone"])
    local_at = at.astimezone(zone)
    for scene in manifest["scenes"]:
        start = datetime.fromisoformat(scene["send_window"]["start"]).replace(
            tzinfo=zone
        )
        end = datetime.fromisoformat(scene["send_window"]["end"]).replace(tzinfo=zone)
        if start <= local_at < end:
            return scene, manifest
    return None, manifest


def deliver_tick(
    at: datetime,
    *,
    store: ConversationStore,
    recipients: tuple[str, ...],
    enabled: bool,
    media_origin: str,
    sender=send_campaign_message,
    campaign_dir: Path | None = None,
) -> dict[str, int]:
    """Deliver the currently due scene to explicitly authorized enrolled recipients."""
    if not enabled:
        return {"sent": 0, "skipped": 0, "uncertain": 0}
    if not recipients or not media_origin.startswith("https://"):
        raise ValueError("campaign recipients and an HTTPS media origin are required")
    if any(not is_canonical_e164(phone) for phone in recipients) or len(
        set(recipients)
    ) != len(recipients):
        raise ValueError("campaign recipients must be unique canonical E.164 numbers")
    sms_config = SMSConfig.from_env()
    if not sms_config.enabled:
        raise ValueError("SMS_ENABLED must be true before campaign delivery can run")
    scene, manifest = due_scene(at, campaign_dir)
    if scene is None:
        return {"sent": 0, "skipped": 0, "uncertain": 0}
    config = sms_config
    counts = {"sent": 0, "skipped": 0, "uncertain": 0}
    media_url = None
    if scene["channel"] == "mms":
        media_url = (
            media_origin.rstrip("/")
            + "/campaign-media/"
            + quote(Path(scene["image"]).name)
        )
    for phone in recipients:
        if not store.sms_is_eligible(phone, recipients):
            # Claim skipped entries to make a scene tick idempotent for opted-out users.
            if store.claim_campaign_delivery(manifest["id"], scene["id"], phone):
                store.update_campaign_delivery(
                    manifest["id"], scene["id"], phone, "skipped"
                )
            counts["skipped"] += 1
            continue
        if not store.claim_campaign_delivery(manifest["id"], scene["id"], phone):
            counts["skipped"] += 1
            continue
        # Consent can change between the initial check and the durable claim.
        if not store.sms_is_eligible(phone, recipients):
            store.update_campaign_delivery(
                manifest["id"], scene["id"], phone, "skipped"
            )
            counts["skipped"] += 1
            continue
        try:
            result = sender(phone, scene["message"], media_url=media_url, config=config)
        except SMSProviderError:
            store.update_campaign_delivery(
                manifest["id"], scene["id"], phone, "uncertain"
            )
            counts["uncertain"] += 1
            continue
        except Exception:  # noqa: BLE001 - any transport exception may follow acceptance
            store.update_campaign_delivery(
                manifest["id"], scene["id"], phone, "uncertain"
            )
            counts["uncertain"] += 1
            continue
        store.update_campaign_delivery(
            manifest["id"],
            scene["id"],
            phone,
            "submitted",
            result.get("message_id"),
            result.get("status"),
        )
        counts["sent"] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run one scheduled campaign delivery tick."
    )
    parser.add_argument("--at", help="ISO 8601 instant (defaults to current time)")
    args = parser.parse_args()
    enabled = os.getenv("CHRISTMAS_CAMPAIGN_ENABLED", "false").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    try:
        recipients = tuple(
            value.strip()
            for value in os.getenv("CHRISTMAS_CAMPAIGN_RECIPIENTS", "").split(",")
            if value.strip()
        )
        instant = (
            datetime.fromisoformat(args.at) if args.at else datetime.now().astimezone()
        )
        db_path = os.getenv(
            "DATABASE_PATH", str(Path.home() / ".holiday-characters/characters.db")
        )
        outcome = deliver_tick(
            instant,
            store=ConversationStore(db_path),
            recipients=recipients,
            enabled=enabled,
            media_origin=os.getenv("CHRISTMAS_CAMPAIGN_MEDIA_ORIGIN", ""),
        )
    except (
        OSError,
        ValueError,
        RuntimeError,
        StorageError,
        json.JSONDecodeError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(json.dumps(outcome, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
