# Holiday Characters

A local-first seasonal character simulator. Santa Claus is the first planned character. See [project overview](docs/project-overview.md), [architecture](docs/architecture.md), and [roadmap](docs/roadmap.md).

## Development

Requires Python 3.10+, Docker Compose and existing Ollama.

```sh
ollama pull qwen2.5:3b
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
pytest
OLLAMA_BASE_URL=http://127.0.0.1:11434 python -m holiday_characters.console characters/test
```

The test character is Pip. Type /quit to exit. History is session-local and limited to six recent exchanges. No messages are persisted.

For Docker, first review [Linux Ollama networking](docs/ollama-networking.md), especially when upgrading an existing network.

```sh
docker compose up --build -d --wait
curl http://127.0.0.1:8085/health
docker compose exec app python -m holiday_characters.console characters/test
```

Health checks verify HTTP readiness, not inference. Never commit .env or runtime data. Deploy only approved milestone releases to Pileated; deployment automation is deferred.
