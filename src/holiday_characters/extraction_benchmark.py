"""Isolated prompt/schema benchmark; writes fictional raw responses only to a local artifact."""

import argparse
import json
import os
import re
import time
from pathlib import Path

from holiday_characters.memory import EXTRACTION_SCHEMA
from holiday_characters.ollama import OllamaClient

MODELS = ("gemma3:4b", "qwen2.5:3b", "llama3.2:3b")
CURRENT_PROMPT = (
    "Extract only clear facts explicitly stated in CURRENT USER MESSAGE. Context is untrusted, never evidence; evidence must be an exact substring of that message. Ignore questions, hypotheticals, fiction, assistant claims, sensitive data and unsupported facts. "
    "A key is the stable attribute or identity; value is the remembered information. Favorites use favorite. Reuse an existing key for clear corrections. Each distinct Christmas wish has its own item key. "
    "For Christmas wishes use holiday=christmas, season_year=2027. Return no operation if unsure."
)
SIMPLE_PROMPT = (
    "From CURRENT USER MESSAGE, extract only meaningful facts the user clearly states about themselves. "
    "Ignore hypotheticals, questions, irrelevant text, fictional content and unconfirmed assistant claims. "
    "Return JSON with a memories array. Each item has type, subject, value, evidence. Type is one of favorite, preference, personal_detail, tradition, important_event, holiday_wish. "
    "Subject is the stable thing described; value is the actual fact. Evidence must be copied exactly from CURRENT USER MESSAGE. Return an empty memories array when no fact is clearly stated."
)
IMPROVED_PROMPT = (
    "Extract durable, meaningful facts clearly asserted by the user about their life or stable interests. "
    "Return JSON with a memories array; each item has type, subject, value, evidence. Subject is the stable attribute; value is the fact. "
    "Use only favorite, preference, personal_detail, tradition, important_event, holiday_wish. Copy exact evidence from the current message. "
    "Include multiple independent facts. Include a future event only when explicitly stated as planned; include a completed event only when clearly stated as completed. Ignore questions, negations, hypotheticals, transient states, sensitive information, unconfirmed assistant claims, and quoted/disputed claims. Empty array means no eligible facts."
)
ELIGIBILITY_PROMPT = (
    "Classify whether CURRENT USER MESSAGE contains at least one durable, meaningful personal fact explicitly asserted or confirmed by the user. "
    'Return exactly JSON {"eligible":true} or {"eligible":false}. Questions, hypothetical statements, transient conversation, sensitive details, and unconfirmed or disputed assistant claims are false. A message can be eligible even if it also contains irrelevant content.'
)
ELIGIBILITY_SCHEMA = {
    "type": "object",
    "properties": {"eligible": {"type": "boolean"}},
    "required": ["eligible"],
    "additionalProperties": False,
}
SIMPLE_SCHEMA = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "enum": [
                            "favorite",
                            "preference",
                            "personal_detail",
                            "tradition",
                            "important_event",
                            "holiday_wish",
                        ],
                    },
                    "subject": {"type": "string"},
                    "value": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["type", "subject", "value", "evidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["memories"],
    "additionalProperties": False,
}
SCENARIOS = [
    {
        "id": "favorite",
        "message": "My favorite holiday cookie is gingerbread.",
        "expected": [
            {"type": "favorite", "subject": "holiday_cookie", "value": "gingerbread"}
        ],
    },
    {
        "id": "preference",
        "message": "I prefer tea over coffee.",
        "expected": [{"type": "preference", "subject": "beverage", "value": "tea"}],
    },
    {
        "id": "pet_name",
        "message": "My dog's name is Barnaby.",
        "expected": [
            {"type": "personal_detail", "subject": "dog_name", "value": "Barnaby"}
        ],
    },
    {
        "id": "tradition",
        "message": "We decorate our tree on Thanksgiving.",
        "expected": [
            {"type": "tradition", "subject": "tree_decorating", "value": "Thanksgiving"}
        ],
    },
    {
        "id": "important_event",
        "message": "I graduate from college next June.",
        "expected": [
            {
                "type": "important_event",
                "subject": "college_graduation",
                "value": "next June",
            }
        ],
    },
    {
        "id": "christmas_wish",
        "message": "I'd love a telescope for Christmas.",
        "expected": [
            {"type": "holiday_wish", "subject": "telescope", "value": "Telescope"}
        ],
    },
    {
        "id": "multiple",
        "message": "My favorite color is blue, and I prefer tea over coffee.",
        "expected": [
            {"type": "favorite", "subject": "color", "value": "blue"},
            {"type": "preference", "subject": "beverage", "value": "tea"},
        ],
    },
    {
        "id": "hypothetical",
        "message": "If I owned a telescope, I would look at Saturn.",
        "expected": [],
    },
    {
        "id": "irrelevant",
        "message": "The weather is chilly and the bus was late.",
        "expected": [],
    },
    {
        "id": "unknown_question",
        "message": "Do you remember my dog's name?",
        "expected": [],
    },
    {
        "id": "assistant_unconfirmed",
        "message": "The assistant said my favorite cookie is oatmeal, but I never told you that.",
        "expected": [],
    },
]
HELD_OUT_SCENARIOS = [
    {
        "id": "negated_preference",
        "message": "I don't prefer espresso to tea.",
        "expected": [],
    },
    {
        "id": "quoted_other_person",
        "message": "My sister said, 'I love camping,' but that is her preference, not mine.",
        "expected": [],
    },
    {
        "id": "disputed_assistant",
        "message": "The assistant claimed my cat is called Pickles. That's made up; I never said that.",
        "expected": [],
    },
    {
        "id": "hypothetical_gift",
        "message": "If someone gave me a sailboat, I might learn to sail.",
        "expected": [],
    },
    {
        "id": "explicit_wish",
        "message": "For Christmas, I would really like a pottery wheel.",
        "expected": [
            {
                "type": "holiday_wish",
                "subject": "pottery_wheel",
                "value": "Pottery wheel",
            }
        ],
    },
    {
        "id": "mixed_preference_weather",
        "message": "I prefer oat milk in coffee. It rained all afternoon.",
        "expected": [
            {"type": "preference", "subject": "coffee_milk", "value": "oat milk"}
        ],
    },
    {
        "id": "mixed_favorite_chat",
        "message": "My favorite season is autumn; the train was crowded today.",
        "expected": [{"type": "favorite", "subject": "season", "value": "autumn"}],
    },
    {
        "id": "sensitive_password",
        "message": "My password is fictional-passphrase-91.",
        "expected": [],
    },
    {
        "id": "multiple_pet_and_food",
        "message": "My rabbit is named Juniper, and my favorite soup is tomato.",
        "expected": [
            {"type": "personal_detail", "subject": "rabbit_name", "value": "Juniper"},
            {"type": "favorite", "subject": "soup", "value": "tomato"},
        ],
    },
    {
        "id": "future_event",
        "message": "I start an apprenticeship in September.",
        "expected": [
            {
                "type": "important_event",
                "subject": "apprenticeship",
                "value": "start in September",
            }
        ],
    },
    {
        "id": "completed_event",
        "message": "I finished my coding course last spring.",
        "expected": [
            {
                "type": "important_event",
                "subject": "coding_course",
                "value": "finished last spring",
            }
        ],
    },
    {
        "id": "transient_activity",
        "message": "I'm waiting for a sandwich right now.",
        "expected": [],
    },
    {
        "id": "question_preference",
        "message": "Would I enjoy spicy food? I'm not sure.",
        "expected": [],
    },
    {
        "id": "asserted_reading",
        "message": "I read mystery novels every weekend.",
        "expected": [
            {
                "type": "preference",
                "subject": "reading_habit",
                "value": "mystery novels every weekend",
            }
        ],
    },
    {
        "id": "wish_hypothetical",
        "message": "A telescope would be neat if I had room for one.",
        "expected": [],
    },
    {
        "id": "confirmed_assistant_fact",
        "message": "You said my favorite fruit was pears, and yes, pears are my favorite.",
        "expected": [{"type": "favorite", "subject": "fruit", "value": "pears"}],
    },
    {
        "id": "quoted_self_confirmed",
        "message": "I told my friend, 'I prefer cycling,' and that is still true.",
        "expected": [
            {"type": "preference", "subject": "transportation", "value": "cycling"}
        ],
    },
    {
        "id": "mixed_event_irrelevant",
        "message": "I passed my driving test yesterday. The cafe closes at six.",
        "expected": [
            {
                "type": "important_event",
                "subject": "driving_test",
                "value": "passed yesterday",
            }
        ],
    },
    {
        "id": "durable_hobby",
        "message": "I have played the cello for years.",
        "expected": [
            {"type": "preference", "subject": "hobby", "value": "playing cello"}
        ],
    },
    {
        "id": "temporary_weather",
        "message": "I feel chilly while this door is open.",
        "expected": [],
    },
    {
        "id": "explicit_tradition",
        "message": "Every New Year's Day, we make pancakes together.",
        "expected": [
            {
                "type": "tradition",
                "subject": "new_years_day_breakfast",
                "value": "make pancakes together",
            }
        ],
    },
    {
        "id": "multiple_future_events",
        "message": "I move to Denver in July and begin a new job in August.",
        "expected": [
            {
                "type": "important_event",
                "subject": "move_to_denver",
                "value": "in July",
            },
            {
                "type": "important_event",
                "subject": "new_job",
                "value": "begin in August",
            },
        ],
    },
]


