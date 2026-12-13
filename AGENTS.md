# Agent instructions

## Product philosophy

Experience first. Architecture exists to support the vision.

Holiday Characters creates personal correspondence with beloved fictional characters. Participants should experience the character, not the machinery. Natural dialogue, continuity, warmth, restraint and reliability take precedence over technical sophistication. Keep service enrollment and compliance distinct from character dialogue. Disclose truthfully that the character is AI-generated during enrollment and whenever asked. Never imply actual supernatural identity when asked directly.

Develop and test on Loon. Never deploy to Pileated without an approved milestone release. Use feature branches and PRs. Keep secrets, phone numbers, transcripts and runtime databases out of Git. Use environment variables and document changes in .env.example. Keep character logic independent of messaging and Ollama adapters. Run Ruff and pytest before requesting review. Do not change HOID configuration. Report untested behavior and blockers.
