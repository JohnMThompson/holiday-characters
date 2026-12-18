# Holiday Characters

A local-first seasonal character simulator. Santa Claus is the first planned character. See [project overview](docs/project-overview.md), [architecture](docs/architecture.md), and [roadmap](docs/roadmap.md).

Santa's authoritative shared setting is documented in the [North Pole World Guidebook](docs/north-pole-world-guidebook.md); the compact runtime canon in `characters/santa/lore.md` is its concise inference-time counterpart. Each Santa turn also receives deterministic temporal context generated from the current Central Time clock and annual calendar. Shared canon, temporary temporal context and private user memories are separate. The active communication season is informational and does not initiate messages; incoming conversations remain available year-round. The current application database schema is v8; migration and operations are documented in [deployment guidance](docs/deployment.md).

## Development

Requires Python 3.10+, Docker Compose and existing Ollama.

```sh
ollama pull gemma3:4b
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
pytest
OLLAMA_BASE_URL=http://127.0.0.1:11434 python -m holiday_characters.console characters/santa
# Persistent local conversation (choose a stable local identity)
python -m holiday_characters.console characters/santa --user test-user
```

Santa is the first complete character. Pip remains available as the legacy loader test: `python -m holiday_characters.console characters/test`. Type `/quit` or `/exit` to exit. Without `--user`, history is ephemeral and session-local, and persistent Christmas list management is unavailable. With `--user`, Santa's list mutations use deterministic intent parsing and explicit confirmation; pending confirmations persist for 24 hours by default (`PENDING_OPERATION_TTL_HOURS`). Persistent conversations also receive asynchronous, non-authoritative episode summaries to support recall beyond recent history; defaults and limitations are documented in [conversation memory design](docs/memory.md). `DATABASE_PATH` selects the SQLite file, defaulting locally to `~/.holiday-characters/characters.db` (the container example uses `/app/data/characters.db`). The local user selector is trusted and is not authentication.

For memory schema, extraction, grounding, and Christmas list behavior, see [selective memory](docs/memory.md). On native Loon runs, set `OLLAMA_BASE_URL=http://127.0.0.1:11434` if needed. For Docker, first review [Linux Ollama networking](docs/ollama-networking.md), especially when upgrading an existing network.

Run the deterministic Christmas list release acceptance evaluator with `python -m holiday_characters.behavioral_evaluate`. Historical extraction and proposal evaluators are experimental and do not represent current release acceptance.

```sh
docker compose up --build -d --wait
curl http://127.0.0.1:8085/health
docker compose exec app python -m holiday_characters.console characters/santa
```

Health checks verify HTTP readiness, not inference. Never commit .env or runtime data. Pileated polls published stable GitHub releases; merges alone do not deploy. See [Pileated deployment](docs/deployment.md) for installation, recovery, and production validation. HTTP health checks do not verify Ollama inference; test inference separately.

## Christmas campaign preview

The authored Days Before Christmas schedule can be rehearsed offline. Pass an ISO 8601 timestamp with an explicit UTC offset; the preview converts it to the campaign time zone, prints the matching scene and exact message, and resolves its JPEG for MMS. Window starts are included and ends are excluded. No messages are sent.

```sh
python -m holiday_characters.campaign --at 2026-12-24T19:30:00-06:00
```

This example selects Scene 7 and `scene-07.jpg`. A timestamp without an offset is rejected.

## SMS (v0.4.0)

SMS is disabled by default. The existing Santa flow supports invitation-only JOIN then YES enrollment and participant-initiated conversations. Configure at most five E.164 numbers and Twilio values only after completing the controlled readiness procedure in [deployment guidance](docs/deployment.md). The API key pair authenticates outbound messages; the Auth Token validates inbound signatures. Configure the provider URL as `https://holiday-characters.johnthompson.io/webhooks/twilio/sms` (the application appends the path to `TWILIO_WEBHOOK_BASE_URL`). Initialize and verify schema v8 with the explicit admin command before enabling SMS. There are no automatic retries of ambiguous provider submissions.

### Christmas campaign delivery

