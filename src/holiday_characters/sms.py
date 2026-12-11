"""SMS configuration and Twilio transport, independent of character logic."""

import os
from dataclasses import dataclass
from typing import Any

from twilio.base.exceptions import TwilioException
from twilio.request_validator import RequestValidator
from twilio.rest import Client


class SMSConfigurationError(ValueError):
    """SMS is enabled but its required configuration is incomplete."""


@dataclass(frozen=True)
class SMSConfig:
    enabled: bool = False
    account_sid: str = ""
    api_key_sid: str = ""
    api_key_secret: str = ""
    auth_token: str = ""
    messaging_service_sid: str = ""
    webhook_base_url: str = ""

    @classmethod
    def from_env(cls) -> "SMSConfig":
        enabled = os.getenv("SMS_ENABLED", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        config = cls(
            enabled=enabled,
            account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            api_key_sid=os.getenv("TWILIO_API_KEY_SID", "").strip(),
            api_key_secret=os.getenv("TWILIO_API_KEY_SECRET", "").strip(),
            auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            messaging_service_sid=os.getenv("TWILIO_MESSAGING_SERVICE_SID", "").strip(),
            webhook_base_url=os.getenv("TWILIO_WEBHOOK_BASE_URL", "").strip(),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.enabled:
            return
        missing = [
            name
            for name, value in (
                ("TWILIO_ACCOUNT_SID", self.account_sid),
                ("TWILIO_API_KEY_SID", self.api_key_sid),
                ("TWILIO_API_KEY_SECRET", self.api_key_secret),
                ("TWILIO_AUTH_TOKEN", self.auth_token),
                ("TWILIO_MESSAGING_SERVICE_SID", self.messaging_service_sid),
                ("TWILIO_WEBHOOK_BASE_URL", self.webhook_base_url),
            )
            if not value
        ]
        if missing:
            raise SMSConfigurationError(
                "SMS is enabled but required configuration is missing: "
                + ", ".join(missing)
            )


class SMSProviderError(RuntimeError):
    """A provider failure with no provider-supplied sensitive details."""


def send_message(
    to: str, body: str, *, config: SMSConfig | None = None
) -> dict[str, str]:
    """Send one message through the configured Messaging Service, without retries."""
    config = config or SMSConfig.from_env()
    config.validate()
    if not config.enabled:
        raise SMSConfigurationError("SMS is disabled")
    client = Client(
        config.api_key_sid, config.api_key_secret, account_sid=config.account_sid
    )
    try:
        message = client.messages.create(
            to=to,
            body=body,
            messaging_service_sid=config.messaging_service_sid,
        )
    except TwilioException:
        raise SMSProviderError("Twilio could not send the message") from None
    return {"message_id": str(message.sid), "status": str(message.status)}


def signature_is_valid(
    url: str, params: dict[str, Any], signature: str | None, auth_token: str
) -> bool:
    if not signature:
        return False
    return RequestValidator(auth_token).validate(url, params, signature)
