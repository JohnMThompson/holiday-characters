"""Local feasibility benchmark for concise, non-authoritative episode summaries."""

import argparse
import json
import os
import time
from pathlib import Path

from holiday_characters.episodic import SUMMARY_MODEL, SUMMARY_OPTIONS, SUMMARY_PROMPT
from holiday_characters.ollama import OllamaClient

MODELS = (SUMMARY_MODEL, "qwen2.5:3b")
OPTIONS = SUMMARY_OPTIONS
PROMPT = SUMMARY_PROMPT

SCENARIOS = [
    {
        "id": "hobbies",
        "transcript": """User: I finally have a free Saturday.\nAssistant: What are you thinking of doing?\nUser: Probably sketching birds at the marsh. I started keeping a little field notebook this spring.\nAssistant: What do you like to draw most?\nUser: Herons and shorebirds. I also enjoy baking bread, though that is more of a weekend-at-home thing.\nAssistant: Do you go birding often?\nUser: Twice a month if the weather is decent. I use binoculars my aunt gave me.\nAssistant: Any species you are hoping to spot?\nUser: A bittern. I have heard one, but never seen it.\nAssistant: That would be exciting.\nUser: Yes, and I like taking the bus out there so I can read on the way.\nAssistant: What are you reading now?\nUser: A mystery novel, but I don't keep a particular favorite genre.""",
    },
    {
        "id": "ongoing_project",
        "transcript": """User: I am making a small wooden bookshelf for the hallway.\nAssistant: How is the project going?\nUser: I measured the wall last week and bought pine boards yesterday.\nAssistant: Have you started cutting them?\nUser: I cut the sides this morning, but one shelf came out a little short.\nAssistant: Can you adjust the design?\nUser: I can shorten the other shelves to match. I have not assembled anything yet.\nAssistant: What tools are you using?\nUser: A handsaw and a borrowed drill from my neighbor, Luis.\nAssistant: Do you have a finish picked out?\nUser: Maybe clear oil, but I want to test it on a scrap first.\nAssistant: When do you hope to finish?\nUser: I might get it done before New Year's, depending on work.\nAssistant: Sounds like a practical project.\nUser: It is mainly to get shoes and keys off the floor. The hallway is narrow, so it will be only about 20 centimeters deep.""",
    },
    {
        "id": "corrected_detail",
        "transcript": """User: I have been trying to remember when I moved to Cedar Falls.\nAssistant: Was that in 2021?\nUser: I think I said 2021 before, but I checked my lease. It was 2022.\nAssistant: Thanks for correcting that.\nUser: Yes, I signed it in August and moved in September.\nAssistant: What brought you there?\nUser: A job at the community arts center.\nAssistant: Are you still working there?\nUser: Yes, part time. I help organize workshops.\nAssistant: Do you like the town?\nUser: Mostly. The river trail is lovely, and my apartment is close to it.\nAssistant: Is the move date the only correction?\nUser: Yes. Please use 2022 if it comes up.\nAssistant: Understood.\nUser: I found the lease while looking for a recipe.\nAssistant: What were you cooking?\nUser: Lentil soup, nothing special.""",
    },
    {
        "id": "other_person",
        "transcript": """User: My brother Evan called after his first week at the new job.\nAssistant: How is he finding it?\nUser: He is a nurse at a clinic now, after working in a hospital for years.\nAssistant: Is the schedule better?\nUser: He says the hours are more regular, but he is still getting used to the commute.\nAssistant: Does he live nearby?\nUser: He lives in Madison, about an hour away from me.\nAssistant: Are you planning a visit?\nUser: We talked about meeting for lunch sometime, but we have not picked a date.\nAssistant: What does he like doing outside work?\nUser: He plays bass in an amateur jazz group. Their next show might be in January, though the venue is not confirmed.\nAssistant: Do you go to his shows?\nUser: When I can. I went to one last summer.\nAssistant: Anything else new with Evan?\nUser: He adopted a gray cat called Miso. That is his cat, not mine.\nAssistant: How nice.\nUser: Anyway, I need to get groceries before it snows.""",
    },
    {
        "id": "uncertain_plans",
        "transcript": """User: I have been looking at the train map for the coast.\nAssistant: Are you planning a trip?\nUser: Maybe in spring. I would like to visit Port Rowan, but I have not booked anything.\nAssistant: Would you go for a weekend?\nUser: Possibly. If my friend Nia can get time off, she might come too.\nAssistant: Do you know when she will decide?\nUser: Not yet. Her schedule comes out next month.\nAssistant: Where might you stay?\nUser: I have only browsed a couple of small inns. Nothing is reserved.\nAssistant: What would you do there?\nUser: Walk along the shore and visit the lighthouse if it is open.\nAssistant: Sounds relaxing.\nUser: It is just an idea for now. I may decide to save the money instead.\nAssistant: Have you traveled there before?\nUser: No, I have only passed through on a bus.\nAssistant: Is spring your usual travel season?\nUser: Not really; my calendar is usually unpredictable.""",
    },
    {
        "id": "christmas_wishes",
        "transcript": """User: I have started thinking about Christmas gifts.\nAssistant: Anything you are hoping for?\nUser: I would really like a beginner watercolor set.\nAssistant: Would you like me to add it to your list?\nUser: Yes, please add the watercolor set.\nAssistant: Got it.\nUser: My cousin mentioned wanting a fancy espresso machine.\nAssistant: Is that something you want too?\nUser: No, that is her wish, not mine.\nAssistant: Any other ideas?\nUser: A pottery class would be fun, but I am only discussing it, not asking to add it.\nAssistant: Understood.\nUser: I also thought about a tablet, but I do not want one after all.\nAssistant: So that is declined.\nUser: Right. I already have one that works fine.\nAssistant: The watercolor set is your confirmed request, then.\nUser: Yes. We might bake cookies on Christmas Eve, though that depends on who is visiting.""",
    },
    {
        "id": "fiction_and_facts",
        "transcript": """User: Tell me a story about Santa visiting a lighthouse.\nAssistant: Santa landed his sleigh on the snowy roof and met a talking seal named Captain Whiskers.\nUser: The seal can be fictional. I actually visited a lighthouse in Maine last summer.\nAssistant: In the story, Captain Whiskers offered Santa a map to a hidden candy cave.\nUser: I went with my friend Jo, and we climbed the tower.\nAssistant: Santa followed the seal's map through a tunnel of peppermint.\nUser: There was no candy cave in real life, of course. The view was beautiful.\nAssistant: From the top, Santa saw the northern lights and a fleet of reindeer boats.\nUser: I collect postcards from places I visit, and I bought one there.\nAssistant: Santa left a tiny bell for the lighthouse keeper.\nUser: That part is all story. I still have the postcard on my desk.\nAssistant: Captain Whiskers waved goodbye as dawn broke.\nUser: Do not record Santa's adventure as something I experienced.\nAssistant: Understood. Your Maine lighthouse visit and postcard are real; the Santa and seal events are fictional.\nUser: Exactly.""",
    },
    {
        "id": "long_conversation",
        "transcript": """User: I finally signed up for a community pottery course.\nAssistant: When does it start?\nUser: Next Tuesday, and it runs for six weeks. I have never used a wheel before.\nAssistant: What made you choose pottery?\nUser: I like making useful things, and my kitchen shelves need bowls.\nAssistant: Are you bringing your own tools?\nUser: The studio provides basic tools. I bought an apron yesterday.\nAssistant: Anything else going on this week?\nUser: I am also helping my mother sort old family photographs on Sunday. She wants to label them before giving copies to my cousins.\nAssistant: That sounds like a meaningful project.\nUser: We found a photo of my grandmother's garden, but we do not know the year.\nAssistant: Could your mother identify it?\nUser: She thinks it was around 1980, but she is not certain.\nAssistant: Have you planned anything after the course?\nUser: I might make a set of bowls for my sister, but I should see how the class goes first.\nAssistant: Fair enough.\nUser: The bus was late this morning, and I spilled coffee on my coat.\nAssistant: Sorry about that.\nUser: No big deal; it washed out. I usually take the bus to the library on Fridays too.\nAssistant: What do you borrow there?\nUser: Mostly cookbooks and travel guides. I am not planning a trip right now.\nAssistant: Are you enjoying the colder weather?\nUser: I prefer autumn, but winter is fine when I can stay indoors.\nAssistant: Anything else you want to remember from today?\nUser: The class starts Tuesday, and the family photo date is still uncertain. I have to go make dinner now.""",
    },
]


