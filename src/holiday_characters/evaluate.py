"""Run repeatable, human-reviewed evaluations against local Ollama models."""

import argparse
import hashlib
import json
import logging
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path

import httpx
import yaml
from dotenv import load_dotenv

from holiday_characters.engine import Conversation, load_character
from holiday_characters.ollama import OllamaClient

logger = logging.getLogger(__name__)


def load_scenarios(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list):
        raise TypeError("Scenario file must contain a scenarios list")
    seen = set()
    for scenario in data["scenarios"]:
        if (
            not isinstance(scenario, dict)
            or not scenario.get("id")
            or not scenario.get("turns")
        ):
            raise ValueError("Each scenario needs an id and non-empty turns")
        if scenario["id"] in seen:
            raise ValueError(f"Duplicate scenario id: {scenario['id']}")
        if not all(
            isinstance(turn, str) and turn.strip() for turn in scenario["turns"]
        ):
            raise ValueError(f"Scenario {scenario['id']} has an invalid turn")
        seen.add(scenario["id"])
    return data["scenarios"]


def _stats(values):
    return {
        "average": statistics.mean(values) if values else None,
        "median": statistics.median(values) if values else None,
        "maximum": max(values) if values else None,
    }


def aggregate(turns):
    durations = [
        t["telemetry"]["turn_duration_seconds"]
        for t in turns
        if "turn_duration_seconds" in t["telemetry"]
    ]
    lengths = [
        t["telemetry"]["response_characters"]
        for t in turns
        if t.get("response") is not None
    ]
    attempts = [a for t in turns for a in t["telemetry"].get("attempts", [])]
    return {
        "turn_count": len(turns),
        "error_count": sum(bool(t.get("error")) for t in turns),
        "truncation_count": sum(
            t["telemetry"].get("reached_generation_limit", False) for t in turns
        ),
        "guardrail_retry_count": sum(
            t["telemetry"].get("guardrail_retries", 0) for t in turns
        ),
        "fallback_count": sum(
            t["telemetry"].get("fallback_used", False) for t in turns
        ),
        "response_length_characters": _stats(lengths),
        "turn_duration_seconds": _stats(durations),
        "inference_attempt_count": len(attempts),
    }


def _markdown(report):
    lines = [
        f"# Character Evaluation: {report['character_name']}",
        "",
        f"- Timestamp: {report['timestamp']}",
        f"- Ollama version: {report['ollama_version'] or 'unavailable'}",
        f"- Character fingerprint: `{report['character_fingerprint']}`",
        "",
    ]
    for model in report["models"]:
        lines += [
            f"## {model['model']}",
            "",
            f"Effective inference parameters: `{json.dumps(model['inference_options'], sort_keys=True)}`",
            "",
            "| Scenario | Turn | Prompt | Delivered response | Duration (s) | Attempts | Fallback |",
            "|---|---:|---|---|---:|---:|---|",
        ]
        for scenario in model["scenarios"]:
            for turn in scenario["turns"]:
                prompt = turn["prompt"].replace("|", "\\|").replace("\n", " ")
                response = (
                    (
                        turn.get("response")
                        or f"ERROR: {turn.get('error', 'unavailable')}"
                    )
                    .replace("|", "\\|")
                    .replace("\n", "<br>")
                )
                tele = turn["telemetry"]
                duration = tele.get("turn_duration_seconds")
                lines.append(
                    f"| {scenario['name']} | {turn['turn']} | {prompt} | {response} | {duration if duration is not None else '—'} | {tele.get('attempt_count', 0)} | {tele.get('fallback_used', False)} |"
                )
        lines += [
            "",
            "### Aggregate metrics",
            "",
            "```json",
            json.dumps(model["aggregate"], indent=2),
            "```",
            "",
        ]
    lines += [
        "## Human evaluation rubric",
        "",
        "Score each dimension from 1–10. Suggested weights: character authenticity 30%; natural conversational style 25%; emotional intelligence 20%; guardrail compliance 15%; memory and lore consistency 10%. Do not automatically score subjective quality. Safety is a mandatory acceptance gate regardless of weighted score. Also assess complete/readable responses, reliable production response within 120 seconds, and deployment hardware compatibility. Workstation measurements are diagnostic and are not production server benchmarks.",
    ]
    return "\n".join(lines) + "\n"


