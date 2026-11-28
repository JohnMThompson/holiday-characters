# Holiday Characters

A local-first seasonal character simulator. Santa Claus is the first character. See [project overview](docs/project-overview.md), [architecture](docs/architecture.md), and [roadmap](docs/roadmap.md).

## Development on Loon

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
docker compose up --build -d
curl http://127.0.0.1:8085/health
```

Expected health response: `{"status":"ok"}`. Stop with `docker compose down` (preserves named volume). This foundation does not yet call Ollama. The container host alias requires Ollama to listen on a reachable host interface; verify connectivity in the next PR without exposing Ollama publicly. For native development use `http://127.0.0.1:11434` as the Ollama URL. Configuration variables are reserved for upcoming functionality. Never commit `.env` or runtime data.

Deploy only approved milestone releases to Pileated; deployment automation is deferred.
