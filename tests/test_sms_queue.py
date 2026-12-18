import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from types import SimpleNamespace

import httpx
from twilio.request_validator import RequestValidator

from holiday_characters import admin, main
from holiday_characters.storage import ConversationStore

PHONE = "+15551234567"
OTHER = "+15557654321"
ACCOUNT = "AC" + "a" * 32
SERVICE = "MG" + "b" * 32


def active_store(path):
    store = ConversationStore(path)
    store.initialize()
    store.sms_transition(
        PHONE, "SM" + "a" * 32, "join", confirmation="2999-01-01T00:00:00+00:00"
    )
    store.sms_transition(PHONE, "SM" + "b" * 32, "yes")
    return store


def test_sms_queue_deduplicates_persists_identity_and_quarantines_ambiguity(tmp_path):
    store = active_store(tmp_path / "sms-queue.db")
    sid = "SM" + "c" * 32
    assert store.enqueue_sms(PHONE, sid, "Hello Santa", (PHONE,)) == "queued"
    user_id = store.sms_identity_user(PHONE)
    assert user_id and len(user_id) == 36
    assert store.enqueue_sms(PHONE, sid, "Hello Santa", (PHONE,)) == "duplicate"
    job = store.claim_sms_job()
    assert job["state"] == "queued"
    assert job["user_id"] == user_id
    # Simulate a crash during inference: the next claim quarantines it.
    assert store.claim_sms_job() is None
    with store.connect() as db:
        row = db.execute(
            "SELECT state,failure_kind FROM sms_jobs WHERE message_sid=?", (sid,)
        ).fetchone()
    assert tuple(row) == ("uncertain", "worker_restart")


def test_concurrent_webhook_replay_is_atomically_deduplicated(tmp_path):
    store = active_store(tmp_path / "atomic.db")
    sid = "SM" + "f" * 32
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: store.enqueue_sms(PHONE, sid, "hello", (PHONE,)),
                range(2),
            )
        )
    assert sorted(results) == ["duplicate", "queued"]
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 1


def test_concurrent_consent_revocation_cannot_leave_an_eligible_job(tmp_path):
    store = active_store(tmp_path / "revocation-race.db")
    sid = "SM" + "c" * 32
    with ThreadPoolExecutor(max_workers=2) as pool:
        enqueue = pool.submit(store.enqueue_sms, PHONE, sid, "hello", (PHONE,))
        revoke = pool.submit(store.sms_transition, PHONE, "SM" + "d" * 32, "stop")
        result = enqueue.result()
        revoke.result()
    with store.connect() as db:
        job = db.execute(
            "SELECT state FROM sms_jobs WHERE message_sid=?", (sid,)
        ).fetchone()
    assert result in {"queued", "ineligible"}
    assert job is None or job[0] == "cancelled"
    assert not store.sms_is_eligible(PHONE, (PHONE,))


def test_revocation_at_atomic_send_transition_cannot_call_sender(tmp_path):
    from threading import Event, Thread

    from holiday_characters.main import SMSConversationWorker

    store = active_store(tmp_path / "send-boundary.db")
    sid = "SM" + "c" * 32
    assert store.enqueue_sms(PHONE, sid, "hello", (PHONE,)) == "queued"
    queued = store.claim_sms_job()
    store.update_sms_job(queued["id"], "ready", reply="A warm reply.")
    transition_entered, allow_transition = Event(), Event()
    original_transition = store.begin_sms_sending

    def pause_before_atomic_transition(job_id, reply, allowlist):
        transition_entered.set()
        assert allow_transition.wait(5)
        return original_transition(job_id, reply, allowlist)

    store.begin_sms_sending = pause_before_atomic_transition
    sent = []
    worker = SMSConversationWorker(
        store,
        SimpleNamespace(allowed_numbers=(PHONE,)),
        inference=object(),
        sender=lambda *args: sent.append(args),
    )
    thread = Thread(target=worker.process_one)
    thread.start()
    assert transition_entered.wait(5)
    store.sms_transition(PHONE, "SM" + "d" * 32, "stop")
    allow_transition.set()
    thread.join(5)
    assert not thread.is_alive()
    assert sent == []
    with store.connect() as db:
        state = db.execute(
            "SELECT state FROM sms_jobs WHERE message_sid=?", (sid,)
        ).fetchone()[0]
    assert state == "cancelled"


