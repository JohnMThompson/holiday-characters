import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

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
    assert [scene["number"] for scene in scenes] == list(range(1, 14))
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
        "2026-12-26",
        "2026-12-26",
        "2026-12-27",
        "2026-12-28",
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

    from holiday_characters.campaign import preview

    gap = datetime.fromisoformat("2026-12-24T21:15:00-06:00")
    assert "No scene due" in preview(gap)
    with pytest.raises(ValueError, match="explicit UTC offset"):
        preview(datetime.fromisoformat("2026-12-24T19:30:00"))


def test_campaign_delivery_sms_mms_optout_duplicates_restart_and_uncertain(
    tmp_path, monkeypatch
):
    from holiday_characters.campaign_delivery import deliver_tick
    from holiday_characters.storage import ConversationStore

    database = tmp_path / "campaign.db"
    store = ConversationStore(database)
    store.initialize()
    with store.connect() as db:
        now = store._timestamp()
        for phone, state in (("+15550000001", "active"), ("+15550000002", "revoked")):
            db.execute(
                "INSERT INTO sms_consent(phone,state,updated_at) VALUES(?,?,?)",
                (phone, state, now),
            )

    from holiday_characters.sms import SMSConfig

    monkeypatch.setattr(
        "holiday_characters.campaign_delivery.SMSConfig.from_env",
        lambda: SMSConfig(enabled=True),
    )
    sent = []

    def fake_provider(to, body, *, media_url, config):
        sent.append((to, body, media_url))
        return {"message_id": "SM123", "status": "queued"}

    def instant(scene_number):
        manifest = json.loads((CAMPAIGN / "campaign.json").read_text())
        window = manifest["scenes"][scene_number - 1]["send_window"]
        return datetime.fromisoformat(window["start"]).replace(
            tzinfo=ZoneInfo(manifest["timezone"])
        )

    recipients = ("+15550000001", "+15550000002")
    result = deliver_tick(
        instant(1),
        store=store,
        recipients=recipients,
        enabled=True,
        media_origin="https://media.example.test",
        sender=fake_provider,
    )
    assert result == {"sent": 1, "skipped": 1, "uncertain": 0}
    assert sent[0][2] is None
    assert (
        deliver_tick(
            instant(1),
            store=ConversationStore(database),
            recipients=recipients,
            enabled=True,
            media_origin="https://media.example.test",
            sender=fake_provider,
        )["sent"]
        == 0
    )

    def transport_timeout(*_args, **_kwargs):
        raise TimeoutError("submission response timed out")

    assert (
        deliver_tick(
            instant(4),
            store=store,
            recipients=(recipients[0],),
            enabled=True,
            media_origin="https://media.example.test",
            sender=transport_timeout,
        )["uncertain"]
        == 1
    )
    assert len(sent) == 1

    mms = deliver_tick(
        instant(2),
        store=store,
        recipients=(recipients[0],),
        enabled=True,
        media_origin="https://media.example.test",
        sender=fake_provider,
    )
    assert (
        mms["sent"] == 1
        and sent[-1][2] == "https://media.example.test/campaign-media/scene-02.jpg"
    )

    def uncertain(*_args, **_kwargs):
        from holiday_characters.sms import SMSProviderError

        raise SMSProviderError("ambiguous")

    assert (
        deliver_tick(
            instant(3),
            store=store,
            recipients=(recipients[0],),
            enabled=True,
            media_origin="https://media.example.test",
            sender=uncertain,
        )["uncertain"]
        == 1
    )
    assert (
        deliver_tick(
            instant(3),
            store=ConversationStore(database),
            recipients=(recipients[0],),
            enabled=True,
            media_origin="https://media.example.test",
            sender=fake_provider,
        )["sent"]
        == 0
    )

    expired = instant(1) + timedelta(hours=2)
    assert (
        deliver_tick(
            expired,
            store=store,
            recipients=(recipients[0],),
            enabled=True,
            media_origin="https://media.example.test",
            sender=fake_provider,
        )["sent"]
        == 0
    )
    assert (
        deliver_tick(
            instant(1),
            store=store,
            recipients=recipients,
            enabled=False,
            media_origin="https://media.example.test",
            sender=fake_provider,
        )["sent"]
        == 0
    )


def test_campaign_media_is_restricted_jpeg_endpoint():
    import asyncio

    import httpx

    from holiday_characters.main import app

    async def check_routes():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            for method in ("GET", "HEAD"):
                response = await client.request(method, "/campaign-media/scene-02.jpg")
                assert response.status_code == 200
                assert response.headers["content-type"] == "image/jpeg"
                if method == "GET":
                    assert response.content.startswith(b"\xff\xd8\xff")
                else:
                    assert response.content == b""
                missing = await client.request(method, "/campaign-media/scene-99.jpg")
                assert missing.status_code == 404

    asyncio.run(check_routes())


def test_campaign_rechecks_consent_after_claim(tmp_path, monkeypatch):
    from holiday_characters.campaign_delivery import deliver_tick
    from holiday_characters.sms import SMSConfig
    from holiday_characters.storage import ConversationStore

    store = ConversationStore(tmp_path / "revoked-after-claim.db")
    store.initialize()
    phone = "+15550000001"
    with store.connect() as db:
        db.execute(
            "INSERT INTO sms_consent(phone,state,updated_at) VALUES(?,?,?)",
            (phone, "active", store._timestamp()),
        )
    monkeypatch.setattr(
        "holiday_characters.campaign_delivery.SMSConfig.from_env",
        lambda: SMSConfig(enabled=True),
    )
    claim = store.claim_campaign_delivery

    def claim_then_revoke(campaign_id, scene_id, claimed_phone):
        result = claim(campaign_id, scene_id, claimed_phone)
        with store.connect() as db:
            db.execute(
                "UPDATE sms_consent SET state='revoked',updated_at=? WHERE phone=?",
                (store._timestamp(), phone),
            )
        return result

    monkeypatch.setattr(store, "claim_campaign_delivery", claim_then_revoke)
    sent = []
    instant = datetime(2026, 12, 20, 16, 0, tzinfo=ZoneInfo("America/Chicago"))
    result = deliver_tick(
        instant,
        store=store,
        recipients=(phone,),
        enabled=True,
        media_origin="https://media.example.test",
        sender=lambda *args, **kwargs: sent.append(args),
    )
    assert result == {"sent": 0, "skipped": 1, "uncertain": 0}
    assert sent == []
    with store.connect() as db:
        row = db.execute("SELECT state FROM campaign_deliveries").fetchone()
    assert row["state"] == "skipped"
