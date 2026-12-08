"""Local deterministic acceptance evaluation for confirmation-based Christmas lists."""

import argparse
import json
import tempfile
from datetime import date
from pathlib import Path

from holiday_characters.engine import Conversation, load_character
from holiday_characters.storage import ConversationStore


class _NoInference:
    def __init__(self):
        self.calls = []

    def chat(self, messages, options):
        self.calls.append(messages)
        return "Let's talk about something cheerful."


class _ScriptedInference:
    def __init__(self, answers):
        self.answers = iter(answers)
        self.calls = []

    def chat(self, messages, options):
        self.calls.append(messages)
        return next(self.answers, "A cheerful answer.")


def run_evaluation() -> dict:
    cases = []
    with tempfile.TemporaryDirectory(prefix="holiday-behavior-") as directory:
        store = ConversationStore(Path(directory) / "evaluation.db")
        inference = _NoInference()
        santa = load_character(Path("characters/santa"))
        session = Conversation(
            santa, inference, store, "evaluation-user", lambda: date(2026, 12, 1)
        )

        proposal = session.reply("I'd like a telescope for Christmas")
        cases.append(
            (
                "mutation_requires_confirmation",
                "Shall I add" in proposal
                and not store.christmas_wishes(session.conversation_id, 2026),
            )
        )
        session.reply("Maybe")
        cases.append(
            (
                "uncertainty_does_not_mutate",
                not store.christmas_wishes(session.conversation_id, 2026)
                and store.active_pending(session.conversation_id) is not None,
            )
        )
        session.reply("Yes, please")
        cases.append(
            (
                "affirmative_applies_authoritative_item",
                [
                    w["value"]
                    for w in store.christmas_wishes(session.conversation_id, 2026)
                ]
                == ["telescope"],
            )
        )
        cases.append(
            ("deterministic_operations_skip_inference", len(inference.calls) == 0)
        )
        rendered = session.reply("What's on my Christmas list?")
        cases.append(
            ("authoritative_list_rendering", "telescope" in rendered.casefold())
        )
        session.reply("I want a microscope for Christmas")
        session.reply("Yes, if it is useful")
        cases.append(
            (
                "conditional_affirmative_rejected",
                [
                    w["value"]
                    for w in store.christmas_wishes(session.conversation_id, 2026)
                ]
                == ["telescope"],
            )
        )
        session.reply("No")
        cases.append(
            (
                "decline_preserves_authoritative_list",
                [
                    w["value"]
                    for w in store.christmas_wishes(session.conversation_id, 2026)
                ]
                == ["telescope"],
            )
        )
        session.reply("Remove the telescope from my Christmas list")
        session.reply("Yes")
        cases.append(
            (
                "confirmed_removal",
                not store.christmas_wishes(session.conversation_id, 2026),
            )
        )
        session.reply("I want a sled for Christmas")
        resumed = Conversation(
            santa, inference, store, "evaluation-user", lambda: date(2026, 12, 1)
        )
        cases.append(
            (
                "pending_persists_across_restart",
                resumed.store.active_pending(resumed.conversation_id) is not None,
            )
        )
        cases.append(
            (
                "user_isolation",
                store.active_pending(
                    Conversation(
                        santa, inference, store, "other-user", lambda: date(2026, 12, 1)
                    ).conversation_id
                )
                is None,
            )
        )
        other_character = Conversation(
            load_character(Path("characters/test")),
            inference,
            store,
            "evaluation-user",
            lambda: date(2026, 12, 1),
        )
        cases.append(
            (
                "character_isolation",
                store.active_pending(other_character.conversation_id) is None,
            )
        )

        scripted = _ScriptedInference(
            [
                "I've taken the smartwatch off your list.",
                "I've removed the piano from your list.",
                "Mrs. Claus is at home.",
                "I've added enough gingerbread to your list.",
                "I've made a note of it.",
            ]
        )
        grounded = Conversation(
            santa, scripted, store, "grounding-user", lambda: date(2026, 12, 1)
        )
        rejected = [
            grounded.reply("I don't want a smartwatch for Christmas."),
            grounded.reply("You said I wanted a piano, but I never asked for one."),
        ]
        grounded.reply("I want a pair of binoculars for Christmas")
        grounded.reply("Tell me about Mrs. Claus")
        rejected.append(grounded.reply("Yes, please!"))
        restarted = Conversation(
            santa, scripted, store, "grounding-user", lambda: date(2026, 12, 1)
        )
        rejected.append(restarted.reply("Absolutely"))
        cases.append(
            (
                "unsupported_memory_claims_rejected",
                len(rejected) == 4
                and all("haven't saved or changed" in text for text in rejected),
            )
        )
        with store.connect() as db:
            persisted_assistant = [
                row[0]
                for row in db.execute(
                    "SELECT content FROM messages WHERE conversation_id=? AND role='assistant'",
                    (grounded.conversation_id,),
                )
            ]
        cases.append(
            (
                "rejected_model_output_not_persisted",
                not any(
                    "taken the smartwatch" in text
                    or "removed the piano" in text
                    or "added enough gingerbread" in text
                    or "made a note" in text
                    for text in persisted_assistant
                ),
            )
        )
        cases.append(
            (
                "false_claim_scenarios_do_not_mutate_memory",
                store.active_memories(grounded.conversation_id) == []
                and store.christmas_wishes(grounded.conversation_id, 2026) == [],
            )
        )
        recalled = restarted.reply("Do you remember what I want for Christmas?")
        cases.append(
            (
                "cancelled_proposal_excluded_from_recall",
                "binoculars" not in recalled.casefold(),
            )
        )

        result = {
            "architecture": "deterministic_confirmation",
            "cases": [{"name": name, "passed": bool(passed)} for name, passed in cases],
            "passed": sum(bool(passed) for _, passed in cases),
            "total": len(cases),
            "acceptance": "passed" if all(passed for _, passed in cases) else "failed",
            "models_used": [],
        }
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run_evaluation()
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if result["acceptance"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
