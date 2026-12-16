"""Official metric (Predlog.md 5): 1 point up to 50 m, falling linearly to 0 at 1 km; score = the average.

Run:  python score.py predictions.jsonl key.jsonl
"""

import json
import math
import sys


def haversine_m(lat1, lon1, lat2, lon2):
    """Distance in metres between two points on Earth."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def score_from_distance(d):
    if d <= 50:
        return 1.0
    if d >= 1000:
        return 0.0
    return 1 - (d - 50) / 950


def read_jsonl(path):
    with open(path, encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]


def main(pred_path, key_path):
    predictions = {p["id"]: p for p in read_jsonl(pred_path)}
    scores = []
    for truth in read_jsonl(key_path):
        p = predictions.get(truth["id"])
        if p is None:
            scores.append(0.0)  # a missing answer scores 0
        else:
            scores.append(score_from_distance(haversine_m(truth["lat"], truth["lon"], p["lat"], p["lon"])))
    print(f"{len(scores)} queries, score {sum(scores) / len(scores):.4f}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
