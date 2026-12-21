"""Generate two deterministic, synthetic traffic samples."""

import json
from pathlib import Path


def generate(folder):
    folder.mkdir(exist_ok=True)
    for name in ["baseline", "candidate"]:
        with (folder / (name + ".jsonl")).open("w", encoding="utf-8") as out:
            for route in ["GET /events/{code}", "POST /bookings"]:
                regressed = name == "candidate" and route.startswith("POST")
                for n in range(100):
                    row = {
                        "route": route,
                        "ms": 20 + n % 20 + 35 * regressed,
                        "status": 503 if regressed and n < 4 else 200,
                    }
                    print(json.dumps(row), file=out)


if __name__ == "__main__":
    generate(Path("example"))