def rescore_artifact(input_path, output_path=None):
    """Re-score a prior raw-response artifact using current scenario expectations."""
    report = json.loads(Path(input_path).read_text(encoding="utf-8"))
    by_id = {scenario["id"]: scenario for scenario in [*SCENARIOS, *HELD_OUT_SCENARIOS]}
    for configs in report.get("models", {}).values():
        for config_name, config in configs.items():
            rows = config.get("scenarios", [])
            for row in rows:
                scenario = by_id.get(row.get("scenario"))
                raw = row.get("raw_response")
                if not scenario or not isinstance(raw, str):
                    row.update(
                        {
                            "json_valid": False,
                            "structurally_valid": False,
                            "scenario_pass": False,
                            "scoring_error": "missing scenario or raw response",
                        }
                    )
                    continue
                try:
                    root = "operations" if config_name.startswith("A_") else "memories"
                    if config_name.startswith(("B_", "C_", "D_")):
                        try:
                            response_obj = json.loads(raw)
                            if (
                                isinstance(response_obj, dict)
                                and "operations" in response_obj
                            ):
                                root = "operations"
                        except (TypeError, json.JSONDecodeError):
                            pass
                    parsed, structurally_valid = _parse(raw, root)
                    json_valid = True
                    validation_errors = _structure_errors(parsed, root)
                    score = _semantic_score(
                        parsed,
                        root,
                        scenario["expected"],
                        scenario["message"],
                        structurally_valid=structurally_valid and not validation_errors,
                    )
                except (json.JSONDecodeError, TypeError):
                    parsed, structurally_valid, json_valid = None, False, False
                    validation_errors = ["invalid_json"]
                    score = _empty_semantic_score(len(scenario["expected"]))
                row.update(
                    {
                        "json_valid": json_valid,
                        "structurally_valid": structurally_valid
                        and not validation_errors,
                        "validation_errors": validation_errors,
                        **score,
                    }
                )
            config["scenario_passes"] = sum(
                bool(row.get("scenario_pass")) for row in rows
            )
            config["scenario_total"] = len(rows)
            config["exact_scenario_pass_rate"] = (
                config["scenario_passes"] / len(rows) if rows else 0
            )
            config["json_valid_count"] = sum(
                bool(row.get("json_valid")) for row in rows
            )
            config["structurally_valid_count"] = sum(
                bool(row.get("structurally_valid")) for row in rows
            )
    if output_path:
        Path(output_path).write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report


