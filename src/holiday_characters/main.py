import logging
import os
import re
import sqlite3
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, Request, Response

from holiday_characters.campaign_delivery import campaign_media
from holiday_characters.sms import (
    SMSConfig,
    SMSConfigurationError,
    is_canonical_e164,
    signature_is_valid,
)
from holiday_characters.storage import SCHEMA_VERSION, ConversationStore, StorageError

logger = logging.getLogger(__name__)
_UNAPPROVED_CONTACT = re.compile(
    r"(?:https?://|www\.)|(?:\+?\d[\d ().-]{7,}\d)", re.IGNORECASE
)
_SANTA_PREFIX = re.compile(
    r"^(?:(?:Holiday\s+Characters\s*[-–—:]+\s*)?Santa(?:\s+Claus)?\s*:\s*)+",
    re.IGNORECASE,
)


@asynccontextmanager
async def lifespan(_app):
    worker = None
    try:
        config = SMSConfig.from_env()
        if config.enabled:
            path = os.getenv(
                "DATABASE_PATH",
                str(Path.home() / ".holiday-characters" / "characters.db"),
            )
            database = Path(path).expanduser()
            if not database.is_file():
                raise SMSConfigurationError(
                    "SMS is enabled but DATABASE_PATH does not exist; initialize it explicitly"
                )
            store = ConversationStore(database)
            with store.connect() as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise SMSConfigurationError(
                    f"SMS requires SQLite schema version {SCHEMA_VERSION}; found {version}"
                )
            worker = SMSConversationWorker(store, config)
            worker.start()
        yield
    finally:
        if worker:
            worker.stop()


app = FastAPI(title="Holiday Characters", lifespan=lifespan)
MAX_SMS_MEDIA_COUNT = 10
MAX_WEBHOOK_BYTES = 65536


@app.api_route("/campaign-media/{image_name}", methods=["GET", "HEAD"])
async def serve_campaign_media(image_name: str, request: Request):
    """Serve approved campaign JPEGs on the configured public app origin."""
    return campaign_media(image_name, head=request.method == "HEAD")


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
    """Authenticate inbound SMS and queue eligible dialogue without inference."""
    try:
        config = SMSConfig.from_env()
    except SMSConfigurationError:
        return Response(status_code=503)
    if not config.enabled:
        return Response(status_code=404)
    max_body_length = config.max_body_length
    max_pending = config.max_pending

    # Twilio signs the submitted form fields. Avoid interpreting fields until
    # signature validation succeeds, and use the externally visible URL because
    # the application may sit behind a reverse proxy.
    try:
        raw_chunks = []
        raw_size = 0
        async for chunk in request.stream():
            raw_size += len(chunk)
            if raw_size > MAX_WEBHOOK_BYTES:
                return Response(status_code=413)
            raw_chunks.append(chunk)
        raw_form = b"".join(raw_chunks).decode("utf-8")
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
        if message.media_count and command not in {"start", "stop", "help"}:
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
        if (
            command == "other"
            and not message.media_count
            and message.body.strip()
            or command == "yes"
            and store.sms_is_eligible(message.sender, config.allowed_numbers)
        ):
            transition = store.enqueue_sms(
                message.sender,
                message.message_sid,
                message.body.strip(),
                config.allowed_numbers,
                max_pending=max_pending,
                max_body=max_body_length,
            )
        elif command == "yes":
            transition = store.sms_transition(
                message.sender, message.message_sid, command, confirmation=expiry
            )
        else:
            transition = store.sms_transition(
                message.sender, message.message_sid, command, confirmation=expiry
            )
    except (sqlite3.Error, OSError, StorageError):
        return Response(status_code=503)
    if transition == "join":
        response = "Holiday Characters (John Thompson): You are joining private, noncommercial, AI-generated holiday character conversations. Reply YES to confirm enrollment. Message frequency varies; message and data rates may apply. Reply STOP to opt out or HELP for help. Privacy: https://johnthompson.io/holiday-characters/privacy.html Terms: https://johnthompson.io/holiday-characters/terms.html"
    elif transition == "yes":
        response = "Holiday Characters: You are enrolled in Holiday Characters. Message frequency varies; message and data rates may apply. Reply STOP to opt out or HELP for help."
    elif transition == "full":
        response = "Santa's inbox is full just now. Please send your message again in a little while."
    elif transition == "invalid":
        response = "That message is too long for Santa's mailbox. Please shorten it and send it again."
    elif transition in {"queued", "duplicate", "ineligible"}:
        response = ""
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


class SMSConversationWorker:
    """One sequential durable worker; ambiguous outcomes are never retried."""

    def __init__(
        self, store, config, *, inference=None, sender=None, interval=0.5, logger_=None
    ):
        self.store, self.config = store, config
        self.inference, self.sender = inference, sender
        self.interval, self.logger = interval, logger_ or logger
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(
            target=self._run, name="sms-conversation-worker", daemon=True
        )
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join()

    def _dependencies(self):
        if self.inference is not None and self.sender is not None:
            return self.inference, self.sender
        from holiday_characters.ollama import OllamaClient
        from holiday_characters.sms import send_message

        client = OllamaClient(
            os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
            os.getenv("OLLAMA_MODEL", "gemma3:4b"),
            float(os.getenv("OLLAMA_TIMEOUT", "120")),
        )
        return client, lambda phone, body: send_message(phone, body, config=self.config)

    def process_one(self):
        job = self.store.claim_sms_job()
        if not job:
            return False
        if not self.store.sms_job_eligible(job, self.config.allowed_numbers):
            expected = "processing" if job["state"] == "queued" else "ready"
            self.store.cancel_sms_job(job["id"], expected)
            return True
        if job["state"] != "ready":
            try:
                from holiday_characters.engine import Conversation, load_character

                character = load_character(
                    Path(os.getenv("SANTA_CHARACTER_PATH", "characters/santa"))
                )
                inference, sender = self._dependencies()
                session = Conversation(
                    character,
                    inference,
                    store=self.store,
                    user_id=job["user_id"],
                    pending_ttl_hours=float(
                        os.getenv("PENDING_OPERATION_TTL_HOURS", "24")
                    ),
                )
                reply = session.reply(job["body"])
            except Exception as error:  # noqa: BLE001 - quarantine any inference failure
                self.logger.warning("SMS inference failed (%s)", type(error).__name__)
                self.store.fail_sms_job(job["id"], "processing", "inference")
                return True
            if not self.store.mark_sms_ready(
                job["id"], reply, self.config.allowed_numbers
            ):
                return True
        else:
            reply = job["reply"]
        reply = _SANTA_PREFIX.sub("", reply.strip())
        if _UNAPPROVED_CONTACT.search(reply):
            from holiday_characters.engine import load_character

            reply = load_character(
                Path(os.getenv("SANTA_CHARACTER_PATH", "characters/santa"))
            ).fallback
        if not self.store.begin_sms_sending(
            job["id"], reply, self.config.allowed_numbers
        ):
            return True
        try:
            _, sender = self._dependencies()
            result = sender(job["phone"], reply)
        except Exception as error:  # noqa: BLE001 - a provider outcome can be ambiguous
            self.logger.warning("SMS send outcome uncertain (%s)", type(error).__name__)
            self.store.finish_sms_job(job["id"], "uncertain", failure_kind="send")
            return True
        self.store.finish_sms_job(
            job["id"],
            "submitted",
            provider_sid=result.get("message_id"),
            provider_status=result.get("status"),
        )
        return True

    def _run(self):
        while not self.stop_event.is_set():
            try:
                processed = self.process_one()
            except Exception as error:  # noqa: BLE001 - keep the background worker alive
                self.logger.warning("SMS worker poll failed (%s)", type(error).__name__)
                processed = False
            if not processed:
                self.stop_event.wait(self.interval)
