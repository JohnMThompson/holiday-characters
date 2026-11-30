# Changelog

## Unreleased

- Add separate Pileated production Compose configuration, stable-release polling deployment, systemd service/timer templates, deployment tests, and installation/recovery documentation.

- Select `gemma3:4b` as the provisional initial Santa model; set the console and `.env.example` defaults and document evaluation rationale and override paths.
- Refine Santa's text-message voice for shorter, emotionally responsive replies, natural endings, truthful capability disclosures, and consistent character persistence; expand varied behavioral examples.
- Add a reusable sequential Ollama character evaluation CLI, editable YAML scenarios, per-attempt telemetry, and JSON/Markdown human-review reports.
- Add unseen-prompt coverage and a documented human evaluation rubric; evaluation reports are ignored by Git.
- Add Santa's persona, permanent lore, late-November world snapshot, examples, and guardrails.
- Add backward-compatible optional character files and preliminary lexical output validation with one retry and a character-configurable fallback.
- Establish project foundation and health endpoint.
- Add configurable character engine, Ollama adapter, console, mock tests, stable Docker network and HTTP readiness check.
