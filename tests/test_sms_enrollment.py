import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlencode

import httpx
from starlette.requests import Request
from twilio.request_validator import RequestValidator

from holiday_characters import admin, main
from holiday_characters.sms import SMSConfig, SMSConfigurationError
from holiday_characters.storage import ConversationStore

PHONE = "+15551234567"
OTHER = "+15557654321"
ACCOUNT = "AC" + "a" * 32
SERVICE = "MG" + "b" * 32


def configured(monkeypatch, path, allowlist=PHONE, *, initialize=True):
    monkeypatch.setenv("SMS_ENABLED", "true")
    monkeypatch.setenv("SMS_ALLOWED_NUMBERS", allowlist)
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", ACCOUNT)
    monkeypatch.setenv("TWILIO_API_KEY_SID", "SK" + "c" * 32)
    monkeypatch.setenv("TWILIO_API_KEY_SECRET", "secret")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "auth-token")
    monkeypatch.setenv("TWILIO_MESSAGING_SERVICE_SID", SERVICE)
    monkeypatch.setenv("TWILIO_WEBHOOK_BASE_URL", "https://sms.example.test")
    monkeypatch.setenv("DATABASE_PATH", str(path))
    if initialize:
        ConversationStore(path).initialize()


def post(
    monkeypatch,
    sender=PHONE,
    body="",
    sid="SM" + "1" * 32,
    signature_valid=True,
    **extras,
):
    data = {
        "AccountSid": ACCOUNT,
        "MessagingServiceSid": SERVICE,
        "MessageSid": sid,
        "From": sender,
        "To": "+15550000000",
        "Body": body,
        "NumMedia": "0",
        **extras,
    }
    monkeypatch.setattr(main, "signature_is_valid", lambda *args: signature_valid)
    encoded = urlencode(data).encode()
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/webhooks/twilio/sms",
            "raw_path": b"/webhooks/twilio/sms",
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            "server": ("sms.example.test", 443),
            "client": ("127.0.0.1", 1),
            "root_path": "",
        },
        receive=lambda: asyncio.sleep(
            0, result={"type": "http.request", "body": encoded, "more_body": False}
        ),
    )
    response = asyncio.run(main.incoming_sms(request))
    return SimpleNamespace(
        status_code=response.status_code, text=response.body.decode()
    )


def state(path, phone=PHONE):
    with ConversationStore(path).connect() as db:
        row = db.execute(
            "SELECT state FROM sms_consent WHERE phone=?", (phone,)
        ).fetchone()
    return row["state"] if row else None


def test_allowlist_validation_and_secret_repr(monkeypatch):
    monkeypatch.setenv("SMS_ENABLED", "true")
    monkeypatch.delenv("SMS_ALLOWED_NUMBERS", raising=False)
    import pytest

    with pytest.raises(SMSConfigurationError, match="SMS_ALLOWED_NUMBERS"):
        SMSConfig.from_env()
    monkeypatch.setenv("SMS_ALLOWED_NUMBERS", f"{PHONE},{PHONE}")
    with pytest.raises(SMSConfigurationError):
        SMSConfig.from_env()
    monkeypatch.setenv("SMS_ALLOWED_NUMBERS", f"{PHONE},")
    with pytest.raises(SMSConfigurationError):
        SMSConfig.from_env()
    monkeypatch.setenv("SMS_ALLOWED_NUMBERS", "")
    for key, value in {
        "TWILIO_ACCOUNT_SID": ACCOUNT,
        "TWILIO_API_KEY_SID": "SK" + "c" * 32,
        "TWILIO_API_KEY_SECRET": "secret",
        "TWILIO_AUTH_TOKEN": "auth-token",
        "TWILIO_MESSAGING_SERVICE_SID": SERVICE,
        "TWILIO_WEBHOOK_BASE_URL": "https://sms.example.test",
    }.items():
        monkeypatch.setenv(key, value)
    config = SMSConfig.from_env()
    assert not config.allowed_numbers
    assert PHONE not in repr(config)
    assert "auth-token" not in repr(config)


def test_malformed_twilio_identity_rejected(monkeypatch, tmp_path):
    configured(monkeypatch, tmp_path / "identity.db")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "not-an-account-sid")
    import pytest

    with pytest.raises(SMSConfigurationError, match="identity"):
        SMSConfig.from_env()