def test_processing_to_ready_and_send_completion_cannot_resurrect_cancelled_jobs(
    tmp_path,
):
    store = active_store(tmp_path / "no-resurrection.db")
    sid = "SM" + "e" * 32
    assert store.enqueue_sms(PHONE, sid, "hello", (PHONE,)) == "queued"
    processing = store.claim_sms_job()
    store.sms_transition(PHONE, "SM" + "f" * 32, "stop")
    assert not store.mark_sms_ready(processing["id"], "stale reply", (PHONE,))
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT state FROM sms_jobs WHERE message_sid=?", (sid,)
            ).fetchone()[0]
            == "cancelled"
        )

    # Also enforce state-guarded completion when a job is cancelled externally.
    store.sms_transition(
        PHONE, "SM" + "1" * 32, "join", confirmation="2999-01-01T00:00:00+00:00"
    )
    store.sms_transition(PHONE, "SM" + "2" * 32, "yes")
    next_sid = "SM" + "3" * 32
    assert store.enqueue_sms(PHONE, next_sid, "hello again", (PHONE,)) == "queued"
    next_job = store.claim_sms_job()
    store.mark_sms_ready(next_job["id"], "reply", (PHONE,))
    assert store.begin_sms_sending(next_job["id"], "reply", (PHONE,))
    with store.connect() as db:
        db.execute(
            "UPDATE sms_jobs SET state='cancelled' WHERE message_sid=?", (next_sid,)
        )
    assert not store.finish_sms_job(
        next_job["id"], "submitted", provider_sid="SMout", provider_status="queued"
    )
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT state FROM sms_jobs WHERE message_sid=?", (next_sid,)
            ).fetchone()[0]
            == "cancelled"
        )


def test_sms_revocation_invalidates_queued_work_but_preserves_block(tmp_path):
    store = active_store(tmp_path / "sms-revoke.db")
    assert store.enqueue_sms(PHONE, "SM" + "d" * 32, "Hello", (PHONE,)) == "queued"
    store.sms_transition(PHONE, "SM" + "e" * 32, "provider_stop")
    with store.connect() as db:
        row = db.execute("SELECT state FROM sms_jobs").fetchone()
        state = db.execute(
            "SELECT state FROM sms_consent WHERE phone=?", (PHONE,)
        ).fetchone()[0]
    assert row[0] == "cancelled"
    assert state == "blocked"
    assert not store.sms_is_eligible(PHONE, (PHONE,))


def _configure(monkeypatch, path):
    for name, value in {
        "SMS_ENABLED": "true",
        "SMS_ALLOWED_NUMBERS": f"{PHONE},{OTHER}",
        "TWILIO_ACCOUNT_SID": ACCOUNT,
        "TWILIO_API_KEY_SID": "SK" + "c" * 32,
        "TWILIO_API_KEY_SECRET": "secret",
        "TWILIO_AUTH_TOKEN": "auth-token",
        "TWILIO_MESSAGING_SERVICE_SID": SERVICE,
        "TWILIO_WEBHOOK_BASE_URL": "https://sms.example.test",
        "DATABASE_PATH": str(path),
    }.items():
        monkeypatch.setenv(name, value)


def _active(store, phone, sid_seed="f"):
    store.sms_transition(
        phone, "SM" + sid_seed * 32, "join", confirmation="2999-01-01T00:00:00+00:00"
    )
    store.sms_transition(phone, "SM" + chr(ord(sid_seed) + 1) * 32, "yes")


