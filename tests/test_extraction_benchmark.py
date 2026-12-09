import json

from holiday_characters.extraction_benchmark import (
    HELD_OUT_SCENARIOS,
    SCENARIOS,
    _parse,
    _semantic_score,
    normalize_memory,
    rescore_artifact,
    run,
)


class MockClient:
    def __init__(self, base_url, model, timeout):
        self.model = model

    def chat(self, messages, options, response_format=None):
        scenario_text = json.loads(messages[1]["content"])["current_user_message"]
        scenario = next(
            item
            for item in [*SCENARIOS, *HELD_OUT_SCENARIOS]
            if item["message"] == scenario_text
        )
        if isinstance(response_format, dict) and response_format.get(
            "properties", {}
        ).get("eligible"):
            return json.dumps({"eligible": bool(scenario["expected"])})
        is_existing = isinstance(
            response_format, dict
        ) and "operations" in response_format.get("properties", {})
        root = "operations" if is_existing else "memories"
        if not scenario["expected"]:
            return json.dumps({root: []})
        items = []
        for expected in scenario["expected"]:
            if is_existing:
                items.append(
                    {
                        "action": "upsert",
                        "category": expected["type"],
                        "key": expected["subject"],
                        "value": expected["value"],
                        "holiday": "christmas"
                        if expected["type"] == "holiday_wish"
                        else None,
                        "season_year": 2027
                        if expected["type"] == "holiday_wish"
                        else None,
                        "event_date": None,
                        "evidence": scenario_text,
                    }
                )
            else:
                items.append({**expected, "evidence": scenario_text})
        return json.dumps({root: items})


def test_benchmark_mock_scores_same_scenarios_across_four_configs():
    report = run(
        models=["gemma3:4b"],
        output=None,
        client_factory=MockClient,
        progress=lambda _: None,
    )
    configs = report["models"]["gemma3:4b"]
    assert len(configs) == 6
    assert all(
        result["scenario_total"] == 11
        for name, result in configs.items()
        if name.startswith(("A_", "B_", "C_", "D_"))
    )
    assert all(
        result["scenario_total"] == 22
        for name, result in configs.items()
        if name.startswith(("E_", "F_"))
    )
    assert all(
        result["scenario_passes"] == result["scenario_total"]
        for result in configs.values()
    )


def test_benchmark_artifact_writes_raw_fictional_responses(tmp_path):
    output = tmp_path / "benchmark.json"
    run(
        models=["llama3.2:3b"],
        output=output,
        client_factory=MockClient,
        progress=lambda _: None,
    )
    artifact = json.loads(output.read_text())
    assert artifact["fictional_inputs_only"] is True
    assert artifact["models"]["llama3.2:3b"]["D_simple_prompt_json_mode"]["scenarios"][
        0
    ]["raw_response"]


def test_invalid_json_object_cannot_pass_negative_scenario():
    parsed, valid_json = _parse("{}", "memories")
    assert valid_json is False
    score = _semantic_score(
        parsed, "memories", [], "Nothing personal here.", structurally_valid=False
    )
    assert score["scenario_pass"] is False


def test_structure_rejects_invalid_types_fields_and_categories():
    raw = json.dumps(
        {
            "memories": [
                {
                    "type": "random",
                    "subject": 3,
                    "value": "x",
                    "evidence": "x",
                    "extra": True,
                }
            ]
        }
    )
    _, structural = _parse(raw, "memories")
    assert structural is False


def test_evidence_validity_is_separate_from_semantic_match():
    parsed = {
        "memories": [
            {
                "type": "favorite",
                "subject": "holiday cookie",
                "value": "gingerbread",
                "evidence": "My favorite holiday cookie is gingerbread.",
            }
        ]
    }
    score = _semantic_score(
        parsed,
        "memories",
        [{"type": "favorite", "subject": "holiday_cookie", "value": "gingerbread"}],
        "My favorite holiday cookie is gingerbread.",
    )
    assert score["evidence_substring_valid"] is True
    assert score["raw_exact_match"] is False
    assert score["post_normalization_exact_match"] is True
    assert score["normalization_discrepancy"] is True


def test_normalization_is_deterministic_and_conservative():
    original = {
        "type": "holiday_wish",
        "subject": "  Gift  Item ",
        "value": " A Telescope  ",
        "evidence": "  I want a telescope  ",
    }
    assert normalize_memory(original) == {
        "type": "holiday_wish",
        "subject": "gift_item",
        "value": "telescope",
        "evidence": "I want a telescope",
    }


def test_rescore_existing_artifact_without_inference(tmp_path):
    raw = {"memories": []}
    artifact = {
        "models": {
            "fake": {
                "C_simple_prompt_simple_schema": {
                    "scenarios": [
                        {
                            "scenario": "favorite",
                            "raw_response": json.dumps(raw),
                            "scenario_pass": True,
                        }
                    ]
                }
            }
        }
    }
    path = tmp_path / "old.json"
    path.write_text(json.dumps(artifact))
    rescored = rescore_artifact(path)
    row = rescored["models"]["fake"]["C_simple_prompt_simple_schema"]["scenarios"][0]
    assert row["scenario_pass"] is False
    assert row["false_negative"] is True
    output = tmp_path / "rescored.json"
    rescore_artifact(path, output)
    assert json.loads(output.read_text())["models"]["fake"]
