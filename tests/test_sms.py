from fastapi.testclient import TestClient

from holiday_characters import main, sms


def env_config(monkeypatch, **overrides):
    values = {
        "SMS_ENABLED": "true",
        "TWILIO_ACCOUNT_SID": "AC" + "a" * 32,
        "TWILIO_API_KEY_SID": "SK" + "b" * 32,
        "TWILIO_API_KEY_SECRET": "secret-placeholder",
        "TWILIO_AUTH_TOKEN": "token-placeholder",
        "TWILIO_MESSAGING_SERVICE_SID": "MG" + "c" * 32,
        "TWILIO_WEBHOOK_BASE_URL": "https://sms.example.test",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return sms.SMSConfig.from_env()


def test_sms_configuration_disabled_by_default(monkeypatch):
    for name in (
        "SMS_ENABLED",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_API_KEY_SID",
        "TWILIO_API_KEY_SECRET",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_MESSAGING_SERVICE_SID",
        "TWILIO_WEBHOOK_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    assert not sms.SMSConfig.from_env().enabled


def test_sms_configuration_enabled_requires_all_values(monkeypatch):
    import pytest

    with pytest.raises(sms.SMSConfigurationError, match="TWILIO_AUTH_TOKEN"):
        env_config(monkeypatch, TWILIO_AUTH_TOKEN="")


def test_sms_configuration_enabled(monkeypatch):
    assert env_config(monkeypatch).enabled


def test_parse_inbound_sms_with_opt_out_type():
    message = main.parse_inbound_message(
        {
            "MessageSid": "SM123",
            "From": "+15550000000",
            "To": "+15551111111",
            "Body": "STOP",
            "NumMedia": "1",
            "OptOutType": "STOP",
        }
    )
    assert message.message_sid == "SM123"
    assert message.sender == "+15550000000"
    assert message.recipient == "+15551111111"
    assert message.body == "STOP"
    assert message.media_count == 1
    assert message.opt_out_type == "STOP"


def test_webhook_valid_signature_uses_public_url(monkeypatch):
    from twilio.request_validator import RequestValidator

    config = env_config(monkeypatch)
    data = {
        "MessageSid": "SM123",
        "From": "+15550000000",
        "To": "+15551111111",
        "Body": "hello",
        "NumMedia": "0",
    }
    url = config.webhook_base_url + "/webhooks/twilio/sms"
    signature = RequestValidator(config.auth_token).compute_signature(url, data)
    client = TestClient(main.app)
    response = client.post(
        "/webhooks/twilio/sms",
        data=data,
        headers={"X-Twilio-Signature": signature},
    )
    assert response.status_code == 200
    assert (
        response.text == '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
    )


def test_webhook_invalid_media_count_returns_bad_request(monkeypatch):
    from twilio.request_validator import RequestValidator

    config = env_config(monkeypatch)
    data = {"MessageSid": "SM123", "Body": "hello", "NumMedia": "invalid"}
    url = config.webhook_base_url + "/webhooks/twilio/sms"
    signature = RequestValidator(config.auth_token).compute_signature(url, data)
    response = TestClient(main.app).post(
        "/webhooks/twilio/sms",
        data=data,
        headers={"X-Twilio-Signature": signature},
    )
    assert response.status_code == 400


def test_webhook_invalid_and_missing_signatures_rejected(monkeypatch):
    env_config(monkeypatch)
    client = TestClient(main.app)
    data = {"MessageSid": "SM123", "Body": "secret message"}
    assert client.post("/webhooks/twilio/sms", data=data).status_code == 403
    assert (
        client.post(
            "/webhooks/twilio/sms",
            data=data,
            headers={"X-Twilio-Signature": "invalid"},
        ).status_code
        == 403
    )


def test_webhook_disabled(monkeypatch):
    monkeypatch.setenv("SMS_ENABLED", "false")
    assert TestClient(main.app).post("/webhooks/twilio/sms").status_code == 404


def test_outbound_message_uses_api_key_and_messaging_service(monkeypatch):
    config = env_config(monkeypatch)
    captured = {}

    class Messages:
        def create(self, **kwargs):
            captured.update(kwargs)
            return type("Message", (), {"sid": "SM456", "status": "queued"})()

    class FakeClient:
        def __init__(self, username, password, account_sid):
            captured["auth"] = (username, password, account_sid)
            self.messages = Messages()

    monkeypatch.setattr(sms, "Client", FakeClient)
    assert sms.send_message("+15551234567", "hello", config=config) == {
        "message_id": "SM456",
        "status": "queued",
    }
    assert captured["auth"] == (
        config.api_key_sid,
        config.api_key_secret,
        config.account_sid,
    )
    assert captured["to"] == "+15551234567"
    assert captured["body"] == "hello"
    assert captured["messaging_service_sid"] == config.messaging_service_sid


def test_outbound_provider_error_is_sanitized(monkeypatch):
    import pytest

    config = env_config(monkeypatch)

    class Messages:
        def create(self, **kwargs):
            raise sms.TwilioException("secret-placeholder and phone number")

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.messages = Messages()

    monkeypatch.setattr(sms, "Client", FakeClient)
    with pytest.raises(sms.SMSProviderError) as error:
        sms.send_message("+15551234567", "hello", config=config)
    assert "secret-placeholder" not in str(error.value)
    assert "+15551234567" not in str(error.value)
