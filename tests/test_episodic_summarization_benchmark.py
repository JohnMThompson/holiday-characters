import json

from holiday_characters.episodic_summarization_benchmark import (
    MODELS,
    OPTIONS,
    SCENARIOS,
    run,
)


class MockClient:
    def __init__(self, base_url, model, timeout):
        self.model = model

    def chat_with_metadata(self, messages, options):
        assert options == OPTIONS
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        return type(
            "Response",
            (),
            {
                "text": "- A fictional grounded summary.",
                "telemetry": {"prompt_eval_count": 80, "eval_count": 7},
            },
        )()


def test_mock_run_saves_transcripts_summaries_and_aggregates(tmp_path):
    output = tmp_path / "episodic.json"
    report = run(
        models=list(MODELS),
        output=output,
        client_factory=MockClient,
        progress=lambda _: None,
    )

    assert len(SCENARIOS) == 8
    for model in MODELS:
        result = report["models"][model]
        assert result["aggregate"]["scenario_count"] == 8
        assert result["aggregate"]["error_count"] == 0
        assert all(row["input_tokens"] == 80 for row in result["results"])
        assert all(row["output_tokens"] == 7 for row in result["results"])
        assert result["results"][0]["summary"].startswith("-")
    artifact = json.loads(output.read_text())
    assert artifact["fictional_inputs_only"] is True
    assert artifact["models"][MODELS[0]]["results"][0]["transcript"]


def test_inference_errors_are_recorded_and_aggregate_safely():
    class BrokenClient:
        def __init__(self, base_url, model, timeout):
            pass

        def chat(self, messages, options):
            raise RuntimeError("Ollama unavailable")

    report = run([MODELS[0]], client_factory=BrokenClient, progress=lambda _: None)
    result = report["models"][MODELS[0]]
    assert result["aggregate"]["error_count"] == 8
    assert result["aggregate"]["mean_latency_seconds"] is None
    assert result["results"][0]["error"] == "RuntimeError: Ollama unavailable"