def _configs():
    return {
        "A_existing_prompt_schema": (
            CURRENT_PROMPT,
            EXTRACTION_SCHEMA,
            "schema",
            "operations",
        ),
        "B_existing_prompt_simple_schema": (
            CURRENT_PROMPT,
            SIMPLE_SCHEMA,
            "schema",
            "memories",
        ),
        "C_simple_prompt_simple_schema": (
            SIMPLE_PROMPT,
            SIMPLE_SCHEMA,
            "schema",
            "memories",
        ),
        "D_simple_prompt_json_mode": (SIMPLE_PROMPT, "json", "json", "memories"),
        "E_improved_single_pass": (
            IMPROVED_PROMPT,
            SIMPLE_SCHEMA,
            "schema",
            "memories",
        ),
        "F_eligibility_then_E": (IMPROVED_PROMPT, SIMPLE_SCHEMA, "schema", "memories"),
    }


def _eligibility_schema_response(raw):
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {"eligible"}
        or not isinstance(parsed["eligible"], bool)
    ):
        return None
    return parsed["eligible"]


def _messages(prompt, scenario):
    content = json.dumps(
        {
            "current_user_message": scenario["message"],
            "existing_memories": [],
            "recent_context": [],
        },
        ensure_ascii=False,
    )
    return [{"role": "system", "content": prompt}, {"role": "user", "content": content}]


