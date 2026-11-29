from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import yaml


@dataclass(frozen=True)
class Character:
    name: str
    persona: str
    world: str
    options: dict = field(default_factory=dict)


def load_character(directory: Path) -> Character:
    config = yaml.safe_load((directory / "config.yaml").read_text(encoding="utf-8"))
    return Character(
        name=config["name"],
        persona=(directory / "persona.md").read_text(encoding="utf-8"),
        world=(directory / "world.md").read_text(encoding="utf-8"),
        options=config.get("options", {}),
    )


class Inference(Protocol):
    def chat(self, messages: list[dict[str, str]], options: dict) -> str: ...


class Conversation:
    def __init__(self, character: Character, inference: Inference):
        self.character = character
        self.inference = inference
        self.history: list[dict[str, str]] = []

    def reply(self, message: str) -> str:
        if not message.strip():
            raise ValueError("Message cannot be empty")
        system = (
            f"Character: {self.character.name}\n"
            f"{self.character.persona}\n"
            f"Canonical world state:\n{self.character.world}"
        )
        user = {"role": "user", "content": message.strip()}
        messages = [{"role": "system", "content": system}, *self.history, user]
        answer = self.inference.chat(messages, self.character.options).strip()
        if not answer:
            raise ValueError("Empty model response")
        self.history = [
            *self.history,
            user,
            {"role": "assistant", "content": answer},
        ][-12:]
        return answer
