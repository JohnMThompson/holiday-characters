import json
from pathlib import Path

import pytest

from holiday_characters.engine import Conversation, load_character
from holiday_characters.evaluate import aggregate, load_scenarios, run_evaluation
from holiday_characters.ollama import InferenceResult


def test_scenario_loading_and_validation(tmp_path):
    path = tmp_path / "scenarios.yaml"
    path.write_text("scenarios:\n  - id: one\n    name: One\n    turns: [Hi]\n")
    assert load_scenarios(path)[0]["id"] == "one"
    path.write_text("scenarios: []\n")
    assert load_scenarios(path) == []
    path.write_text("scenarios: nope\n")
    with pytest.raises(TypeError):
        load_scenarios(path)


def test_engine_telemetry_retry_fallback_and_legacy_compatibility():
    class Client:
        def __init__(self):
            self.results = iter(["shit", "fine"])

        def chat(self, messages, options):
            return next(self.results)

    conversation = Conversation(load_character(Path("characters/santa")), Client())
    response, telemetry = conversation.reply_with_metadata("hello")
    assert response == "fine"
    assert telemetry["attempt_count"] == 2
    assert telemetry["guardrail_retries"] == 1
    assert telemetry["lexical_validation_failures"] == 1
    assert conversation.history[-1]["content"] == "fine"


def test_ollama_telemetry_fields_missing_and_truncation():
    class Client:
        def chat_with_metadata(self, messages, options):
            return InferenceResult("Hello", {"eval_count": 4, "done_reason": "length"})

    conversation = Conversation(load_character(Path("characters/test")), Client())
    _, telemetry = conversation.reply_with_metadata("Hi")
    assert telemetry["reached_generation_limit"] is True
    assert telemetry["attempts"][0]["eval_count"] == 4
    assert "prompt_eval_count" not in telemetry["attempts"][0]


def test_aggregate_and_report_generation(tmp_path, monkeypatch):
    class Client:
        def __init__(self, *args):
            pass

        def version(self):
            return "0.40.19"

        def chat_with_metadata(self, messages, options):
            return InferenceResult(
                "Howdy!", {"model_identifier": "test-id", "eval_count": 2}
            )

    monkeypatch.setattr("holiday_characters.evaluate.OllamaClient", Client)
    scenario = tmp_path / "scenarios.yaml"
    scenario.write_text(
        "scenarios:\n  - id: one\n    name: One\n    turns: [Hi, Bye]\n"
    )
    out = tmp_path / "reports"
    report = run_evaluation(Path("characters/test"), ["fake"], scenario, out)
    assert report["ollama_version"] == "0.40.19"
    metrics = aggregate(report["models"][0]["scenarios"][0]["turns"])
    assert metrics["turn_count"] == 2
    json_file = next(out.glob("*.json"))
    markdown_file = next(out.glob("*.md"))
    assert json.loads(json_file.read_text())["models"][0]["model"] == "fake"
    assert "Howdy!" in markdown_file.read_text()


def test_inference_errors_are_recorded_and_runner_continues(tmp_path, monkeypatch):
    class Client:
        def __init__(self, *args):
            pass

        def version(self):
            return None

        def chat_with_metadata(self, messages, options):
            raise RuntimeError("offline")

    monkeypatch.setattr("holiday_characters.evaluate.OllamaClient", Client)
    scenario = tmp_path / "scenarios.yaml"
    scenario.write_text("scenarios:\n  - id: one\n    name: One\n    turns: [Hi]\n")
    report = run_evaluation(
        Path("characters/test"), ["fake"], scenario, tmp_path / "out"
    )
    turn = report["models"][0]["scenarios"][0]["turns"][0]
    assert "offline" in turn["error"]
    assert report["models"][0]["aggregate"]["error_count"] == 1
