"""Official metric of "Најди ја адресата" (Predlog.md section 5).

    python score.py predictions.jsonl key.jsonl

For every id in the key: d = Haversine distance (metres) between the predicted and the true point;
s = 1 if d <= 50, falling linearly to 0 at d = 1000; a missing or invalid prediction scores 0.
Score = mean of s. Also printed: Acc@100, Acc@500 (share of queries within 100 / 500 m) and the median d.
"""

import json
import math
import statistics
import sys


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


def score_from_distance(d):
    if d <= 50:
        return 1.0
    if d >= 1000:
        return 0.0
    return 1.0 - (d - 50) / 950


def valid(lat, lon):
    ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (lat, lon))
    return ok and -90 <= lat <= 90 and -180 <= lon <= 180


def read(path):
    with open(path, encoding="utf-8-sig") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    # the first row of an id counts; ids are compared exactly (a string "1" is not the integer 1)
    out = {}
    for r in rows:
        out.setdefault(json.dumps(r.get("id"), ensure_ascii=False), r)
    return out


def main(pred_path, key_path):
    pred, key = read(pred_path), read(key_path)
    scores, dists = [], []
    for k, truth in key.items():
        p = pred.get(k)
        if p is None or not valid(p.get("lat"), p.get("lon")):
            scores.append(0.0)
            dists.append(math.inf)
            continue
        d = haversine_m(truth["lat"], truth["lon"], p["lat"], p["lon"])
        scores.append(score_from_distance(d))
        dists.append(d)
    n = len(scores)
    print(f"queries {n}")
    print(f"score   {sum(scores) / n:.4f}")
    print(f"Acc@100 {sum(d <= 100 for d in dists) / n:.3f}")
    print(f"Acc@500 {sum(d <= 500 for d in dists) / n:.3f}")
    print(f"median  {statistics.median(dists):.1f} m")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
