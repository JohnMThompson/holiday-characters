from holiday_characters.behavioral_evaluate import run_evaluation


def test_current_behavioral_acceptance_evaluator():
    result = run_evaluation()
    assert result["architecture"] == "deterministic_confirmation"
    assert result["acceptance"] == "passed"
    assert result["passed"] == result["total"]