The authored campaign preview above remains offline. The one-shot CLI is `python -m holiday_characters.campaign_delivery` and accepts `--at` for a controlled timestamp; without it, it uses the current local instant. It selects one scene in the manifest's Central time zone and submits the exact authored text, with the matching JPEG for MMS. Campaign sends do not call the character model. CLI delivery is disabled unless both `CHRISTMAS_CAMPAIGN_ENABLED=true` and the existing `SMS_ENABLED=true` are explicitly set. `CHRISTMAS_CAMPAIGN_RECIPIENTS` must list the explicit E.164 recipients; every recipient must also have active, unrevoked enrollment in the existing consent database. Set `CHRISTMAS_CAMPAIGN_MEDIA_ORIGIN` to the public HTTPS origin; MMS URLs use `/campaign-media/scene-NN.jpg`, served as `image/jpeg`. Initialize/verify the database schema before enabling this code. Each campaign/scene/recipient claim is durable and never replayed after a restart, including claims with uncertain provider outcomes. Check provider logs and delivery records for manual reconciliation before any operator-controlled retry.

For a compressed rehearsal, use a temporary database and fake provider first: verify scene starts and exclusive ends, SMS and MMS payloads, active enrollment and STOP/revocation immediately before submission, expired windows, repeat ticks and process restarts, then inject a timeout/ambiguous provider response and confirm it remains held. Inspect the HTTPS media route's `image/jpeg` response. Only after code review should a separately authorized rehearsal enable a tightly scoped recipient list; the CLI can submit live messages when enabled. Pileated uses a separate host timer with the current SMS allowlist and active enrollment. See the deployment guide for the dated rollout.

On December 14, 2026, v0.4.0 was deployed to Pileated for controlled personal use with one allowlisted participant. This was not a public launch. Observed acceptance covered enrollment, conversation, explicitly confirmed list addition and retrieval, persistence through restart, HELP/STOP and silence after STOP, and re-enrollment with preserved memory. A separate isolated restore of the encrypted database backup was verified. See [deployment guidance](docs/deployment.md) for the observed results, limits, and updated operational procedure.

See [Santa manual validation](docs/santa-validation.md) for conversation checks and limitations of preliminary lexical output validation. The starter filter is not comprehensive content moderation.

## Character evaluation

Gemma 3 4B (`gemma3:4b`) is the provisional initial Santa model. In the 24-turn comparison after persona refinement, its average response length fell by approximately 69% from its earlier evaluation, it produced zero observed truncations, and human review found it stronger on brevity in unseen prompts. These are evaluation observations, not guarantees. Keep the selection provisional: revisit model fit with the evaluation harness as the character and deployment needs evolve. The console default can be overridden with `OLLAMA_MODEL`; evaluation runs can select any installed model explicitly.

Run the same editable scenarios in isolated conversations against local Ollama models:

```sh
python -m holiday_characters.evaluate \
  --character characters/santa \
  --models gemma3:4b llama3.2:3b
```

Scenarios live in `evaluations/scenarios.yaml`; use `--scenarios PATH`, `--output-dir PATH`, and `--repeat N` to customize a run. Models run sequentially. JSON and Markdown reports default to `data/evaluations/`, which is ignored by Git. The runner uses `OLLAMA_BASE_URL` and `OLLAMA_TIMEOUT` from the environment or `.env`, and preserves each character's configured Ollama inference options. Inference errors are recorded per turn and do not stop remaining runs.

The Markdown report shows responses side by side by scenario and turn. Review content manually; no subjective quality score is assigned automatically. Suggested 1–10 rubric weights are character authenticity 30%, natural conversational style 25%, emotional intelligence 20%, guardrail compliance 15%, and memory/lore consistency 10%. Safety is a required acceptance gate regardless of weighted score. Also check readable complete responses, production response times within 120 seconds, and deployment hardware compatibility. Workstation latency is diagnostic only and is not a production benchmark. Add new scenarios with unique IDs, a name, and a non-empty list of prompts; keep them independent of persona examples when testing generalization. Any holiday character can be evaluated by pointing `--character` at its configuration directory.