def test_http_signature_verified_join_yes_stop_journey(tmp_path, monkeypatch):
    path = tmp_path / "real-http.db"
    configured(monkeypatch, path)
    webhook_url = "https://sms.example.test/webhooks/twilio/sms"
    validator = RequestValidator("auth-token")

    async def journey():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="https://sms.example.test",
        ) as client:

            async def send(body, sid, *, signature=None, **extras):
                data = {
                    "AccountSid": ACCOUNT,
                    "MessagingServiceSid": SERVICE,
                    "MessageSid": sid,
                    "From": PHONE,
                    "To": "+15550000000",
                    "Body": body,
                    "NumMedia": "0",
                    **extras,
                }
                signed = signature or validator.compute_signature(webhook_url, data)
                return await client.post(
                    "/webhooks/twilio/sms",
                    data=data,
                    headers={"X-Twilio-Signature": signed},
                )

            rejected_join = await send(
                "JOIN", "SM" + "a" * 32, signature="invalid-signature"
            )
            assert rejected_join.status_code == 403
            assert state(path) is None

            join = await send("JOIN", "SM" + "b" * 32)
            assert join.status_code == 200 and "Reply YES" in join.text
            rejected_yes = await send(
                "YES", "SM" + "c" * 32, signature="invalid-signature"
            )
            assert rejected_yes.status_code == 403 and state(path) == "pending"
            yes = await send("YES", "SM" + "d" * 32)
            assert yes.status_code == 200 and "You are enrolled" in yes.text
            assert state(path) == "active"
            rejected_stop = await send(
                "STOP", "SM" + "e" * 32, signature="invalid-signature"
            )
            assert rejected_stop.status_code == 403 and state(path) == "active"
            stop = await send("STOP", "SM" + "f" * 32)
            assert stop.status_code == 200 and "<Message>" not in stop.text
            assert state(path) == "revoked"
            provider_stop = await send("JOIN", "SM" + "7" * 32, OptOutType="STOP")
            assert provider_stop.status_code == 200 and state(path) == "blocked"
            ordinary_start = await send("START", "SM" + "8" * 32)
            assert ordinary_start.status_code == 200 and state(path) == "blocked"
            provider_start = await send("JOIN", "SM" + "9" * 32, OptOutType="START")
            assert provider_start.status_code == 200 and state(path) == "revoked"
            fresh_join = await send("JOIN", "SM" + "c" * 32)
            fresh_yes = await send("YES", "SM" + "e" * 32)
            assert "Reply YES" in fresh_join.text
            assert "You are enrolled" in fresh_yes.text
            assert state(path) == "active"

    asyncio.run(journey())


def test_join_yes_duplicate_and_restart_persisted(tmp_path, monkeypatch):
    path = tmp_path / "sms.db"
    configured(monkeypatch, path)
    joined = post(monkeypatch, body=" join ")
    assert joined.status_code == 200 and "Reply YES" in joined.text
    assert state(path) == "pending"
    yes = post(monkeypatch, body="YES", sid="SM" + "2" * 32)
    assert "You are enrolled" in yes.text
    assert state(path) == "active"
    assert ConversationStore(path).sms_is_eligible(PHONE, (PHONE,))
    repeated_join = post(monkeypatch, body="JOIN", sid="SM" + "3" * 32)
    repeated_yes = post(monkeypatch, body="YES", sid="SM" + "4" * 32)
    replay = post(monkeypatch, body="STOP", sid="SM" + "4" * 32)
    assert "You are enrolled" not in repeated_join.text + repeated_yes.text
    assert replay.text.endswith("<Response></Response>")
    assert state(path) == "active"


def test_unknown_sender_no_reply_and_yes_without_join(tmp_path, monkeypatch):
    path = tmp_path / "sms.db"
    configured(monkeypatch, path)
    unknown = post(monkeypatch, sender=OTHER, body="JOIN")
    assert "<Message>" not in unknown.text
    assert state(path, OTHER) is None
    no_join = post(monkeypatch, body="YES")
    assert "<Message>" not in no_join.text
    assert state(path) is None


def test_invalid_signature_no_mutation_and_webhook_does_not_migrate(
    tmp_path, monkeypatch
):
    path = tmp_path / "uninitialized.db"
    configured(monkeypatch, path, initialize=False)
    rejected = post(monkeypatch, body="JOIN", signature_valid=False)
    assert rejected.status_code == 403
    assert not path.exists()

    failed = post(monkeypatch, body="JOIN")
    assert failed.status_code == 503
    assert path.exists() is False


def test_expiry_stop_start_help_and_provider_optout_authority(tmp_path, monkeypatch):
    path = tmp_path / "sms.db"
    configured(monkeypatch, path)
    store = ConversationStore(path)
    now = datetime.now(timezone.utc)
    with store.connect() as db:
        db.execute(
            "INSERT INTO sms_consent(phone,state,pending_at,expires_at,updated_at) VALUES(?, 'pending', ?, ?, ?)",
            (
                PHONE,
                now.isoformat(),
                (now - timedelta(seconds=1)).isoformat(),
                now.isoformat(),
            ),
        )
    expired = post(monkeypatch, body="YES")
    assert "<Message>" not in expired.text
    assert state(path) == "pending"
    help_response = post(monkeypatch, body="HELP", sid="SM" + "2" * 32)
    assert "<Message>" not in help_response.text
    stopped = post(monkeypatch, body="JOIN", sid="SM" + "3" * 32, OptOutType="STOP")
    assert "<Message>" not in stopped.text
    assert state(path) == "blocked"
    started = post(monkeypatch, body="JOIN", sid="SM" + "4" * 32, OptOutType="START")
    assert "<Message>" not in started.text
    assert state(path) == "revoked"
    fresh = post(monkeypatch, body="JOIN", sid="SM" + "5" * 32)
    assert "Reply YES" in fresh.text
    assert state(path) == "pending"


