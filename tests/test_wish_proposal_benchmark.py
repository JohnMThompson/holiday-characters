import json

from holiday_characters.wish_proposal_benchmark import (
    SCENARIOS,
    SCHEMA,
    parse_response,
    run,
    score,
)


class MockClient:
    def __init__(self, base_url, model, timeout):
        self.model = model

    def chat(self, messages, options, response_format=None):
        assert response_format == SCHEMA
        message = json.loads(messages[1]["content"])["current_user_message"]
        scenario = next(row for row in SCENARIOS if row[1] == message)
        return json.dumps({"action": scenario[3], "item": scenario[4]})


def test_contract_requires_valid_none_and_proposal_shapes():
    assert parse_response('{"action":"none","item":null}') == (
        {"action": "none", "item": None},
        True,
        True,
    )
    assert parse_response('{"action":"none","item":"x"}')[2] is False
    assert parse_response('{"action":"propose_add","item":null}')[2] is False
    assert parse_response('{"action":"other","item":null}')[2] is False
    assert parse_response('{"action":"none","item":null,"extra":1}')[2] is False
    assert parse_response("not json")[1:] == (False, False)


def test_scoring_separates_unsupported_scope_from_success():
    result = score('{"action":"none","item":null}', "none", None, "unsupported", 0.2)
    assert result["structurally_valid"]
    assert not result["exact_scenario_accuracy"]
    assert result["semantically_correct_proposal"] is False
    assert result["unsupported_proposal"] is False


def test_mock_run_covers_twenty_scenarios_and_keeps_raw_response(tmp_path):
    output = tmp_path / "wish-proposals.json"
    report = run(
        ["gemma3:4b"], output=output, client_factory=MockClient, progress=lambda _: None
    )
    rows = report["models"]["gemma3:4b"]["results"]
    assert len(rows) == 20
    assert all(row["json_valid"] and row["structurally_valid"] for row in rows)
    artifact = json.loads(output.read_text())
    assert artifact["fictional_inputs_only"] is True
    assert artifact["models"]["gemma3:4b"]["results"][0]["raw_response"]
