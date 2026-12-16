# Changelog

## 0.4.0 — Private Santa SMS (changes since v0.3.0)

- Add invitation-only Santa SMS enrollment, consent, persistent participant identity, and a durable sequential reply queue.
- Migrate SQLite schema v5 through v6 consent tables to v7 identity and message queue tables; keep webhook startup fail-closed unless schema v7 is explicitly initialized.
- Keep SMS disabled by default, bound queue capacity and message length, and document a controlled production readiness process without publishing or deploying this release.
- Add the Caddy `web` network alias for the existing HTTPS ingress; no new published ports or services.
- Record that provider submission is not delivery, ambiguous sends are never retried, and sender-identification, campaign, and provider opt-out behavior require live operator validation.
- On December 14, 2026, record a controlled personal-use deployment and live SMS acceptance on Pileated; this was not a public launch. See the deployment runbook for observed validation and limits.

## 0.3.0 — The North Pole (changes since v0.2.0)

- Establish the North Pole World Guidebook as the authoritative shared setting, with four canonical locations and established inhabitants, including Bernard and Pip; keep compact runtime canon aligned with it.
- Remove the stale late-November world snapshot from runtime canon.
- Add a deterministic annual calendar with a Thanksgiving-based active communication season, Central Time awareness, seasonal phases and typical daily routines.
- Generate temporary temporal context at inference time on every Santa turn. The active communication season is informational; incoming conversations remain available year-round and the application does not initiate messages.
- Keep shared canon, per-turn temporal context and private user memories separate. No database schema changes; SQLite schema v5 remains supported.

## 0.2.0 (changes since v0.1.1)

- Persist conversations, selectively authoritative memories, and non-authoritative episodic summaries in SQLite schema v5.
- Add local administrative schema initialization, database status, validated online backups, user listing, and transactional per-user deletion.
- Restrict newly created database files and backups to mode 0600 and application-created database directories to mode 0700.
- Document personal-data handling, offline backup restore, and controlled Pileated deployment and rollback.

## Unreleased

- Refine Santa's personality for timeless warmth, mature correspondence, genuine wonder, understated magic, varied conversation, and natural familiarity grounded in available context.
- Add focused deterministic prompt coverage and a reusable Gemma3:4b conversational acceptance scenario set; preserve existing inference settings and safety boundaries.
- Refine the Santa voice with traditional St. Nicholas imagery and concise examples; enforce the exact Santa emoji allowlist on generated replies and document its Unicode handling limits.
- Refine Santa's runtime examples to avoid acceptance-prompt overlap and clarify concise replies, restrained emoji use, and fictional recollection versus participant memory; add held-out conversational evaluation coverage.

## Historical changes with release attribution not established

The entries below predate the recorded v0.2.0 release, but the repository history does not establish which release first included them. Their original ordering is preserved; no version attribution is inferred.

- Select `gemma3:4b` as the provisional initial Santa model; set the console and `.env.example` defaults and document evaluation rationale and override paths.
- Refine Santa's text-message voice for shorter, emotionally responsive replies, natural endings, truthful capability disclosures, and consistent character persistence; expand varied behavioral examples.
- Add a reusable sequential Ollama character evaluation CLI, editable YAML scenarios, per-attempt telemetry, and JSON/Markdown human-review reports.
- Add unseen-prompt coverage and a documented human evaluation rubric; evaluation reports are ignored by Git.
- Add Santa's persona, permanent lore, late-November world snapshot, examples, and guardrails.
- Add backward-compatible optional character files and preliminary lexical output validation with one retry and a character-configurable fallback.
- Establish project foundation and health endpoint.
- Add configurable character engine, Ollama adapter, console, mock tests, stable Docker network and HTTP readiness check.
