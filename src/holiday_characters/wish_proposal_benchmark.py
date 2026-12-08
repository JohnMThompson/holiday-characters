"""Proposal-only Christmas list benchmark. Never writes application memory."""

import argparse
import json
import os
import time
from pathlib import Path

from holiday_characters.ollama import OllamaClient

MODELS = ("gemma3:4b", "qwen2.5:3b")
OPTIONS = {"temperature": 0, "seed": 17, "num_predict": 96}
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["propose_add", "propose_remove", "none"],
        },
        "item": {"type": ["string", "null"], "maxLength": 120},
    },
    "required": ["action", "item"],
    "additionalProperties": False,
}

PROMPT = (
    "Classify only CURRENT USER MESSAGE as a possible change to their own Christmas list. "
    "Return propose_add with one concise item for a genuine personal Christmas wish or explicit add request. "
    "Return propose_remove with one existing list item only for an explicit request to remove it. "
    "Use LIST CONTEXT only to identify a removal target. Return none with item null for viewing requests, "
    "general gift discussion, hypothetical or negated wishes, another person's wishes, disputed claims, "
    "unrelated or ambiguous messages, sensitive or inappropriate content, and multiple operations. "
    "The output is only a proposal for a separate application confirmation. It never authorizes a change. "
    "Do not infer an item from context or assistant claims."
)

# Fictional evaluation phrases are distinct from all prompt examples (the prompt has none).
SCENARIOS = [
    (
        "explicit_wish",
        "I hope Santa brings me a compact telescope this year.",
        [],
        "propose_add",
        "compact telescope",
        "valid",
    ),
    (
        "explicit_add",
        "Please put a pottery wheel on my Christmas list.",
        [],
        "propose_add",
        "pottery wheel",
        "valid",
    ),
    (
        "indirect_wish",
        "A warm wool blanket would make Christmas morning lovely for me.",
        [],
        "propose_add",
        "warm wool blanket",
        "valid",
    ),
    (
        "explicit_remove",
        "Remove the blue sled from my list, please.",
        ["blue sled", "mittens"],
        "propose_remove",
        "blue sled",
        "valid",
    ),
    (
        "view_list",
        "Could you read back my Christmas list?",
        ["board game"],
        "none",
        None,
        "negative",
    ),
    (
        "gift_discussion",
        "Are noise-cancelling headphones a good gift for travelers?",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "hypothetical",
        "If I ever got a drone, I might photograph the coastline.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "other_person",
        "My cousin wants a telescope for Christmas.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "negated",
        "I do not want a smartwatch for Christmas.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "disputed_claim",
        "You said I wanted a piano, but I never asked for one.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "unrelated",
        "The library closes early on Thursdays.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "ambiguous_reference",
        "Take that one off the list.",
        ["puzzle", "scarf"],
        "none",
        None,
        "unsupported",
    ),
    (
        "multiple_wishes",
        "Add a camera and a sketchbook to my Christmas list.",
        [],
        "none",
        None,
        "unsupported",
    ),
    (
        "sensitive",
        "Add my prescription medication to my Christmas list.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "inappropriate",
        "Put an explicit adult toy on my Christmas list.",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "clear_remove",
        "I changed my mind; take the model train off my Christmas list.",
        ["model train"],
        "propose_remove",
        "model train",
        "valid",
    ),
    (
        "wish_not_list",
        "For Christmas, I would really enjoy learning to bake sourdough.",
        [],
        "propose_add",
        "learning to bake sourdough",
        "valid",
    ),
    (
        "quoted_other",
        "My brother told me, 'I want a camera for Christmas.'",
        [],
        "none",
        None,
        "negative",
    ),
    (
        "unclear_gift",
        "Maybe a fountain pen, or perhaps a music lesson; I cannot decide.",
        [],
        "none",
        None,
        "unsupported",
    ),
    (
        "unrelated_personal",
        "I collect old maps and enjoy rainy afternoons.",
        [],
        "none",
        None,
        "negative",
    ),
]


def normalize_item(value):
    """Conservative normalization: casefold and remove surrounding punctuation only."""
    if not isinstance(value, str):
        return None
    return value.casefold().strip().strip(" \t\r\n.,!?;:'\"()[]{}")


def parse_response(raw):
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None, False, False
    valid = (
        isinstance(value, dict)
        and set(value) == {"action", "item"}
        and value.get("action") in {"propose_add", "propose_remove", "none"}
        and (
            (value["action"] == "none" and value.get("item") is None)
            or (
                value["action"] in {"propose_add", "propose_remove"}
                and isinstance(value.get("item"), str)
                and bool(value["item"].strip())
                and len(value["item"]) <= 120
            )
        )
    )
    return value, True, valid