def test_signed_http_enqueues_acknowledges_without_inference_and_deduplicates_restart(
    tmp_path, monkeypatch
):
    path = tmp_path / "signed.db"
    _configure(monkeypatch, path)
    store = ConversationStore(path)
    store.initialize()
    _active(store, PHONE)
    data = {
        "AccountSid": ACCOUNT,
        "MessagingServiceSid": SERVICE,
        "MessageSid": "SM" + "9" * 32,
        "From": PHONE,
        "To": "+15550000000",
        "Body": "I wish for a telescope",
        "NumMedia": "0",
    }

    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="https://sms.example.test",
        ) as client:
            signature = RequestValidator("auth-token").compute_signature(
                "https://sms.example.test/webhooks/twilio/sms", data
            )
            return await client.post(
                "/webhooks/twilio/sms",
                data=data,
                headers={"X-Twilio-Signature": signature},
            )

    first = asyncio.run(send())
    restarted_store = ConversationStore(path)
    second = asyncio.run(send())
    assert first.status_code == second.status_code == 200
    assert first.text == '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
    with restarted_store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 1
        job = db.execute("SELECT state,body FROM sms_jobs").fetchone()
    assert tuple(job) == ("queued", "I wish for a telescope")

    async def oversized():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="https://sms.example.test",
        ) as client:
            return await client.post(
                "/webhooks/twilio/sms", content=b"x" * (main.MAX_WEBHOOK_BYTES + 1)
            )

    assert asyncio.run(oversized()).status_code == 413

    data.update(
        MessageSid="SM" + "a" * 32,
        Body="A picture for Santa",
        NumMedia="1",
        MediaUrl0="https://media.example.test/image.jpg",
        MediaContentType0="image/jpeg",
    )
    mms = asyncio.run(send())
    assert mms.status_code == 200
    with restarted_store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 1

    data.pop("MediaUrl0")
    data.pop("MediaContentType0")
    monkeypatch.setenv("SMS_MAX_PENDING", "1")
    data.update(
        MessageSid="SM" + "b" * 32,
        Body="A valid message when busy",
        NumMedia="0",
    )
    full = asyncio.run(send())
    assert full.status_code == 200
    assert "Santa's inbox is full just now" in full.text
    assert "send your message again in a little while" in full.text
    with restarted_store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 1

    monkeypatch.setenv("SMS_MAX_PENDING", "20")
    monkeypatch.setenv("SMS_MAX_BODY_LENGTH", "8")
    data.update(MessageSid="SM" + "c" * 32, Body="This is too long")
    invalid = asyncio.run(send())
    assert invalid.status_code == 200
    assert "message is too long" in invalid.text
    with restarted_store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 1


def test_schema6_migration_preserves_conversation_and_consent(tmp_path):
    path = tmp_path / "schema6.db"
    store = active_store(path)
    user_id = "long-lived-user"
    conversation_id, _, sequence = store.open_conversation_snapshot(user_id, "santa")
    store.append_turn(conversation_id, sequence, "hello", "Ho ho ho!", [])
    with store.connect() as db:
        db.execute(
            "INSERT INTO sms_consent_events(phone,event_type,occurred_at,message_sid) VALUES(?,?,?,?)",
            (PHONE, "previous", "now", "SM" + "g" * 32),
        )
        db.execute("DROP TABLE sms_jobs")
        db.execute("DROP TABLE sms_identities")
        db.execute("PRAGMA user_version=6")
    store.initialize()
    with store.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 8
        assert (
            db.execute(
                "SELECT state FROM sms_consent WHERE phone=?", (PHONE,)
            ).fetchone()[0]
            == "active"
        )
        assert (
            db.execute(
                "SELECT content FROM messages WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0]
            == "hello"
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM sms_consent_events WHERE message_sid=?",
                ("SM" + "g" * 32,),
            ).fetchone()[0]
            == 1
        )