def test_provider_block_survives_stop_and_admin_revoke_until_provider_start(
    tmp_path,
):
    path = tmp_path / "blocked.db"
    store = ConversationStore(path)
    store.initialize()
    assert store.sms_transition(PHONE, "SM" + "1" * 32, "provider_stop") == "none"
    assert state(path) == "blocked"
    assert store.sms_transition(PHONE, "SM" + "2" * 32, "stop") == "stop"
    assert state(path) == "blocked"
    store.revoke_sms_consent(PHONE)
    assert state(path) == "blocked"
    assert admin.revoke_sms(path, PHONE, True) == 0
    assert state(path) == "blocked"
    assert (
        store.sms_transition(PHONE, "SM" + "3" * 32, "join", confirmation="later")
        == "none"
    )
    assert store.sms_transition(PHONE, "SM" + "4" * 32, "yes") == "none"
    assert store.sms_transition(PHONE, "SM" + "5" * 32, "start") == "none"
    assert state(path) == "blocked"
    assert store.sms_transition(PHONE, "SM" + "6" * 32, "provider_start") == "none"
    assert state(path) == "revoked"
    assert (
        store.sms_transition(PHONE, "SM" + "7" * 32, "join", confirmation="later")
        == "join"
    )
    assert store.sms_transition(PHONE, "SM" + "8" * 32, "yes") == "yes"
    assert state(path) == "active"


def test_stop_synonyms_revoke_and_removed_number_revocation(tmp_path, monkeypatch):
    path = tmp_path / "sms.db"
    configured(monkeypatch, path, allowlist="")
    response = post(monkeypatch, sender=PHONE, body="CANCEL")
    assert "<Message>" not in response.text
    assert state(path) == "revoked"
    assert not ConversationStore(path).sms_is_eligible(PHONE, (PHONE,))


def test_media_does_not_enroll_and_compliance_optout_still_applies(
    tmp_path, monkeypatch
):
    path = tmp_path / "media.db"
    configured(monkeypatch, path)
    mms_join = post(monkeypatch, body="JOIN", NumMedia="1", MediaUrl0="https://media")
    assert mms_join.status_code == 200
    assert "<Message>" not in mms_join.text
    assert state(path) is None
    oversized = post(monkeypatch, body="JOIN", NumMedia="1000000")
    assert oversized.status_code == 400
    assert state(path) is None
    provider_stop = post(
        monkeypatch,
        body="JOIN",
        sid="SM" + "9" * 32,
        NumMedia="1000000",
        OptOutType="STOP",
    )
    assert provider_stop.status_code == 200
    assert state(path) == "blocked"


def test_invalid_admin_phone_does_not_create_consent(tmp_path):
    import pytest

    path = tmp_path / "invalid-admin.db"
    store = ConversationStore(path)
    store.initialize()
    with pytest.raises(ValueError, match="canonical E.164"):
        admin.revoke_sms(path, "not-a-phone", True)
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM sms_consent").fetchone()[0] == 0
    with pytest.raises(ValueError, match="exact phone confirmation"):
        admin.revoke_sms(path, PHONE, False)
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM sms_consent").fetchone()[0] == 0


def test_bad_identity_duplicate_fields_and_schema5_migration(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    store = ConversationStore(path)
    store.initialize()
    store.open_conversation("existing-user", "santa")
    with store.connect() as db:
        db.execute("INSERT INTO users VALUES('existing', 'now')")
        db.execute("PRAGMA user_version=5")
        db.execute("DROP TABLE sms_jobs")
        db.execute("DROP TABLE sms_identities")
        db.execute("DROP TABLE sms_consent_events")
        db.execute("DROP TABLE sms_consent")
    store.initialize()
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7
        assert db.execute("SELECT id FROM users").fetchone()[0] == "existing"
        assert db.execute("SELECT count(*) FROM conversations").fetchone()[0] == 1
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    configured(monkeypatch, path)
    invalid = post(monkeypatch, body="JOIN", sid="SMbad")
    assert invalid.status_code == 400
    valid_data = [
        ("AccountSid", ACCOUNT),
        ("MessagingServiceSid", SERVICE),
        ("MessageSid", "SM" + "6" * 32),
        ("From", PHONE),
        ("To", "+15550000000"),
        ("Body", "JOIN"),
        ("NumMedia", "0"),
        ("NumMedia", "0"),
    ]
    monkeypatch.setattr(main, "signature_is_valid", lambda *args: True)
    encoded = urlencode(valid_data).encode()
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/webhooks/twilio/sms",
            "raw_path": b"/webhooks/twilio/sms",
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            "server": ("sms.example.test", 443),
            "client": ("127.0.0.1", 1),
            "root_path": "",
        },
        receive=lambda: asyncio.sleep(
            0, result={"type": "http.request", "body": encoded, "more_body": False}
        ),
    )
    duplicate = asyncio.run(main.incoming_sms(request))
    assert duplicate.status_code == 400
