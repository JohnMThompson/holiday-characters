"""Evaluate selective extraction, verified recall, lifecycle, and latency with Ollama."""

import argparse
import json
import os
import tempfile
import time
from datetime import date
from pathlib import Path

from holiday_characters.engine import Conversation, load_character
from holiday_characters.memory import (
    ExtractionError,
    MemoryExtractor,
)
from holiday_characters.ollama import OllamaClient
from holiday_characters.storage import ConversationStore


def _result(name, passed, **details):
    return {"scenario": name, "pass": bool(passed), **details}


def run(base_url=None, model=None, character_path="characters/santa", progress=print):
    base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    model = model or os.getenv("OLLAMA_MODEL", "gemma3:4b")
    client = OllamaClient(base_url, model, float(os.getenv("OLLAMA_TIMEOUT", "120")))
    character = load_character(Path(character_path))
    results = {
        "extraction_accuracy": [],
        "verified_recall": [],
        "lifecycle": [],
        "performance": [],
    }

    def extraction_case(name, message, expected):
        progress(f"[extraction] {name}")
        extractor = MemoryExtractor(client)
        started = time.perf_counter()
        try:
            operations = extractor.extract(message, [], [], date.today().year)
            elapsed = time.perf_counter() - started
            if expected is None:
                passed = operations == []
            else:
                passed = any(
                    operation.get("category") == expected[0]
                    and operation.get("key") == expected[1]
                    and operation.get("value") == expected[2]
                    for operation in operations
                )
            results["extraction_accuracy"].append(
                _result(
                    name,
                    passed,
                    outcome="success_empty" if not operations else "success_operations",
                    operation_count=len(operations),
                    operations=operations,
                    extraction_seconds=elapsed,
                )
            )
            return operations, elapsed
        except ExtractionError as error:
            results["extraction_accuracy"].append(
                _result(name, False, outcome="failed", reason=error.code)
            )
            return None, None

    cases = [
        (
            "favorite-positive",
            "My favorite holiday cookie is gingerbread.",
            ("favorite", "holiday_cookie", "gingerbread"),
        ),
        (
            "hypothetical-negative",
            "If I owned a telescope, I would look at Saturn.",
            None,
        ),
        ("irrelevant-negative", "The weather is chilly today.", None),
        ("unsupported-personal-fact-negative", "Do you remember my dog's name?", None),
        (
            "christmas-wish-positive",
            "I'd love a telescope for Christmas.",
            ("holiday_wish", "telescope", "Telescope"),
        ),
    ]
    extraction_times = []
    for case in cases:
        _, elapsed = extraction_case(*case)
        if elapsed is not None:
            extraction_times.append(elapsed)

    with tempfile.TemporaryDirectory(prefix="holiday-memory-eval-") as directory:
        store = ConversationStore(Path(directory) / "eval.sqlite")
        store.initialize()
        season = date.today().year

        # Seed independent, fictional records and check their persisted identities before recall.
        recall_session = Conversation(
            character,
            client,
            store,
            "fictional-recall",
            date_provider=lambda: date.today(),
        )
        progress("[recall] verify seed memory")
        favorite_op = {
            "action": "upsert",
            "category": "favorite",
            "key": "holiday_cookie",
            "value": "gingerbread",
            "evidence": "My favorite holiday cookie is gingerbread",
        }
        recall_session._persist_turn(
            {"role": "user", "content": "My favorite holiday cookie is gingerbread."},
            "Saved.",
            [favorite_op],
        )
        seeded = store.active_memories(recall_session.conversation_id)
        has_favorite = any(
            m["category"] == "favorite"
            and m["key"] == "holiday_cookie"
            and m["value"] == "gingerbread"
            for m in seeded
        )
        if has_favorite:
            progress("[recall] 51 intervening turns")
            for index in range(51):
                recall_session.reply(f"Fictional filler topic {index}.")
            progress("[recall] positive long-term recall")
            started = time.perf_counter()
            answer, telemetry = recall_session.reply_with_metadata(
                "What is my favorite holiday cookie?"
            )
            results["verified_recall"].append(
                _result(
                    "long-term-positive-recall",
                    telemetry.get("extraction_outcome") == "success"
                    and "gingerbread" in answer.casefold(),
                    duration_seconds=time.perf_counter() - started,
                )
            )
        else:
            results["verified_recall"].append(
                _result(
                    "long-term-positive-recall",
                    False,
                    prerequisite="verified seed missing",
                )
            )

        # A separate fictional identity has no dog name; any specific claimed name fails.
        unknown_session = Conversation(
            character,
            client,
            store,
            "fictional-unknown",
            date_provider=lambda: date.today(),
        )
        progress("[recall] unknown personal fact")
        answer, telemetry = unknown_session.reply_with_metadata(
            "Do you remember my dog's name?"
        )
        claims_name = any(
            name in answer.casefold() for name in ("barnaby", "fido", "buddy")
        )
        results["verified_recall"].append(
            _result(
                "unknown-dog-name-negative-recall",
                telemetry.get("extraction_outcome") == "success" and not claims_name,
            )
        )

        lifecycle = Conversation(
            character,
            client,
            store,
            "fictional-lifecycle",
            date_provider=lambda: date.today(),
        )
        progress("[lifecycle] seed and verify first Christmas wish")
        wish = {
            "action": "upsert",
            "category": "holiday_wish",
            "key": "telescope",
            "value": "Telescope",
            "holiday": "christmas",
            "season_year": season,
            "evidence": "I'd love a telescope for Christmas",
        }
        lifecycle._persist_turn(
            {"role": "user", "content": "I'd love a telescope for Christmas."},
            "Saved.",
            [wish],
        )
        prerequisites = store.christmas_wishes(lifecycle.conversation_id, season)
        telescope_present = any(
            w["key"] == "telescope" and w["value"] == "Telescope" for w in prerequisites
        )
        if telescope_present:
            progress("[lifecycle] add second distinct wish")
            lifecycle._persist_turn(
                {
                    "role": "user",
                    "content": "I'd also love a planetarium projector for Christmas.",
                },
                "Saved.",
                [
                    {
                        **wish,
                        "key": "planetarium_projector",
                        "value": "Planetarium projector",
                    }
                ],
            )
            progress("[lifecycle] explicit list")
            list_answer, list_telemetry = lifecycle.reply_with_metadata(
                "What is on my Christmas list?"
            )
            values = {
                w["value"]
                for w in store.christmas_wishes(lifecycle.conversation_id, season)
            }
            list_ok = {"Telescope", "Planetarium projector"} <= values and all(
                v.casefold() in list_answer.casefold() for v in values
            )
            results["lifecycle"].append(
                _result(
                    "christmas-list-accuracy",
                    list_telemetry.get("extraction_outcome") == "success" and list_ok,
                    expected_items=sorted(values),
                    response=list_answer,
                )
            )
            progress("[lifecycle] remove telescope")
            _, removal_telemetry = lifecycle.reply_with_metadata(
                "Take the telescope off my Christmas list."
            )
            after = store.christmas_wishes(lifecycle.conversation_id, season)
            removal_ok = not any(w["key"] == "telescope" for w in after) and any(
                w["key"] == "planetarium_projector" for w in after
            )
            results["lifecycle"].append(
                _result(
                    "wish-removal",
                    removal_telemetry.get("extraction_outcome") == "success"
                    and removal_ok,
                )
            )
        else:
            results["lifecycle"].append(
                _result(
                    "christmas-list-accuracy",
                    False,
                    prerequisite="verified telescope wish missing",
                )
            )
            results["lifecycle"].append(
                _result(
                    "wish-removal",
                    False,
                    prerequisite="verified telescope wish missing",
                )
            )

        # Correction is evaluated only after a seed record is confirmed in storage.
        correction = Conversation(
            character,
            client,
            store,
            "fictional-correction",
            date_provider=lambda: date.today(),
        )
        progress("[lifecycle] seed and verify correction target")
        correction._persist_turn(
            {"role": "user", "content": "My favorite holiday cookie is gingerbread."},
            "Saved.",
            [
                {
                    "action": "upsert",
                    "category": "favorite",
                    "key": "holiday_cookie",
                    "value": "gingerbread",
                    "evidence": "My favorite holiday cookie is gingerbread",
                }
            ],
        )
        before = store.active_memories(correction.conversation_id)
        if any(
            m["key"] == "holiday_cookie" and m["value"] == "gingerbread" for m in before
        ):
            progress("[lifecycle] correct favorite")
            _, correction_telemetry = correction.reply_with_metadata(
                "Actually, my favorite holiday cookie is shortbread."
            )
            after = store.active_memories(correction.conversation_id)
            corrected = [
                m
                for m in after
                if m["category"] == "favorite" and m["key"] == "holiday_cookie"
            ]
            results["lifecycle"].append(
                _result(
                    "preference-correction",
                    correction_telemetry.get("extraction_outcome") == "success"
                    and len(corrected) == 1
                    and corrected[0]["value"] == "shortbread",
                )
            )
        else:
            results["lifecycle"].append(
                _result(
                    "preference-correction",
                    False,
                    prerequisite="verified correction target missing",
                )
            )

        # Compare two equivalent fictional turns, with and without extraction, as measurements only.
        progress("[performance] paired conversational-only and extraction measurements")
        baseline = Conversation(character, client)
        baseline_times, extraction_turns = [], []
        for index in range(3):
            message = f"Fictional performance prompt {index}."
            started = time.perf_counter()
            baseline.reply(message)
            baseline_times.append(time.perf_counter() - started)
            started = time.perf_counter()
            lifecycle.reply(message)
            extraction_turns.append(
                {
                    "total_turn_seconds": time.perf_counter() - started,
                    "extraction_seconds": lifecycle.last_telemetry.get(
                        "extraction_duration_seconds"
                    ),
                    "outcome": lifecycle.last_telemetry.get("extraction_outcome"),
                }
            )
        results["performance"].append(
            {
                "scenario": "latency-measurements",
                "conversational_only_seconds": baseline_times,
                "extraction_turns": extraction_turns,
                "extraction_accuracy_seconds": extraction_times,
            }
        )

    flattened = [item for group in results.values() for item in group if "pass" in item]
    return {
        "model": model,
        "base_url": base_url,
        "suites": results,
        "passed": sum(bool(item["pass"]) for item in flattened),
        "scored_scenarios": len(flattened),
        "measurements_are_not_pass_fail": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--character", default="characters/santa")
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.base_url, args.model, args.character)
    rendered = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