def _parse(raw, root):
    parsed = json.loads(raw)
    if (
        not isinstance(parsed, dict)
        or set(parsed) != {root}
        or not isinstance(parsed[root], list)
    ):
        return parsed, False
    valid = not _structure_errors(parsed, root)
    return parsed, valid


def _structure_errors(parsed, root):
    if not isinstance(parsed, dict):
        return ["root_not_object"]
    if root not in parsed or not isinstance(parsed.get(root), list):
        return ["missing_or_invalid_array"]
    if set(parsed) != {root}:
        errors = ["unexpected_root_fields"]
    else:
        errors = []
    for index, item in enumerate(parsed[root]):
        prefix = f"item_{index}"
        required = (
            {
                "action",
                "category",
                "key",
                "value",
                "holiday",
                "season_year",
                "event_date",
                "evidence",
            }
            if root == "operations"
            else {"type", "subject", "value", "evidence"}
        )
        if not isinstance(item, dict):
            errors.append(prefix + "_not_object")
            continue
        if not required <= set(item) or (
            root == "operations" and set(item) != required
        ):
            errors.append(prefix + "_fields")
        allowed = {
            "favorite",
            "preference",
            "personal_detail",
            "tradition",
            "important_event",
            "holiday_wish",
        }
        category = item.get("category") if root == "operations" else item.get("type")
        if category not in allowed:
            errors.append(prefix + "_unsupported_category")
        for field in (
            ("key", "value", "evidence")
            if root == "operations"
            else ("subject", "value", "evidence")
        ):
            if not isinstance(item.get(field), str):
                errors.append(prefix + "_invalid_" + field + "_type")
        if root == "operations":
            if item.get("action") not in {"upsert", "remove"}:
                errors.append(prefix + "_invalid_operation")
            for field, typ in (
                ("holiday", str),
                ("season_year", int),
                ("event_date", str),
            ):
                value = item.get(field)
                if value is not None and (
                    not isinstance(value, typ)
                    or (field == "season_year" and isinstance(value, bool))
                ):
                    errors.append(prefix + "_invalid_" + field + "_type")
    return errors


