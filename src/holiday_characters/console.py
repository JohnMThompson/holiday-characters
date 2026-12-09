import argparse
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

from holiday_characters.engine import Conversation, load_character
from holiday_characters.episodic import enabled, shared_worker
from holiday_characters.ollama import OllamaClient
from holiday_characters.storage import ConversationStore, StorageError


def main():
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("character", type=Path)
    parser.add_argument(
        "--user", help="Stable local user identifier for persistent history"
    )
    args = parser.parse_args()
    character = load_character(args.character)
    client = OllamaClient(
        os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        os.getenv("OLLAMA_MODEL", "gemma3:4b"),
        float(os.getenv("OLLAMA_TIMEOUT", "120")),
    )
    try:
        store = None
        if args.user:
            store = ConversationStore(
                os.getenv(
                    "DATABASE_PATH",
                    str(Path.home() / ".holiday-characters" / "characters.db"),
                )
            )
        session = (
            Conversation(
                character,
                client,
                store=store,
                user_id=args.user,
                pending_ttl_hours=float(os.getenv("PENDING_OPERATION_TTL_HOURS", "24")),
            )
            if args.user
            else Conversation(character, client)
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Could not open conversation database: {type(error).__name__}: {error}")
        return 2
    mode = "persistent" if args.user else "ephemeral"
    print(f"Chat with {character.name} ({mode}). Type /quit or /exit to exit.")
    worker = shared_worker(store, client) if store is not None and enabled() else None
    if worker:
        worker.start()
    try:
        while True:
            try:
                message = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if message in {"/quit", "/exit"}:
                break
            if not message:
                continue
            try:
                print(f"{character.name}: {session.reply(message)}")
            except StorageError as error:
                print(f"Conversation database error: {error}")
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                print(
                    "Inference failed. Check Ollama connectivity and model availability."
                )
    finally:
        if worker:
            worker.stop()


if __name__ == "__main__":
    main()
