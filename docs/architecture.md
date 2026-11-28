# Architecture

Python 3.10+, FastAPI, SQLite, Docker Compose and existing Ollama with qwen2.5:3b. Develop on Loon; deploy approved milestone releases to Pileated. Share inference with HOID, never conversation data. Separate channel adapters, character engine, world state, persistence and inference. Keep provider credentials and user data outside Git. Authenticate future webhooks, deduplicate events, allowlist senders and support opt-out. Bind development HTTP to loopback. Deployment automation is deferred; avoid persistent public-repository runners on Pileated.