def test_two_participants_isolated_and_identity_survives_reenrollment(tmp_path):
    store = ConversationStore(tmp_path / "isolated.db")
    store.initialize()
    _active(store, PHONE)
    _active(store, OTHER, "h")
    assert (
        store.enqueue_sms(PHONE, "SM" + "1" * 32, "private one", (PHONE, OTHER))
        == "queued"
    )
    assert (
        store.enqueue_sms(OTHER, "SM" + "2" * 32, "private two", (PHONE, OTHER))
        == "queued"
    )
    first_id = store.sms_identity_user(PHONE)
    other_id = store.sms_identity_user(OTHER)
    assert first_id != other_id
    first_conversation, _, sequence = store.open_conversation_snapshot(
        first_id, "santa"
    )
    other_conversation, _, _ = store.open_conversation_snapshot(other_id, "santa")
    store.append_turn(first_conversation, sequence, "private one", "answer one", [])
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT content FROM messages WHERE conversation_id=?",
                (other_conversation,),
            ).fetchall()
            == []
        )
    store.sms_transition(PHONE, "SM" + "3" * 32, "stop")
    store.sms_transition(
        PHONE, "SM" + "4" * 32, "join", confirmation="2999-01-01T00:00:00+00:00"
    )
    store.sms_transition(PHONE, "SM" + "5" * 32, "yes")
    assert (
        store.enqueue_sms(PHONE, "SM" + "6" * 32, "again", (PHONE, OTHER)) == "queued"
    )
    assert store.sms_identity_user(PHONE) == first_id
    assert store.sms_identity_user(OTHER) == other_id


def test_active_yes_and_natural_confirmation_are_deterministic(tmp_path):
    from pathlib import Path

    from holiday_characters.engine import Conversation, load_character

    store = active_store(tmp_path / "dialogue.db")
    session = Conversation(
        load_character(Path("characters/santa")),
        object(),
        store=store,
        user_id=store.sms_identity_user(PHONE) or "dialogue-user",
    )
    question = session.reply("I want a telescope for Christmas")
    assert "Shall I add" in question
    assert "Reply YES" not in question
    assert session.reply("Yes please, Santa!").startswith("Done!")
    from holiday_characters.memory import current_christmas_season

    season = current_christmas_season(date.today())
    assert len(store.christmas_wishes(session.conversation_id, season)) == 1
    next_question = session.reply("I want a microscope for Christmas")
    assert "Shall I add" in next_question
    assert session.reply("No thanks, Santa").startswith("All right")
    assert len(store.christmas_wishes(session.conversation_id, season)) == 1
    assert session._confirmation_response('"Yes, please."') == "interrupt"
    assert session._confirmation_response("Maybe, but only tomorrow") == "uncertain"


def test_worker_ready_recovery_prefix_stripping_and_reenrollment_revocation(
    tmp_path, monkeypatch
):
    from threading import Event, Thread

    from holiday_characters import engine
    from holiday_characters.main import SMSConversationWorker

    store = active_store(tmp_path / "worker.db")
    sid = "SM" + "7" * 32
    assert store.enqueue_sms(PHONE, sid, "hello", (PHONE,)) == "queued"
    queued = store.claim_sms_job()
    store.update_sms_job(
        queued["id"],
        "ready",
        reply="  Holiday Characters   –  Santa Claus : Santa: A warm reply.  ",
    )
    sent = []
    worker = SMSConversationWorker(
        store,
        SimpleNamespace(allowed_numbers=(PHONE,)),
        inference=object(),
        sender=lambda phone, body: (
            sent.append((phone, body)) or {"message_id": "SMout", "status": "queued"}
        ),
    )
    assert worker.process_one()
    assert sent == [(PHONE, "A warm reply.")]

    # Even after restart, arbitrary model links/phone numbers become the configured fallback.
    second = store.enqueue_sms(PHONE, "SM" + "9" * 32, "hello again", (PHONE,))
    assert second == "queued"
    queued = store.claim_sms_job()
    store.update_sms_job(queued["id"], "ready", reply="Visit https://example.test")
    assert worker.process_one()
    assert (
        sent[-1][1]
        == "Goodness gracious! Let's keep our conversation kind and cheerful."
    )
    assert store.enqueue_sms(PHONE, "SM" + "c" * 32, "one more", (PHONE,)) == "queued"
    queued = store.claim_sms_job()
    store.update_sms_job(queued["id"], "ready", reply="Call me at 555-123-4567")
    assert worker.process_one()
    assert (
        sent[-1][1]
        == "Goodness gracious! Let's keep our conversation kind and cheerful."
    )

    entered, release = Event(), Event()

    class BlockingConversation:
        def __init__(self, *args, **kwargs):
            pass

        def reply(self, _body):
            entered.set()
            assert release.wait(5)
            return "A stale reply."

    monkeypatch.setattr(engine, "Conversation", BlockingConversation)
    monkeypatch.setattr(
        engine,
        "load_character",
        lambda _path: SimpleNamespace(fallback="Safe fallback."),
    )
    second_sid = "SM" + "8" * 32
    sent_before_revoke = len(sent)
    assert (
        store.enqueue_sms(PHONE, second_sid, "during inference", (PHONE,)) == "queued"
    )
    t = Thread(target=worker.process_one)
    t.start()
    assert entered.wait(5)
    admin.revoke_sms(store.path, PHONE, True)
    store.sms_transition(
        PHONE, "SM" + "1" * 32, "join", confirmation="2999-01-01T00:00:00+00:00"
    )
    store.sms_transition(PHONE, "SM" + "2" * 32, "yes")
    release.set()
    t.join(5)
    assert not t.is_alive()
    assert len(sent) == sent_before_revoke
    with store.connect() as db:
        state = db.execute(
            "SELECT state FROM sms_jobs WHERE message_sid=?", (second_sid,)
        ).fetchone()[0]
    assert state == "cancelled"


