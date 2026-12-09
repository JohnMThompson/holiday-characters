# Changelog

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

- No unreleased entries.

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