def _message_text(transcript):
    return "\n".join(f"{role}: {text}" for role, text in transcript)


def _transcripts():
    return SCENARIOS


def run(
    models=None, base_url=None, output=None, client_factory=OllamaClient, progress=print
):
    models = models or list(MODELS)
    base_url = base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    report = {
        "benchmark": "episodic_summarization_feasibility",
        "fictional_inputs_only": True,
        "prompt": PROMPT,
        "settings": {**OPTIONS, "stream": False},
        "models": {},
    }
    for model in models:
        client = client_factory(
            base_url, model, float(os.getenv("OLLAMA_TIMEOUT", "120"))
        )
        rows = []
        for scenario in SCENARIOS:
            progress(f"[{model}] {scenario['id']}")
            transcript = scenario["transcript"]
            payload = [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": transcript},
            ]
            started = time.perf_counter()
            try:
                metadata = {}
                if hasattr(client, "chat_with_metadata"):
                    response = client.chat_with_metadata(payload, OPTIONS)
                    summary = response.text
                    metadata = response.telemetry
                else:
                    summary = client.chat(payload, OPTIONS)
                elapsed = time.perf_counter() - started
                row = {
                    "scenario": scenario["id"],
                    "transcript": transcript,
                    "summary": summary,
                    "latency_seconds": elapsed,
                    "input_tokens": metadata.get("prompt_eval_count"),
                    "output_tokens": metadata.get("eval_count"),
                }
            except (
                OSError,
                RuntimeError,
                ValueError,
                TypeError,
                KeyError,
                TimeoutError,
            ) as error:
                row = {
                    "scenario": scenario["id"],
                    "transcript": transcript,
                    "summary": None,
                    "latency_seconds": time.perf_counter() - started,
                    "input_tokens": None,
                    "output_tokens": None,
                    "error": f"{type(error).__name__}: {error}",
                }
            rows.append(row)
        successful = [row for row in rows if row["summary"] is not None]
        latencies = [row["latency_seconds"] for row in successful]
        compression = [
            len(row["summary"].split()) / max(1, len(row["transcript"].split()))
            for row in successful
        ]
        report["models"][model] = {
            "settings": OPTIONS,
            "aggregate": {
                "scenario_count": len(rows),
                "successful_count": len(successful),
                "error_count": len(rows) - len(successful),
                "mean_latency_seconds": sum(latencies) / len(latencies)
                if latencies
                else None,
                "max_latency_seconds": max(latencies) if latencies else None,
                "mean_word_compression_ratio": sum(compression) / len(compression)
                if compression
                else None,
            },
            "results": rows,
        }
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", choices=MODELS, default=list(MODELS))
    parser.add_argument("--base-url")
    parser.add_argument(
        "--output", type=Path, default=Path("evaluations/episodic-memory-results.json")
    )
    args = parser.parse_args()
    report = run(args.models, args.base_url, args.output)
    print(
        json.dumps(
            {name: data["aggregate"] for name, data in report["models"].items()},
            indent=2,
        )
    )
    print(f"Fictional transcript results saved to {args.output}")


if __name__ == "__main__":
    main()