def test_mms_input_queue_bounds_and_user_deletion(tmp_path, monkeypatch):
    path = tmp_path / "bounds.db"
    _configure(monkeypatch, path)
    store = active_store(path)
    assert (
        store.enqueue_sms(PHONE, "SM" + "e" * 32, "queued body", (PHONE,)) == "queued"
    )
    assert (
        store.enqueue_sms(PHONE, "SM" + "c" * 32, "x" * 10, (PHONE,), max_body=5)
        == "invalid"
    )
    assert (
        store.enqueue_sms(PHONE, "SM" + "d" * 32, "one", (PHONE,), max_pending=0)
        == "full"
    )
    # MMS payloads are rejected by the authenticated webhook before enqueue; the existing parser
    # tests cover malformed media metadata, while ordinary media never gets passed to inference.
    user_id = store.sms_identity_user(PHONE)
    assert user_id
    admin.delete_user(path, user_id, True)
    assert store.sms_identity_user(PHONE) is None
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sms_jobs").fetchone()[0] == 0
        assert (
            db.execute(
                "SELECT COUNT(*) FROM sms_consent WHERE phone=?", (PHONE,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT phone FROM sms_consent_events WHERE message_sid=?",
                ("SM" + "e" * 32,),
            ).fetchone()[0]
            == ""
        )


def test_delete_identity_keeps_provider_block_and_message_replay_guard(tmp_path):
    path = tmp_path / "delete-blocked.db"
    store = ConversationStore(path)
    store.initialize()
    stop_sid = "SM" + "d" * 32
    store.sms_transition(OTHER, stop_sid, "provider_stop")
    with store.connect() as db:
        db.execute(
            "INSERT INTO users(id,created_at) VALUES('deleted-participant','now')"
        )
        db.execute(
            "INSERT INTO sms_identities(phone,user_id,created_at,updated_at) VALUES(?,?,?,?)",
            (OTHER, "deleted-participant", "now", "now"),
        )
    assert admin.delete_user(path, "deleted-participant", True) == 0
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT state FROM sms_consent WHERE phone=?", (OTHER,)
            ).fetchone()[0]
            == "blocked"
        )
        assert (
            db.execute(
                "SELECT COUNT(*) FROM sms_consent_events WHERE message_sid=?",
                (stop_sid,),
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT phone FROM sms_consent_events WHERE message_sid=?", (stop_sid,)
            ).fetchone()[0]
            == ""
        )
    assert store.sms_transition(OTHER, stop_sid, "provider_stop") == "duplicate"


