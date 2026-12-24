"""Records the answers shown to visitors without a key. Needs the server running with a key in .env."""

import json
from pathlib import Path

import httpx

OUT = Path(__file__).parents[1] / "src/tenk/api/examples.json"
QUESTIONS = [
    "How did Boeing's gross margin change in fiscal 2022?",
    "What was Apple's net income in fiscal 2026, and how much did it grow from 2025?",
    "Which spent more on R&D as a share of revenue in fiscal 2025: AMD, Adobe or Microsoft?",
    "What supply chain risks does Apple describe in its latest report?",
    "How many iPhones will Apple sell next year?",
    "How many people worked in AMD's Austin office at the end of fiscal 2022?",
]


def main() -> None:
    recorded = []
    with httpx.Client(base_url="http://localhost:8090", timeout=120) as http:
        for question in QUESTIONS:
            reply = http.post("/api/ask", json={"question": question})
            last = json.loads(reply.raise_for_status().text.strip().splitlines()[-1][6:])
            if last["type"] != "result":
                raise SystemExit(f"{question}: {last}")
            run = http.get(f"/api/runs/{last['id']}").json()
            recorded.append(run)
            print(f"{run['status']:13} {question}\n   {run['answer']}")
    OUT.write_text(json.dumps(recorded, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
