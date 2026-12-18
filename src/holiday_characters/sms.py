"""SMS configuration and Twilio transport, independent of character logic."""

import os
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from twilio.base.exceptions import TwilioException
from twilio.request_validator import RequestValidator
from twilio.rest import Client

_E164_PATTERN = re.compile(r"\+[1-9][0-9]{7,14}")


def is_canonical_e164(value: str) -> bool:
    """Return whether value uses the canonical E.164 textual form."""
    return bool(_E164_PATTERN.fullmatch(value))


class SMSConfigurationError(ValueError):
    """SMS is enabled but its required configuration is incomplete."""


def _bounded_positive_int(
    name: str,
    fallback: int,
    maximum: int | None = None,
    *,
    enabled: bool = True,
) -> int:
    raw = os.getenv(name, str(fallback)).strip()
    if not re.fullmatch(r"[0-9]+", raw):
        if not enabled:
            return fallback
        raise SMSConfigurationError(f"{name} must be a positive integer")
    value = int(raw)
    if value < 1 or (maximum is not None and value > maximum):
        if not enabled:
            return fallback
        limit = (
            f" between 1 and {maximum}" if maximum is not None else " greater than zero"
        )
        raise SMSConfigurationError(f"{name} must be{limit}")
    return value


@dataclass(frozen=True)
class SMSConfig:
    enabled: bool = False
    account_sid: str = field(default="", repr=False)
    api_key_sid: str = field(default="", repr=False)
    api_key_secret: str = field(default="", repr=False)
    auth_token: str = field(default="", repr=False)
    messaging_service_sid: str = field(default="", repr=False)
    webhook_base_url: str = ""
    allowed_numbers: tuple[str, ...] = field(default=(), repr=False)
    allowed_numbers_configured: bool = False
    max_body_length: int = 1600
    max_pending: int = 20

    @classmethod
    def from_env(cls) -> "SMSConfig":
        enabled = os.getenv("SMS_ENABLED", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        raw_allowed = os.getenv("SMS_ALLOWED_NUMBERS", "")
        allowed = (
            tuple(value.strip() for value in raw_allowed.split(","))
            if raw_allowed.strip()
            else ()
        )
        config = cls(
            enabled=enabled,
            account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            api_key_sid=os.getenv("TWILIO_API_KEY_SID", "").strip(),
            api_key_secret=os.getenv("TWILIO_API_KEY_SECRET", "").strip(),
            auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            messaging_service_sid=os.getenv("TWILIO_MESSAGING_SERVICE_SID", "").strip(),
            webhook_base_url=os.getenv("TWILIO_WEBHOOK_BASE_URL", "").strip(),
            allowed_numbers=allowed,
            allowed_numbers_configured="SMS_ALLOWED_NUMBERS" in os.environ,
            max_body_length=_bounded_positive_int(
                "SMS_MAX_BODY_LENGTH", 1600, 1600, enabled=enabled
            ),
            max_pending=_bounded_positive_int("SMS_MAX_PENDING", 20, enabled=enabled),
        )
        config.validate()
        return config

    def validate(self) -> None:
        if not self.enabled:
            return
        if (
            not self.allowed_numbers_configured
            and "SMS_ALLOWED_NUMBERS" not in os.environ
        ):
            raise SMSConfigurationError("SMS_ALLOWED_NUMBERS must be configured")
        if (
            len(self.allowed_numbers) > 5
            or len(set(self.allowed_numbers)) != len(self.allowed_numbers)
            or any(not number for number in self.allowed_numbers)
            or any(not is_canonical_e164(number) for number in self.allowed_numbers)
        ):
            raise SMSConfigurationError(
                "SMS_ALLOWED_NUMBERS must contain at most five unique E.164 numbers"
            )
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
        if (
            not re.fullmatch(r"AC[0-9a-fA-F]{32}", self.account_sid)
            or not re.fullmatch(r"SK[0-9a-fA-F]{32}", self.api_key_sid)
            or not re.fullmatch(r"MG[0-9a-fA-F]{32}", self.messaging_service_sid)
        ):
            raise SMSConfigurationError(
                "Twilio account or routing identity is malformed"
            )
        parsed_url = urlsplit(self.webhook_base_url)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.netloc
            or parsed_url.path not in ("", "/")
            or parsed_url.query
            or parsed_url.fragment
        ):
            raise SMSConfigurationError(
                "TWILIO_WEBHOOK_BASE_URL must be an HTTPS origin without a path"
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
    # A timeout bounds an uncertain submission; never retry it automatically.
    if hasattr(client, "http_client"):
        client.http_client.timeout = 20
    try:
        message = client.messages.create(
            to=to,
            body=body,
            messaging_service_sid=config.messaging_service_sid,
        )
    except TwilioException:
        raise SMSProviderError("Twilio could not send the message") from None
    return {"message_id": str(message.sid), "status": str(message.status)}


def send_campaign_message(
    to: str, body: str, *, media_url: str | None = None, config: SMSConfig | None = None
) -> dict[str, str]:
    """Submit an authored SMS/MMS without retrying uncertain provider calls."""
    config = config or SMSConfig.from_env()
    config.validate()
    if not config.enabled:
        raise SMSConfigurationError("SMS is disabled")
    client = Client(
        config.api_key_sid, config.api_key_secret, account_sid=config.account_sid
    )
    if hasattr(client, "http_client"):
        client.http_client.timeout = 20
    try:
        kwargs = {
            "to": to,
            "body": body,
            "messaging_service_sid": config.messaging_service_sid,
        }
        if media_url:
            kwargs["media_url"] = [media_url]
        message = client.messages.create(**kwargs)
    except TwilioException:
        raise SMSProviderError(
            "Twilio campaign submission outcome is uncertain"
        ) from None
    return {"message_id": str(message.sid), "status": str(message.status)}


def signature_is_valid(
    url: str, params: dict[str, Any], signature: str | None, auth_token: str
) -> bool:
    if not signature:
        return False
    return RequestValidator(auth_token).validate(url, params, signature)