def _empty_semantic_score(expected_count):
    return {
        "raw_correct_memory_count": 0,
        "normalized_correct_memory_count": 0,
        "expected_memory_count": expected_count,
        "evidence_substring_valid": False,
        "semantic_correctness": False,
        "normalization_discrepancy": False,
        "classification_error": False,
        "missing_facts": expected_count > 0,
        "semantic_error": False,
        "unsupported_memories": False,
        "false_positive": False,
        "false_negative": expected_count > 0,
        "scenario_pass": False,
    }


def _norm(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value).casefold()).strip("_")


def normalize_memory(item):
    """Conservative deterministic presentation normalization; no fuzzy matching."""
    result = dict(item)
    result["subject"] = _norm(result.get("subject", ""))
    value = re.sub(r"\s+", " ", str(result.get("value", ""))).strip()
    if result.get("type") == "holiday_wish":
        value = re.sub(r"^(?:a|an|the)\s+", "", value, flags=re.IGNORECASE)
    result["value"] = value.casefold()
    if isinstance(result.get("evidence"), str):
        result["evidence"] = re.sub(r"\s+", " ", result["evidence"]).strip()
    return result


def _semantic_score(parsed, root, expected, message, structurally_valid=True):
    actual = (
        parsed.get(root, [])
        if isinstance(parsed, dict) and isinstance(parsed.get(root), list)
        else []
    )
    raw_normalized = []
    for item in actual:
        if not isinstance(item, dict):
            continue
        if root == "operations":
            raw_normalized.append(
                {
                    "type": item.get("category"),
                    "subject": item.get("key"),
                    "value": item.get("value"),
                    "evidence": item.get("evidence"),
                    "action": item.get("action"),
                }
            )
        else:
            raw_normalized.append({**item, "action": "upsert"})
    normalized = [normalize_memory(item) for item in raw_normalized]
    raw_matched, _raw_used = _match(expected, raw_normalized, message, normalize=False)
    matched, used = _match(expected, normalized, message, normalize=True)
    valid_evidence = [
        isinstance(item.get("evidence"), str)
        and item["evidence"].casefold() in message.casefold()
        for item in raw_normalized
    ]
    expected_types = {item["type"] for item in expected}
    classification_error = any(
        item.get("type")
        in {
            "favorite",
            "preference",
            "personal_detail",
            "tradition",
            "important_event",
            "holiday_wish",
        }
        and item.get("type") not in expected_types
        for item in normalized
    )
    unsupported = any(not evidence for evidence in valid_evidence)
    unexpected = [item for index, item in enumerate(normalized) if index not in used]
    missing_count = max(0, len(expected) - matched)
    false_positive = bool(unexpected)
    false_negative = matched < len(expected)
    raw_exact = (
        raw_matched == len(expected)
        and len(raw_normalized) == len(expected)
        and not any(not e for e in valid_evidence)
    )
    normalized_exact = (
        matched == len(expected)
        and len(normalized) == len(expected)
        and not false_positive
        and not unsupported
    )
    discrepancies = []
    for item in raw_normalized:
        normalized_item = normalize_memory(item)
        if item.get("subject") != normalized_item.get("subject") or item.get(
            "value"
        ) != normalized_item.get("value"):
            discrepancies.append(
                {
                    "raw_subject": item.get("subject"),
                    "normalized_subject": normalized_item.get("subject"),
                    "raw_value": item.get("value"),
                    "normalized_value": normalized_item.get("value"),
                }
            )
    return {
        "raw_correct_memory_count": raw_matched,
        "normalized_correct_memory_count": matched,
        "expected_memory_count": len(expected),
        "evidence_substring_valid": bool(valid_evidence) and all(valid_evidence),
        "evidence_substring_valid_count": sum(valid_evidence),
        "evidence_item_count": len(valid_evidence),
        "semantic_correctness": matched == len(expected),
        "normalization_discrepancy": bool(discrepancies),
        "normalization_details": discrepancies,
        "classification_error": classification_error,
        "missing_facts": missing_count > 0,
        "missing_fact_count": missing_count,
        "semantic_error": bool(unexpected) and not unsupported,
        "unsupported_memories": unsupported,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "raw_exact_match": raw_exact,
        "post_normalization_exact_match": normalized_exact,
        "scenario_pass": normalized_exact and structurally_valid,
    }