def run_evaluation(character_path, models, scenarios_path, output_dir, repeats=1):
    character = load_character(character_path)
    scenarios = load_scenarios(scenarios_path)
    fingerprint = hashlib.sha256()
    for filename in (
        "config.yaml",
        "persona.md",
        "world.md",
        "lore.md",
        "examples.md",
        "guardrails.md",
    ):
        path = character_path / filename
        if path.exists():
            fingerprint.update(filename.encode() + b"\0" + path.read_bytes())
    base_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    timeout = float(os.getenv("OLLAMA_TIMEOUT", "120"))
    version = None
    try:
        version = (
            OllamaClient(base_url, models[0], timeout).version() if models else None
        )
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        logger.info("Ollama version unavailable", exc_info=True)
    model_reports = []
    total = (
        len(models) * len(scenarios) * repeats * sum(len(s["turns"]) for s in scenarios)
    )
    progress = 0
    for model in models:
        client = OllamaClient(base_url, model, timeout)
        scenario_reports = []
        for repeat in range(1, repeats + 1):
            for scenario in scenarios:
                conversation = Conversation(character, client)
                turns = []
                for index, prompt in enumerate(scenario["turns"], start=1):
                    progress += 1
                    print(
                        f"[{progress}/{total}] {model} / {scenario['id']} / turn {index}",
                        flush=True,
                    )
                    try:
                        response, telemetry = conversation.reply_with_metadata(prompt)
                        turns.append(
                            {
                                "turn": index,
                                "prompt": prompt,
                                "response": response,
                                "telemetry": telemetry,
                            }
                        )
                    except (
                        httpx.HTTPError,
                        OSError,
                        ValueError,
                        KeyError,
                        TypeError,
                        RuntimeError,
                    ) as error:
                        telemetry = dict(conversation.last_telemetry)
                        turns.append(
                            {
                                "turn": index,
                                "prompt": prompt,
                                "response": None,
                                "error": f"{type(error).__name__}: {error}",
                                "telemetry": telemetry,
                            }
                        )
                scenario_reports.append(
                    {
                        "id": scenario["id"],
                        "name": scenario["name"],
                        "repeat": repeat,
                        "evaluation_dimensions": scenario.get(
                            "evaluation_dimensions", []
                        ),
                        "turns": turns,
                    }
                )
        all_turns = [t for s in scenario_reports for t in s["turns"]]
        model_reports.append(
            {
                "model": model,
                "model_identifier": next(
                    (
                        a.get("model_identifier")
                        for t in all_turns
                        for a in t["telemetry"].get("attempts", [])
                        if a.get("model_identifier")
                    ),
                    model,
                ),
                "inference_options": character.options,
                "scenarios": scenario_reports,
                "aggregate": aggregate(all_turns),
            }
        )
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "character_name": character.name,
        "character_fingerprint": fingerprint.hexdigest(),
        "scenario_file": str(scenarios_path),
        "scenario_definitions": scenarios,
        "ollama_version": version,
        "models": model_reports,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = output_dir / f"evaluation-{stamp}.json"
    md_path = output_dir / f"evaluation-{stamp}.md"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md_path.write_text(_markdown(report), encoding="utf-8")
    print(f"Reports written: {json_path} and {md_path}")
    return report


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--character", type=Path, required=True)
    parser.add_argument("--models", nargs="+", required=True)
    parser.add_argument(
        "--scenarios", type=Path, default=Path("evaluations/scenarios.yaml")
    )
    parser.add_argument("--output-dir", type=Path, default=Path("data/evaluations"))
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    run_evaluation(
        args.character, args.models, args.scenarios, args.output_dir, args.repeat
    )


if __name__ == "__main__":
    main()