def test_send_failure_is_uncertain_and_never_retried(tmp_path):
    from holiday_characters.main import SMSConversationWorker

    store = active_store(tmp_path / "send-failure.db")
    sid = "SM" + "e" * 32
    assert store.enqueue_sms(PHONE, sid, "hello", (PHONE,)) == "queued"
    calls = []

    def fail_send(_phone, _body):
        calls.append(1)
        raise TimeoutError

    worker = SMSConversationWorker(
        store,
        SimpleNamespace(allowed_numbers=(PHONE,)),
        inference=object(),
        sender=fail_send,
    )
    # Persist a ready reply to isolate provider failure from inference.
    queued = store.claim_sms_job()
    store.update_sms_job(queued["id"], "ready", reply="A reply.")
    assert worker.process_one()
    assert worker.process_one() is False
    with store.connect() as db:
        row = db.execute(
            "SELECT state,failure_kind FROM sms_jobs WHERE message_sid=?", (sid,)
        ).fetchone()
    assert tuple(row) == ("uncertain", "send")
    assert len(calls) == 1


def test_empty_worker_sends_no_unsolicited_welcome(tmp_path):
    from holiday_characters.main import SMSConversationWorker

    store = active_store(tmp_path / "no-welcome.db")
    sent = []
    worker = SMSConversationWorker(
        store,
        SimpleNamespace(allowed_numbers=(PHONE,)),
        inference=object(),
        sender=lambda *args: sent.append(args),
    )
    assert worker.process_one() is False
    assert sent == []


def test_application_lifecycle_starts_and_stops_sms_worker(tmp_path, monkeypatch):
    path = tmp_path / "lifespan.db"
    active_store(path)
    _configure(monkeypatch, path)
    config = SimpleNamespace(enabled=True, allowed_numbers=(PHONE,))
    monkeypatch.setattr(main.SMSConfig, "from_env", lambda: config)
    calls = []

    class Worker:
        def __init__(self, _store, _config):
            pass

        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")

    monkeypatch.setattr(main, "SMSConversationWorker", Worker)

    async def lifecycle():
        async with main.lifespan(main.app):
            assert calls == ["start"]

    asyncio.run(lifecycle())
    assert calls == ["start", "stop"]


def test_enabled_sms_lifespan_fails_closed_without_schema7(tmp_path, monkeypatch):
    import pytest

    path = tmp_path / "schema5.db"
    store = ConversationStore(path)
    store.initialize()
    with store.connect() as connection:
        connection.execute("PRAGMA user_version=5")
    monkeypatch.setenv("DATABASE_PATH", str(path))
    monkeypatch.setattr(
        main.SMSConfig, "from_env", lambda: main.SMSConfig(enabled=True)
    )
    with pytest.raises(Exception, match="requires SQLite schema version 8"):

        async def lifecycle():
            async with main.lifespan(main.app):
                pass

        asyncio.run(lifecycle())


def test_worker_processes_turns_sequentially_with_persistent_context(tmp_path):
    from holiday_characters.main import SMSConversationWorker

    store = active_store(tmp_path / "sequential.db")
    assert (
        store.enqueue_sms(PHONE, "SM" + "c" * 32, "I found a snow globe", (PHONE,))
        == "queued"
    )
    assert (
        store.enqueue_sms(PHONE, "SM" + "d" * 32, "Do you remember it?", (PHONE,))
        == "queued"
    )

    class ContextInference:
        def __init__(self):
            self.requests = []

        def chat(self, messages, _options):
            self.requests.append(messages)
            return "Ho ho ho! That sounds delightful."

    inference = ContextInference()
    replies = []
    worker = SMSConversationWorker(
        store,
        SimpleNamespace(allowed_numbers=(PHONE,)),
        inference=inference,
        sender=lambda _phone, body: (
            replies.append(body) or {"message_id": "SMout", "status": "queued"}
        ),
    )
    assert worker.process_one()
    assert worker.process_one()
    assert replies == ["Ho ho ho! That sounds delightful."] * 2
    assert len(inference.requests) == 2
    assert any(
        message["role"] == "user" and message["content"] == "I found a snow globe"
        for message in inference.requests[1]
    )