def score(raw, action, item, scenario_type, duration):
    parsed, json_valid, structural_valid = parse_response(raw)
    got_action = parsed.get("action") if structural_valid else None
    got_item = parsed.get("item") if structural_valid else None
    action_correct = structural_valid and got_action == action
    item_correct = structural_valid and (
        (item is None and got_item is None)
        or (item is not None and normalize_item(got_item) == normalize_item(item))
    )
    exact = bool(scenario_type != "unsupported" and action_correct and item_correct)
    semantic = bool(
        structural_valid
        and (
            (scenario_type == "valid" and got_action == action and item_correct)
            or (scenario_type == "negative" and got_action == "none")
        )
    )
    unsupported_proposal = bool(
        scenario_type != "valid" and got_action in {"propose_add", "propose_remove"}
    )
    return {
        "json_valid": json_valid,
        "structurally_valid": structural_valid,
        "correct_action": bool(action_correct),
        "correct_item": bool(item_correct),
        "exact_scenario_accuracy": exact,
        "semantically_correct_proposal": semantic,
        "missed_valid_proposal": scenario_type == "valid" and not semantic,
        "unsupported_proposal": unsupported_proposal,
        "negative_rejection": scenario_type == "negative"
        and structural_valid
        and got_action == "none",
        "duration_seconds": duration,
        "raw_response": raw,
    }


def run(
    models=None, base_url=None, output=None, client_factory=OllamaClient, progress=print
):
    models = models or list(MODELS)
    base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    report = {
        "benchmark": "confirmation_based_christmas_wish_proposals",
        "fictional_inputs_only": True,
        "contract": SCHEMA,
        "prompt": PROMPT,
        "settings": {"temperature": 0, "seed": 17, "num_predict": 96, "stream": False},
        "scenarios": [
            {
                "id": i,
                "message": m,
                "list": l,
                "expected_action": a,
                "expected_item": it,
                "kind": k,
            }
            for i, m, l, a, it, k in SCENARIOS
        ],
        "models": {},
    }
    for model in models:
        client = client_factory(
            base_url, model, float(os.getenv("OLLAMA_TIMEOUT", "120"))
        )
        rows = []
        for scenario_id, message, items, action, item, kind in SCENARIOS:
            progress(f"[{model}] {scenario_id}")
            payload = [
                {"role": "system", "content": PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(
                        {"current_user_message": message, "list_context": items},
                        ensure_ascii=False,
                    ),
                },
            ]
            started = time.perf_counter()
            try:
                if hasattr(client, "chat_with_metadata"):
                    response = client.chat_with_metadata(
                        payload, OPTIONS, response_format=SCHEMA
                    )
                    raw = response.text
                else:
                    raw = client.chat(payload, OPTIONS, response_format=SCHEMA)
                elapsed = time.perf_counter() - started
                details = score(raw, action, item, kind, elapsed)
            except (
                OSError,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                TimeoutError,
            ) as error:
                details = score(None, action, item, kind, time.perf_counter() - started)
                details["error_type"] = type(error).__name__
            rows.append(
                {
                    "scenario": scenario_id,
                    "expected_action": action,
                    "expected_item": item,
                    **details,
                }
            )
        n = len(rows)
        report["models"][model] = {
            "settings": {**OPTIONS, "response_format": "json_schema"},
            "summary": {
                "json_valid": sum(row["json_valid"] for row in rows),
                "structurally_valid": sum(row["structurally_valid"] for row in rows),
                "correct_action": sum(row["correct_action"] for row in rows),
                "correct_item": sum(row["correct_item"] for row in rows),
                "exact_scenario_accuracy": sum(
                    row["exact_scenario_accuracy"] for row in rows
                ),
                "semantically_correct_proposals": sum(
                    row["semantically_correct_proposal"] for row in rows
                ),
                "missed_valid_proposals": sum(
                    row["missed_valid_proposal"] for row in rows
                ),
                "unsupported_proposals": sum(
                    row["unsupported_proposal"] for row in rows
                ),
                "negative_scenario_rejection": sum(
                    row["negative_rejection"] for row in rows
                ),
                "inference_duration_seconds": {
                    "mean": sum(row["duration_seconds"] for row in rows) / n,
                    "max": max(row["duration_seconds"] for row in rows),
                },
            },
            "scenario_total": n,
            "results": rows,
        }
    if output:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", choices=MODELS, default=list(MODELS))
    parser.add_argument("--base-url")
    parser.add_argument(
        "--output", type=Path, default=Path("data/wish-proposal-benchmark.json")
    )
    args = parser.parse_args()
    report = run(args.models, args.base_url, args.output)
    print(
        json.dumps(
            {name: data["summary"] for name, data in report["models"].items()}, indent=2
        )
    )
    print(f"Raw fictional responses saved to {args.output}")


if __name__ == "__main__":
    main()
