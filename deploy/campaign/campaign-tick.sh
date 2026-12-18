#!/bin/bash
set -euo pipefail

exec /usr/bin/docker exec -i holiday-characters-app-1 python - <<'PY'
import json
from datetime import datetime, timezone

from holiday_characters.campaign_delivery import deliver_tick
from holiday_characters.sms import SMSConfig
from holiday_characters.storage import ConversationStore

config = SMSConfig.from_env()
if not config.enabled:
    raise SystemExit("Campaign tick stopped: SMS is disabled.")

store = ConversationStore("/app/data/characters.db")
recipients = tuple(
    phone for phone in config.allowed_numbers
    if store.sms_is_eligible(phone, config.allowed_numbers)
)
if not recipients:
    print("No approved recipients with active enrollment.")
    raise SystemExit(0)

result = deliver_tick(
    datetime.now(timezone.utc),
    store=store,
    recipients=recipients,
    enabled=True,
    media_origin="https://holiday-characters.johnthompson.io",
)
print(json.dumps(result, sort_keys=True))
if result["uncertain"]:
    raise SystemExit("Campaign submission uncertain. Check Twilio before taking action.")
PY
