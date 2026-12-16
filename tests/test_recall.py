"""Candidate recall@k, the EXPERIMENTS.md entry format and the evaluate CLI extensions."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from geoloc.evaluate import (
    candidate_hit_rank,
    compute_recall,
    evaluate,
    format_experiment_entry,
    format_markdown,
    format_recall_markdown,
)
from geoloc.io import write_jsonl
from scripts import evaluate as evaluate_cli

LAT0, LON0 = 42.0, 21.4
DLAT_30M = 0.00027  # about 30 m north
DLAT_60M = 0.00054  # about 60 m north


def _target(osm_id: str | None = "node/T", dlat: float = 0.0) -> dict:
    return {"id": "t", "osm_id": osm_id, "lat": LAT0 + dlat, "lon": LON0}


def _cand(osm_id: str | None, dlat: float) -> dict:
    return {"osm_id": osm_id, "lat": LAT0 + dlat, "lon": LON0}


def test_hit_by_osm_id_even_if_far() -> None:
    cands = [_cand("node/A", 0.01), _cand("node/B", 0.02), _cand("node/T", 0.5)]
    assert candidate_hit_rank(_target(), cands) == 3


def test_hit_by_distance_within_50m_only() -> None:
    assert candidate_hit_rank(_target(), [_cand("node/A", DLAT_60M), _cand("node/B", DLAT_30M)]) == 2
    assert candidate_hit_rank(_target(), [_cand("node/A", DLAT_60M)]) is None
    # exactly on the boundary counts (<= 50 m)
    assert candidate_hit_rank(_target(), [_cand("node/A", 0.0)], radius_m=0.0) == 1


def test_hit_rank_is_first_hit_and_ignores_garbage() -> None:
    cands = [
        "junk",
        {"osm_id": "node/A", "lat": "x", "lon": None},
        _cand("node/T", 1.0),
        _cand("node/T", 0.0),
    ]
    assert candidate_hit_rank(_target(), cands) == 3
    assert candidate_hit_rank(_target(None), [{"osm_id": None, "lat": float("nan"), "lon": LON0}]) is None
    assert candidate_hit_rank(_target(), []) is None


def test_target_without_osm_id_uses_distance() -> None:
    assert candidate_hit_rank(_target(None), [_cand(None, DLAT_60M), _cand(None, 0.0)]) == 2


def _far(i: int) -> dict:
    return _cand(f"node/far{i}", 0.1 + i * 0.01)


def _ranked(rank: int | None) -> list[dict]:
    """A candidates list whose first hit is at ``rank`` (None: no hit within 50 candidates)."""
    n = rank - 1 if rank is not None else 50
    out = [_far(i) for i in range(n)]
    if rank is not None:
        out.append(_cand("node/T", 0.0))
    return out


def test_recall_at_k_math() -> None:
    ranks = [1, 5, 10, 11, 50, None]
    key = [
        {"id": f"q{i}", "osm_id": "node/T", "lat": LAT0, "lon": LON0, "ktype": "K1" if i < 3 else "K2",
         "slice": "seen" if i % 2 == 0 else "heldout"}
        for i in range(6)
    ]  # fmt: skip
    cands = [{"id": f"q{i}", "candidates": _ranked(r)} for i, r in enumerate(ranks)]
    res = compute_recall(cands, key, group_fields=("slice",))
    assert res.ranks == ranks
    assert res.overall.n == 6
    assert res.overall.recall == {1: 1 / 6, 10: 3 / 6, 50: 5 / 6}
    assert res.by_ktype["K1"].recall == {1: 1 / 3, 10: 1.0, 50: 1.0}  # ranks 1, 5, 10
    assert res.by_ktype["K2"].recall == {1: 0.0, 10: 0.0, 50: 2 / 3}  # ranks 11, 50, None
    assert res.by_group["slice"]["seen"].n == 3 and res.by_group["slice"]["heldout"].n == 3
    assert res.by_group["slice"]["seen"].recall[10] == 2 / 3  # q0 (1), q2 (10), q4 (50)
    assert res.n_no_candidates == 0


def test_recall_missing_candidates_line_is_a_miss_and_ids_are_type_strict() -> None:
    key = [
        {"id": "a", "osm_id": "node/T", "lat": LAT0, "lon": LON0},
        {"id": 7, "osm_id": "node/T", "lat": LAT0, "lon": LON0},
    ]
    cands = [{"id": "a", "candidates": _ranked(1)}, {"id": "7", "candidates": _ranked(1)}, {"id": "zzz"}]
    res = compute_recall(cands, key)
    assert res.overall.recall[1] == 0.5 and res.n_no_candidates == 1
    assert res.by_ktype == {}  # no ktype in the key


def test_recall_first_candidates_line_per_id_wins_and_empty_key() -> None:
    key = [{"id": "a", "osm_id": "node/T", "lat": LAT0, "lon": LON0}]
    res = compute_recall([{"id": "a", "candidates": []}, {"id": "a", "candidates": _ranked(1)}], key)
    assert res.overall.recall[1] == 0.0
    empty = compute_recall([], [])
    assert empty.overall.n == 0 and empty.overall.recall == {1: 0.0, 10: 0.0, 50: 0.0}


def test_recall_markdown_has_overall_k_and_group_rows() -> None:
    key = [{"id": "a", "osm_id": "node/T", "lat": LAT0, "lon": LON0, "ktype": "K4", "slice": "seen"}]
    md = format_recall_markdown(
        compute_recall([{"id": "a", "candidates": _ranked(2)}], key, group_fields=("slice",))
    )
    assert "| slice | n | R@1 | R@10 | R@50 |" in md
    assert "| **overall** | 1 | 0.0000 | 1.0000 | 1.0000 |" in md
    assert "| K4 | 1 |" in md and "| slice=seen | 1 |" in md
    assert "slice=seen" not in format_recall_markdown(
        compute_recall([{"id": "a", "candidates": _ranked(2)}], key, group_fields=("slice",)), groups=()
    )


# ------------------------------------------------------------------ entry format + CLI
def _setup(tmp_path: Path) -> dict[str, Path]:
    key = [
        {"id": "q0", "osm_id": "node/T", "lat": LAT0, "lon": LON0, "ktype": "K1", "slice": "seen"},
        {"id": "q1", "osm_id": "node/T", "lat": LAT0, "lon": LON0, "ktype": "K2", "slice": "heldout"},
        {"id": "q2", "osm_id": "node/T", "lat": LAT0, "lon": LON0, "ktype": "K2", "slice": "seen"},
    ]
    pred = [{"id": "q0", "lat": LAT0, "lon": LON0}, {"id": "q1", "lat": LAT0 + DLAT_60M, "lon": LON0}]
    cands = [
        {"id": "q0", "candidates": _ranked(1)},
        {"id": "q1", "candidates": _ranked(3)},
        {"id": "q2", "candidates": []},
    ]
    paths = {n: tmp_path / f"{n}.jsonl" for n in ("key", "pred", "cands")}
    write_jsonl(paths["key"], key)
    write_jsonl(paths["pred"], pred)
    write_jsonl(paths["cands"], cands)
    paths["exp"] = tmp_path / "EXPERIMENTS.md"
    paths["exp"].write_text("# Experiments log\n\n---\n", encoding="utf-8", newline="\n")
    paths["dump"] = tmp_path / "dump.jsonl"
    return paths


def test_format_experiment_entry_template_lines() -> None:
    key = [{"id": "a", "lat": LAT0, "lon": LON0, "ktype": "K1", "slice": "seen"}]
    res = evaluate([{"id": "a", "lat": LAT0, "lon": LON0}], key, group_fields=("slice",))
    rec = compute_recall([{"id": "a", "candidates": [_cand(None, 0.0)]}], key)
    txt = format_experiment_entry(
        res, name="my exp", commit="abc1234", config="k1=1.2 b=0.75", date="2026-12-16",
        key_sha256="K" * 64, pred_sha256="P" * 64, mode="baseline", command="cmd", recall=rec,
        runtime_s=2.0, n_queries=1000, notes="kept",
    )  # fmt: skip
    lines = txt.split("\n")
    assert lines[0] == "" and lines[-1] == "" and lines[-2] == "- Notes / decision: kept"
    assert lines[1] == "### 2026-12-16 my exp"
    assert lines[2] == "- Commit: abc1234   Mode: baseline   Config: k1=1.2 b=0.75"
    assert lines[3] == "- Command: cmd"
    assert lines[4] == f"- Files: key sha256 {'K' * 64}; predictions sha256 {'P' * 64}"
    assert lines[5].startswith(
        "- Dev overall: score=1.0000  Acc@50=1.000  Acc@100=1.000  Acc@500=1.000  median d=0.0 m"
    )
    assert lines[6] == "- Per K: K1=1.0000 (n=1)"
    assert lines[7] == "- Held-out municipality slice: seen=1.0000 (n=1)   Handmade set: n/a"
    assert lines[8].startswith("- Candidate recall@1/10/50: 1.0000 / 1.0000 / 1.0000 (n=1)")
    assert lines[9] == "- Runtime: 2.00 s total, 2.000 ms/query (n=1000)"
    assert [ln.split(":")[0] for ln in lines[2:11]] == [
        "- Commit", "- Command", "- Files", "- Dev overall", "- Per K", "- Held-out municipality slice",
        "- Candidate recall@1/10/50", "- Runtime", "- Notes / decision",
    ]  # fmt: skip


def test_format_experiment_entry_without_optional_parts() -> None:
    res = evaluate([], [{"id": "a", "lat": LAT0, "lon": LON0}])
    txt = format_experiment_entry(
        res, name="n", commit="c", config="x", date="2026-01-01", key_sha256="k", pred_sha256="p"
    )
    assert "- Candidate recall@1/10/50: not measured" in txt
    assert "- Runtime: not measured" in txt and "median d=inf m" in txt and "Per K: n/a" in txt


def test_cli_full_run_append_dump_recall_runtime(tmp_path: Path, capsys) -> None:
    p = _setup(tmp_path)
    argv = [
        "--pred", str(p["pred"]), "--key", str(p["key"]), "--group", "ktype",
        "--recall-from", str(p["cands"]), "--runtime-s", "1.5", "--n-queries", "3",
        "--dump-per-query", str(p["dump"]), "--append-experiments", str(p["exp"]),
        "--name", "unit test", "--commit", "deadbee", "--config", "cfg", "--date", "2026-12-16",
    ]  # fmt: skip
    assert evaluate_cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "### Candidate recall" in out and "| **overall** | 3 | 0.3333 | 0.6667 | 0.6667 |" in out
    assert "runtime: 1.50 s, 500.000 ms/query (n=3)" in out
    assert "slice=" not in out  # "slice" feeds the entry/dump but is not printed unless asked for
    # per-query dump
    dump = [json.loads(x) for x in p["dump"].read_text(encoding="utf-8").splitlines()]
    assert [(d["id"], d["ktype"], d["slice"], d["status"]) for d in dump] == [
        ("q0", "K1", "seen", "ok"), ("q1", "K2", "heldout", "ok"), ("q2", "K2", "seen", "missing"),
    ]  # fmt: skip
    assert dump[0]["d"] == 0.0 and dump[0]["s"] == 1.0
    assert 59 < dump[1]["d"] < 61 and 0.98 < dump[1]["s"] < 0.99
    assert dump[2]["d"] is None and dump[2]["s"] == 0.0  # inf is written as null
    assert set(dump[0]) == {"id", "ktype", "slice", "d", "s", "status"}
    # EXPERIMENTS.md entry appended after the existing text
    text = p["exp"].read_text(encoding="utf-8")
    assert text.startswith("# Experiments log\n\n---\n\n### 2026-12-16 unit test\n")
    key_sha = hashlib.sha256(p["key"].read_bytes()).hexdigest()
    pred_sha = hashlib.sha256(p["pred"].read_bytes()).hexdigest()
    assert f"- Files: key sha256 {key_sha}; predictions sha256 {pred_sha}" in text
    assert "- Commit: deadbee   Mode: baseline   Config: cfg" in text
    assert re.search(r"- Command: python -m scripts\.evaluate --pred .*--name 'unit test'", text)
    assert "- Held-out municipality slice: heldout=0.9894 (n=1); seen=0.5000 (n=2)" in text
    assert "- Candidate recall@1/10/50: 0.3333 / 0.6667 / 0.6667 (n=3)" in text
    assert "- Runtime: 1.50 s total, 500.000 ms/query (n=3)" in text
    # appending twice keeps both entries (append-only)
    assert evaluate_cli.main(argv) == 0
    assert p["exp"].read_text(encoding="utf-8").count("### 2026-12-16 unit test") == 2


def test_cli_append_requires_name_commit_config(tmp_path: Path) -> None:
    p = _setup(tmp_path)
    with pytest.raises(SystemExit) as ei:
        evaluate_cli.main(
            ["--pred", str(p["pred"]), "--key", str(p["key"]), "--append-experiments", str(p["exp"])]
        )
    assert ei.value.code == 2
    assert p["exp"].read_text(encoding="utf-8") == "# Experiments log\n\n---\n"


def test_cli_default_output_unchanged_without_new_flags(tmp_path: Path, capsys) -> None:
    p = _setup(tmp_path)
    assert evaluate_cli.main(["--pred", str(p["pred"]), "--key", str(p["key"])]) == 0
    out = capsys.readouterr().out
    res = evaluate(
        [json.loads(x) for x in p["pred"].read_text(encoding="utf-8").splitlines()],
        [json.loads(x) for x in p["key"].read_text(encoding="utf-8").splitlines()],
    )
    assert out.strip() == format_markdown(res).strip()
