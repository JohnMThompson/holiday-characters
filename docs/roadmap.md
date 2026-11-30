# Roadmap

- v0.1.0: foundation, console conversation engine, Santa persona, reusable character evaluation harness, and local quality/performance tests.
- Santa MVP: provisionally select `gemma3:4b` as the initial model. In a 24-turn persona-refined workstation comparison, Gemma's average response length was approximately 69% lower than its earlier evaluation, with zero observed truncations and stronger brevity on unseen prompts. Revisit with the evaluation harness; these observations do not establish production latency or hardware compatibility.
- Next: SQLite memory and canonical world events.
- Next: SMS/MMS provider registration, authenticated webhook, allowlist and opt-out.
- Next: seasonal scheduling, photo library, backups and monitoring.

Pileated release polling and local release-image deployment are implemented as reviewed tooling. Only published stable semantic-version releases deploy; no deployment on every commit.
