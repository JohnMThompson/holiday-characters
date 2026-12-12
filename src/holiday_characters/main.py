import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, Request, Response

from holiday_characters.sms import (
    SMSConfig,
    SMSConfigurationError,
    is_canonical_e164,
    signature_is_valid,
)
from holiday_characters.storage import ConversationStore, StorageError

app = FastAPI(title="Holiday Characters")
MAX_SMS_MEDIA_COUNT = 10


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@dataclass(frozen=True)
class InboundSMS:
    message_sid: str = field(repr=False)
    sender: str = field(repr=False)
    recipient: str = field(repr=False)
    body: str = field(repr=False)
    media_count: int
    opt_out_type: str | None = None


def parse_inbound_message(params: dict[str, str]) -> InboundSMS:
    """Extract the Twilio fields needed by the future inbound integration."""
    if "NumMedia" not in params:
        raise ValueError("Invalid media count")
    try:
        raw_media_count = params.get("NumMedia", "0")
        if not re.fullmatch(r"[0-9]+", raw_media_count):
            raise ValueError
        media_count = int(raw_media_count)
    except ValueError as exc:
        raise ValueError("Invalid media count") from exc
    return InboundSMS(
        message_sid=params.get("MessageSid", ""),
        sender=params.get("From", ""),
        recipient=params.get("To", ""),
        body=params.get("Body", ""),
        media_count=media_count,
        opt_out_type=params.get("OptOutType") or None,
    )


@app.post("/webhooks/twilio/sms", response_class=Response)
async def incoming_sms(request: Request) -> Response:
    """Validate authenticated provider requests and process enrollment keywords."""
    try:
        config = SMSConfig.from_env()
    except SMSConfigurationError:
        return Response(status_code=503)
    if not config.enabled:
        return Response(status_code=404)

    # Twilio signs the submitted form fields. Avoid interpreting fields until
    # signature validation succeeds, and use the externally visible URL because
    # the application may sit behind a reverse proxy.
    try:
        raw_form = (await request.body()).decode("utf-8")
        pairs = parse_qsl(raw_form, keep_blank_values=True, strict_parsing=True)
    except (UnicodeDecodeError, ValueError):
        return Response(status_code=400)
    params = dict(pairs)
    signature = request.headers.get("X-Twilio-Signature")
    public_url = config.webhook_base_url.rstrip("/") + "/webhooks/twilio/sms"
    if not signature_is_valid(public_url, params, signature, config.auth_token):
        return Response(status_code=403)
    try:
        if len(params) != len(pairs):
            return Response(status_code=400)
        message = parse_inbound_message(params)
    except ValueError:
        return Response(status_code=400)
    if (
        not re.fullmatch(r"SM[0-9a-fA-F]{32}", message.message_sid)
        or not is_canonical_e164(message.sender)
        or not is_canonical_e164(message.recipient)
        or message.media_count < 0
        or params.get("AccountSid") != config.account_sid
        or params.get("MessagingServiceSid") != config.messaging_service_sid
    ):
        return Response(status_code=400)
    if message.opt_out_type:
        provider_action = message.opt_out_type.strip().upper()
        command = {
            "STOP": "provider_stop",
            "START": "provider_start",
            "HELP": "provider_help",
        }.get(provider_action, "provider")
        response = ""
    else:
        command = message.body.strip().upper()
        command = (
            "stop"
            if command
            in {
                "STOP",
                "CANCEL",
                "QUIT",
                "OPTOUT",
                "UNSUBSCRIBE",
                "STOPALL",
                "REVOKE",
                "END",
            }
            else "start"
            if command in {"START", "UNSTOP"}
            else "help"
            if command in {"HELP", "INFO"}
            else "join"
            if command == "JOIN"
            else "yes"
            if command == "YES"
            else "other"
        )
        response = ""
    provider_compliance_event = command in {
        "provider_stop",
        "provider_start",
        "provider_help",
        "stop",
        "start",
        "help",
    }
    if not provider_compliance_event:
        if message.media_count > MAX_SMS_MEDIA_COUNT:
            return Response(status_code=400)
        media_indexes = sorted(
            int(match.group(1))
            for key in params
            if (match := re.fullmatch(r"MediaUrl([0-9]+)", key))
        )
        if len(media_indexes) != message.media_count or any(
            index != position for position, index in enumerate(media_indexes)
        ):
            return Response(status_code=400)
        # MMS is unsupported in this enrollment flow; only compliance keywords
        # and signed provider events may act on a message containing media.
        if message.media_count and command in {"join", "yes"}:
            command = "other"
    # Revoke remains available to numbers removed from the operator allowlist.
    if message.sender not in config.allowed_numbers and command not in {
        "stop",
        "provider_stop",
        "provider_start",
    }:
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
            media_type="application/xml",
        )
    db_path = os.getenv(
        "DATABASE_PATH", str(Path.home() / ".holiday-characters" / "characters.db")
    )
    if not Path(db_path).expanduser().is_file():
        return Response(status_code=503)
    store = ConversationStore(db_path)
    expiry = (store.clock().astimezone(timezone.utc) + timedelta(hours=24)).isoformat()
    try:
        transition = store.sms_transition(
            message.sender, message.message_sid, command, confirmation=expiry
        )
    except (sqlite3.Error, OSError, StorageError):
        return Response(status_code=503)
    if transition == "join":
        response = "Holiday Characters (John Thompson): You are joining private, noncommercial, AI-generated holiday character conversations. Reply YES to confirm enrollment. Message frequency varies; message and data rates may apply. Reply STOP to opt out or HELP for help. Privacy: https://johnthompson.io/holiday-characters/privacy.html Terms: https://johnthompson.io/holiday-characters/terms.html"
    elif transition == "yes":
        response = "Holiday Characters: You are enrolled in Holiday Characters. Message frequency varies; message and data rates may apply. Reply STOP to opt out or HELP for help."
    if response:
        from xml.sax.saxutils import escape

        return Response(
            content=f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(response)}</Message></Response>',
            media_type="application/xml",
        )
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )
