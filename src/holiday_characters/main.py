from dataclasses import dataclass

from fastapi import FastAPI, Request, Response

from holiday_characters.sms import SMSConfig, SMSConfigurationError, signature_is_valid

app = FastAPI(title="Holiday Characters")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@dataclass(frozen=True)
class InboundSMS:
    message_sid: str
    sender: str
    recipient: str
    body: str
    media_count: int
    opt_out_type: str | None = None


def parse_inbound_message(params: dict[str, str]) -> InboundSMS:
    """Extract the Twilio fields needed by the future inbound integration."""
    try:
        media_count = int(params.get("NumMedia", "0"))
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
    """Validate Twilio's signature and acknowledge without processing the SMS."""
    try:
        config = SMSConfig.from_env()
    except SMSConfigurationError:
        return Response(status_code=503)
    if not config.enabled:
        return Response(status_code=404)

    # Twilio signs the submitted form fields. Avoid interpreting fields until
    # signature validation succeeds, and use the externally visible URL because
    # the application may sit behind a reverse proxy.
    params = dict(await request.form())
    signature = request.headers.get("X-Twilio-Signature")
    public_url = config.webhook_base_url.rstrip("/") + "/webhooks/twilio/sms"
    if not signature_is_valid(public_url, params, signature, config.auth_token):
        return Response(status_code=403)
    try:
        parse_inbound_message(params)
    except ValueError:
        return Response(status_code=400)
    return Response(
        content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>',
        media_type="application/xml",
    )
