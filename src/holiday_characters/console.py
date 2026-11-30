import argparse
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

from holiday_characters.engine import Conversation, load_character
from holiday_characters.ollama import OllamaClient


def main():
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("character", type=Path)
    args = parser.parse_args()
    character = load_character(args.character)
    client = OllamaClient(
        os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        os.getenv("OLLAMA_MODEL", "gemma3:4b"),
        float(os.getenv("OLLAMA_TIMEOUT", "120")),
    )
    session = Conversation(character, client)
    print(f"Chat with {character.name}. Type /quit or /exit to exit.")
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
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            print("Inference failed. Check Ollama connectivity and model availability.")


if __name__ == "__main__":
    main()