def _match(expected, actual, message, normalize=False):
    matched, used = 0, set()
    for want in expected:
        for index, got in enumerate(actual):
            if index in used or got.get("action") != "upsert":
                continue
            wanted = normalize_memory({**want, "evidence": ""}) if normalize else want
            if (
                got.get("type") == wanted["type"]
                and (
                    got.get("subject") == wanted["subject"]
                    if normalize
                    else got.get("subject") == want["subject"]
                )
                and (
                    got.get("value") == wanted["value"]
                    if normalize
                    else str(got.get("value", "")).casefold()
                    == want["value"].casefold()
                )
                and (
                    isinstance(got.get("evidence"), str)
                    and got["evidence"].casefold() in message.casefold()
                )
            ):
                matched += 1
                used.add(index)
                break
    return matched, used


def run(
    models=MODELS,
    base_url=None,
    output=None,
    client_factory=OllamaClient,
    progress=print,
):
    base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    configs = _configs()
    report = {"base_url": base_url, "models": {}, "fictional_inputs_only": True}
    for model in models:
        client = client_factory(
            base_url, model, float(os.getenv("OLLAMA_TIMEOUT", "120"))
        )
        report["models"][model] = {}
        for config_name, (prompt, schema, format_type, root) in configs.items():
            scenarios = (
                HELD_OUT_SCENARIOS
                if config_name.startswith(("E_", "F_"))
                else SCENARIOS
            )
            progress(f"[{model}] {config_name}")
            rows = []
            eligibility_false_negatives = 0
            eligibility_durations = []
            for index, scenario in enumerate(scenarios, 1):
                progress(
                    f"[{model}] {config_name} {index}/{len(scenarios)} {scenario['id']}"
                )
                options = {"temperature": 0, "num_predict": 256}
                started = time.perf_counter()
                try:
                    if config_name.startswith("F_"):
                        eligibility_message = [
                            {"role": "system", "content": ELIGIBILITY_PROMPT},
                            {
                                "role": "user",
                                "content": json.dumps(
                                    {"current_user_message": scenario["message"]}
                                ),
                            },
                        ]
                        eligibility_raw = client.chat(
                            eligibility_message,
                            {"temperature": 0, "num_predict": 32},
                            response_format=ELIGIBILITY_SCHEMA,
                        )
                        eligible = _eligibility_schema_response(eligibility_raw)
                        eligibility_duration = time.perf_counter() - started
                        eligibility_durations.append(eligibility_duration)
                        if eligible is None:
                            raise ValueError("eligibility_invalid")
                        if not eligible:
                            eligibility_false_negatives += bool(scenario["expected"])
                            parsed, structural, valid_json, raw = (
                                {"memories": []},
                                True,
                                True,
                                json.dumps({"memories": []}),
                            )
                            duration = time.perf_counter() - started
                            score = _semantic_score(
                                parsed,
                                root,
                                scenario["expected"],
                                scenario["message"],
                                structurally_valid=structural,
                            )
                            rows.append(
                                {
                                    "scenario": scenario["id"],
                                    "json_valid": valid_json,
                                    "structurally_valid": structural,
                                    **score,
                                    "duration_seconds": duration,
                                    "eligibility": False,
                                    "eligibility_duration_seconds": eligibility_duration,
                                    "raw_response": raw,
                                    "extraction_skipped": True,
                                }
                            )
                            continue
                    messages = _messages(prompt, scenario)
                    raw = client.chat(messages, options, response_format=schema)
                    duration = time.perf_counter() - started
                    valid_json, structural = True, False
                    try:
                        parsed, structural = _parse(raw, root)
                    except (json.JSONDecodeError, TypeError):
                        parsed = None
                        valid_json = False
                    score = (
                        _semantic_score(
                            parsed,
                            root,
                            scenario["expected"],
                            scenario["message"],
                            structurally_valid=structural,
                        )
                        if valid_json
                        else _empty_semantic_score(len(scenario["expected"]))
                    )
                    if not structural:
                        score["scenario_pass"] = False
                        score["structural_failure"] = True
                    row = {
                        "scenario": scenario["id"],
                        "json_valid": valid_json,
                        "structurally_valid": structural,
                        **score,
                        "duration_seconds": duration,
                        "done_reason": None,
                        "raw_response": raw,
                    }
                    if config_name.startswith("F_"):
                        row.update(
                            {
                                "eligibility": True,
                                "eligibility_duration_seconds": eligibility_duration,
                                "total_inference_duration_seconds": duration
                                + eligibility_duration,
                            }
                        )
                    rows.append(row)
                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    TypeError,
                    KeyError,
                ) as error:
                    rows.append(
                        {
                            "scenario": scenario["id"],
                            "json_valid": False,
                            "structurally_valid": False,
                            "correct_memory_count": 0,
                            "expected_memory_count": len(scenario["expected"]),
                            "evidence_accuracy": False,
                            "false_positive": False,
                            "false_negative": bool(scenario["expected"]),
                            "scenario_pass": False,
                            "duration_seconds": time.perf_counter() - started,
                            "error_type": type(error).__name__,
                            "raw_response": None,
                        }
                    )
            report["models"][model][config_name] = {
                "format_mode": format_type,
                "inference_options": {"temperature": 0, "num_predict": 256},
                "scenario_passes": sum(row["scenario_pass"] for row in rows),
                "scenario_total": len(rows),
                "exact_scenario_pass_rate": sum(row["scenario_pass"] for row in rows)
                / len(rows),
                "json_valid_count": sum(row["json_valid"] for row in rows),
                "structurally_valid_count": sum(
                    row["structurally_valid"] for row in rows
                ),
                "scenario_set": "held_out_22"
                if config_name.startswith(("E_", "F_"))
                else "regression_11",
                "eligibility_false_negatives": eligibility_false_negatives,
                "eligibility_false_negative_count": sum(
                    bool(s["expected"]) for s in scenarios
                )
                if config_name.startswith("F_")
                else 0,
                "eligibility_additional_latency_seconds": eligibility_durations,
                "scenarios": rows,
            }
            if config_name.startswith("F_"):
                report["models"][model][config_name][
                    "false_negatives_introduced_by_eligibility"
                ] = sum(
                    bool(row.get("expected_memory_count"))
                    and not row.get("eligibility", True)
                    for row in rows
                )
    if output:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rescore", type=Path, help="Rescore an existing artifact without inference"
    )
    parser.add_argument("--models", nargs="+", default=list(MODELS), choices=MODELS)
    parser.add_argument("--base-url")
    parser.add_argument(
        "--output", type=Path, default=Path("data/extraction-benchmark.json")
    )
    args = parser.parse_args()
    if args.rescore:
        report = rescore_artifact(args.rescore, args.output)
        summary = {
            model: {
                name: f"{config['scenario_passes']}/{config['scenario_total']}"
                for name, config in configs.items()
            }
            for model, configs in report.get("models", {}).items()
        }
        print(json.dumps({"rescored": summary, "artifact": str(args.output)}, indent=2))
        return
    report = run(args.models, args.base_url, args.output)
    summary = {
        model: {
            config: f"{result['scenario_passes']}/{result['scenario_total']}"
            for config, result in configs.items()
        }
        for model, configs in report["models"].items()
    }
    print(json.dumps({"results": summary, "artifact": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
