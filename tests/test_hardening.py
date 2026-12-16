"""P7 hardening: atomic output, surrogate ids, kind labels, backup gazetteer, mode from the environment."""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

import pytest
from tests.conftest import make_rec, synthetic_gazetteer

from geoloc import predict
from geoloc.io import write_jsonl

QUERIES = [
    ("a", "Илинденска 6"),
    ("b", "Партизанска бб, до Рамстор"),
    ("c", "Кафе Бисер"),
    ("d", ""),
    ("e", "qqqq"),
    ("f", "Илинденска 8"),
]


def _input(tmp_path: Path, queries=QUERIES, gaz=None, name: str = "in") -> Path:
    inp = tmp_path / name
    (inp / "gazetteer").mkdir(parents=True, exist_ok=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", synthetic_gazetteer() if gaz is None else gaz)
    (inp / "queries.jsonl").write_text(
        "".join(json.dumps({"id": i, "text": t}, ensure_ascii=False) + "\n" for i, t in queries),
        encoding="utf-8",
    )
    return inp


def _rows(out: Path) -> list[dict]:
    return [json.loads(x) for x in (out / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]


def _valid(rows: list[dict], ids: list) -> None:
    assert [r["id"] for r in rows] == ids
    assert all(math.isfinite(r["lat"]) and math.isfinite(r["lon"]) for r in rows)


# ---------------------------------------------------------------------------------------------
# F1: output that cannot be lost
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["baseline", "pure", "hybrid"])
def test_lone_surrogate_in_an_id_does_not_lose_the_run(tmp_path: Path, mode: str) -> None:
    inp = _input(tmp_path, [])
    raw = (
        '{"id": "q\\ud800x", "text": "Илинденска 8"}\n'
        '{"id": "ok1", "text": "Кафе Бисер"}\n'
        '{"id": "\\udfff", "text": ""}\n'
        '{"id": "ok2", "text": "Рамстор"}\n'
    )
    (inp / "queries.jsonl").write_text(raw, encoding="utf-8")
    out = tmp_path / "out"
    assert predict.main(["--input", str(inp), "--output", str(out), "--mode", mode]) == 0
    rows = _rows(out)
    _valid(rows, ["q\ud800x", "ok1", "\udfff", "ok2"])  # the ids round-trip exactly
    assert not list(out.glob("*.tmp"))


def test_normal_rows_keep_their_readable_encoding(tmp_path: Path) -> None:
    write_jsonl(
        tmp_path / "x.jsonl",
        [{"id": "Скопје", "lat": 1.5, "lon": 2.5}, {"id": "q\ud800x", "lat": 1.0, "lon": 2.0}],
    )
    lines = (tmp_path / "x.jsonl").read_bytes().decode("utf-8").splitlines()
    assert lines[0] == '{"id": "Скопје", "lat": 1.5, "lon": 2.5}'
    assert lines[1] == '{"id": "q\\ud800x", "lat": 1.0, "lon": 2.0}'


def test_a_write_that_fails_part_way_leaves_the_previous_file_intact(tmp_path: Path) -> None:
    path = tmp_path / "predictions.jsonl"
    write_jsonl(path, [{"id": "old", "lat": 42.0, "lon": 21.4}])
    before = path.read_bytes()

    def rows():
        yield {"id": "n1", "lat": 42.0, "lon": 21.4}
        yield {"id": "n2", "lat": 42.0, "lon": 21.4}
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        write_jsonl(path, rows())
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
    with pytest.raises(ValueError):  # NaN is still rejected, also without touching the old file
        write_jsonl(path, [{"id": "n", "lat": math.nan, "lon": 1.0}])
    assert path.read_bytes() == before


def test_skip_bad_rows_drops_only_the_bad_row(tmp_path: Path, caplog) -> None:
    path = tmp_path / "p.jsonl"
    with caplog.at_level(logging.ERROR):
        n = write_jsonl(
            path,
            [
                {"id": 1, "lat": 1.0, "lon": 1.0},
                {"id": 2, "lat": math.inf, "lon": 1.0},
                {"id": 3, "lat": 2.0, "lon": 1.0},
            ],
            skip_bad_rows=True,
        )
    assert n == 2 and [r["id"] for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())] == [
        1,
        3,
    ]
    assert any("dropping a row" in m for m in caplog.messages)


def test_provisional_file_exists_before_anything_slow_and_before_hybrid_resolution(
    tmp_path: Path, monkeypatch
) -> None:
    inp = _input(tmp_path)
    out = tmp_path / "out"
    ids = [q[0] for q in QUERIES]
    seen: dict[str, list[dict]] = {}
    real_load = predict.load_gazetteer_with_backup
    real_resolve = predict._hybrid_resolve

    def load(*a, **k):
        seen["before_gazetteer"] = _rows(out)  # centre rows for every id, straight after reading the queries
        return real_load(*a, **k)

    def resolve(resolver, queries, stats):
        seen["before_hybrid"] = _rows(out)  # the complete pure answer
        return real_resolve(resolver, queries, stats)

    monkeypatch.setattr(predict, "load_gazetteer_with_backup", load)
    monkeypatch.setattr(predict, "_hybrid_resolve", resolve)
    predict.run(inp, out, "hybrid")
    _valid(seen["before_gazetteer"], ids)
    assert all((r["lat"], r["lon"]) == predict.FALLBACK_CONSTANT for r in seen["before_gazetteer"])
    _valid(seen["before_hybrid"], ids)
    by = {r["id"]: r for r in seen["before_hybrid"]}
    assert by["f"]["osm_id"] == "node/108"  # a real pure answer, not centre rows
    _valid(_rows(out), ids)


def test_a_run_killed_during_hybrid_resolution_still_leaves_a_full_valid_file(
    tmp_path: Path, monkeypatch
) -> None:
    inp = _input(tmp_path)
    out = tmp_path / "out"

    def killed(*_a, **_k):
        raise KeyboardInterrupt  # stands in for a timeout or an OOM kill (not an Exception subclass)

    monkeypatch.setattr(predict, "_hybrid_resolve", killed)
    with pytest.raises(KeyboardInterrupt):
        predict.run(inp, out, "hybrid")
    _valid(_rows(out), [q[0] for q in QUERIES])
    assert not list(out.glob("*.tmp"))


def test_final_write_failure_keeps_the_provisional_file(tmp_path: Path, monkeypatch) -> None:
    inp = _input(tmp_path)
    out = tmp_path / "out"
    real = predict.write_jsonl
    calls = {"n": 0}

    def flaky(path, rows, **k):
        calls["n"] += 1
        rows = list(rows)
        if calls["n"] >= 3:  # centre rows, the pure provisional, then the final write fails
            raise OSError("no space left")
        return real(path, rows, **k)

    monkeypatch.setattr(predict, "write_jsonl", flaky)
    predict.run(inp, out, "hybrid")
    _valid(_rows(out), [q[0] for q in QUERIES])


# ---------------------------------------------------------------------------------------------
# F2: kind labels
# ---------------------------------------------------------------------------------------------
RELABEL = {"poi": "named_object", "street": "highway", "place": "settlement", "address": " Address "}


@pytest.mark.parametrize("mode", ["baseline", "pure", "hybrid"])
def test_relabelled_kinds_give_the_same_output(tmp_path: Path, mode: str) -> None:
    gaz = synthetic_gazetteer()
    relabelled = [{**r, "kind": RELABEL[r["kind"]]} for r in gaz]
    out1, out2 = tmp_path / "o1", tmp_path / "o2"
    predict.run(_input(tmp_path, gaz=gaz, name="i1"), out1, mode)
    predict.run(_input(tmp_path, gaz=relabelled, name="i2"), out2, mode)
    assert (out1 / "predictions.jsonl").read_bytes() == (out2 / "predictions.jsonl").read_bytes()


def test_kind_synonyms_and_unknown_labels(tmp_path: Path, caplog) -> None:
    labels = {
        "addr": "address", "house": "address", "ADDRESS": "address",
        "amenity": "poi", "shop": "poi", "object": "poi", "named_object": "poi",
        "highway": "street", "road": "street",
        "settlement": "place", "municipality": "place", "admin": "place", "locality": "place",
    }  # fmt: skip
    for raw, canon in labels.items():
        assert predict.normalise_kind(raw) == canon
    assert predict.normalise_kind(" Street\t") == "street"
    assert predict.normalise_kind(None) is None
    assert predict.normalise_kind("way") == "way"  # an OSM element type, not a kind: left alone (warned)
    recs = [
        make_rec(f"n/{i}", kind=k, street="X", hn=str(i))
        for i, k in enumerate(["poi", "ruin", "ruin", "Castle"])
    ]
    path = tmp_path / "g.jsonl"
    write_jsonl(path, recs)
    with caplog.at_level(logging.INFO):
        out = predict.load_gazetteer(path)
    assert [r["kind"] for r in out] == [
        "poi",
        "ruin",
        "ruin",
        "Castle",
    ]  # unknown labels are kept as they are
    warnings = [m for m in caplog.messages if "unknown kind labels" in m]
    assert len(warnings) == 1 and "'ruin' x2" in warnings[0] and "'Castle' x1" in warnings[0]
    assert any(m.startswith("gazetteer kinds:") and "poi=1" in m and "ruin=2" in m for m in caplog.messages)


# ---------------------------------------------------------------------------------------------
# F3: the backup gazetteer
# ---------------------------------------------------------------------------------------------
def _many(n: int, tag: str = "x") -> list[dict]:
    return [
        make_rec(f"node/{tag}{i}", street=f"Улица {tag}{i % 50}", hn=str(i % 40 + 1), lat=42.0 + i * 1e-5)
        for i in range(n)
    ]


def _ids(records) -> set[str]:
    return {r["osm_id"] for r in records}


def test_gazetteer_search_order(tmp_path: Path) -> None:
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    assert predict.gazetteer_candidates(inp) == []
    (inp / "gazetteer" / "other.jsonl").write_text("{}\n", encoding="utf-8")
    assert predict.gazetteer_candidates(inp) == [inp / "gazetteer" / "other.jsonl"]  # 3: the only *.jsonl
    (inp / "gazetteer" / "second.jsonl.gz").write_bytes(b"")
    assert (
        predict.gazetteer_candidates(inp) == []
    )  # two candidates in the folder and no standard name: ambiguous
    (inp / "gazetteer.jsonl").write_text("{}\n", encoding="utf-8")
    assert predict.gazetteer_candidates(inp) == [inp / "gazetteer.jsonl"]  # 2: <input>/gazetteer.jsonl
    (inp / "gazetteer" / "gazetteer.jsonl").write_text("{}\n", encoding="utf-8")
    assert predict.gazetteer_candidates(inp) == [
        inp / "gazetteer" / "gazetteer.jsonl",
        inp / "gazetteer.jsonl",
    ]  # 1 first


def test_organiser_gazetteer_wins_when_usable(tmp_path: Path, monkeypatch, caplog) -> None:
    backup = tmp_path / "backup.jsonl"
    write_jsonl(backup, _many(1500, "b"))
    monkeypatch.setenv(predict.BACKUP_ENV, str(backup))
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", _many(1000, "o"))  # exactly the threshold
    with caplog.at_level(logging.ERROR):
        recs = predict.load_gazetteer_with_backup(inp)
    assert len(recs) == 1000 and all(i.startswith("node/o") for i in _ids(recs))
    assert not [m for m in caplog.messages if "BACKUP" in m]


def test_each_candidate_is_tried_before_the_backup(tmp_path: Path, monkeypatch) -> None:
    backup = tmp_path / "backup.jsonl"
    write_jsonl(backup, _many(1200, "b"))
    monkeypatch.setenv(predict.BACKUP_ENV, str(backup))
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", _many(10, "tiny"))  # unusable
    write_jsonl(inp / "gazetteer.jsonl", _many(1100, "o"))  # the second candidate is usable
    recs = predict.load_gazetteer_with_backup(inp)
    assert len(recs) == 1100 and all(i.startswith("node/o") for i in _ids(recs))


@pytest.mark.parametrize("setup", ["missing", "tiny", "garbage"])
def test_backup_is_used_below_the_threshold_and_logged_as_error(
    tmp_path: Path, monkeypatch, caplog, setup
) -> None:
    backup = tmp_path / "backup.jsonl"
    write_jsonl(backup, _many(1200, "b"))
    monkeypatch.setenv(predict.BACKUP_ENV, str(backup))
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    if setup == "tiny":
        write_jsonl(inp / "gazetteer" / "gazetteer.jsonl", _many(999, "o"))
    elif setup == "garbage":
        (inp / "gazetteer" / "gazetteer.jsonl").write_text("not json\n" * 50, encoding="utf-8")
    with caplog.at_level(logging.ERROR):
        recs = predict.load_gazetteer_with_backup(inp)
    assert len(recs) == 1200 and all(i.startswith("node/b") for i in _ids(recs))
    assert any("USING THE BACKUP" in m for m in caplog.messages)


def test_without_a_backup_a_small_organiser_gazetteer_is_still_used(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(predict.BACKUP_ENV, str(tmp_path / "nope.jsonl"))
    inp = _input(tmp_path)
    assert len(predict.load_gazetteer_with_backup(inp)) == len(synthetic_gazetteer())


def test_gzip_gazetteer_is_read(tmp_path: Path, monkeypatch) -> None:
    import gzip

    monkeypatch.setenv(predict.BACKUP_ENV, str(tmp_path / "nope.jsonl"))
    inp = tmp_path / "in"
    (inp / "gazetteer").mkdir(parents=True)
    with gzip.open(inp / "gazetteer" / "gazetteer.jsonl.gz", "wt", encoding="utf-8") as fh:
        for r in _many(1100, "z"):
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    assert len(predict.load_gazetteer_with_backup(inp)) == 1100


def test_a_run_without_any_gazetteer_uses_the_backup(tmp_path: Path, monkeypatch) -> None:
    backup = tmp_path / "backup.jsonl"
    write_jsonl(backup, [*_many(1000, "b"), *synthetic_gazetteer()])
    monkeypatch.setenv(predict.BACKUP_ENV, str(backup))
    inp = tmp_path / "in"
    inp.mkdir()
    (inp / "queries.jsonl").write_text(
        json.dumps({"id": "a", "text": "Илинденска 8"}) + "\n", encoding="utf-8"
    )
    predict.run(inp, tmp_path / "out", "hybrid")
    assert _rows(tmp_path / "out")[0]["osm_id"] == "node/108"


# ---------------------------------------------------------------------------------------------
# F4: the mode of the image
# ---------------------------------------------------------------------------------------------
def test_env_mode(monkeypatch, caplog) -> None:
    monkeypatch.delenv(predict.MODE_ENV, raising=False)
    assert predict.env_mode() == "hybrid"
    for v, want in [("pure", "pure"), (" Baseline ", "baseline"), ("HYBRID", "hybrid"), ("", "hybrid")]:
        monkeypatch.setenv(predict.MODE_ENV, v)
        assert predict.env_mode() == want
    monkeypatch.setenv(predict.MODE_ENV, "turbo")
    with caplog.at_level(logging.ERROR):
        assert predict.env_mode() == "hybrid"
    assert any("turbo" in m for m in caplog.messages)


def test_cli_default_comes_from_the_environment_and_the_flag_overrides_it(
    tmp_path: Path, monkeypatch
) -> None:
    seen: list[str] = []

    def fake_run(input_dir, output_dir, mode, *a, **k):
        seen.append(mode)
        return predict.RunStats(output_ok=True)  # run() returns its stats; main() checks output_ok

    monkeypatch.setattr(predict, "run", fake_run)
    inp = _input(tmp_path)
    args = ["--input", str(inp), "--output", str(tmp_path / "o")]
    monkeypatch.setenv(predict.MODE_ENV, "pure")
    predict.main(args)
    predict.main([*args, "--mode", "baseline"])  # the flag wins
    monkeypatch.setenv(predict.MODE_ENV, "nonsense")
    predict.main(args)
    monkeypatch.delenv(predict.MODE_ENV)
    predict.main(args)
    assert seen == ["pure", "baseline", "hybrid", "hybrid"]


def test_env_mode_pure_gives_the_pure_output(tmp_path: Path, monkeypatch) -> None:
    inp = _input(tmp_path)
    predict.run(inp, tmp_path / "pure", "pure")
    monkeypatch.setenv(predict.MODE_ENV, "pure")
    assert predict.main(["--input", str(inp), "--output", str(tmp_path / "env")]) == 0
    assert (tmp_path / "env" / "predictions.jsonl").read_bytes() == (
        tmp_path / "pure" / "predictions.jsonl"
    ).read_bytes()


def test_dockerfile_selects_the_mode_and_bakes_a_checked_backup_gazetteer() -> None:
    text = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG MODE=hybrid" in text and "GEOLOC_MODE=$MODE" in text
    assert (
        "6e1bcea4fc2f0cce0d398f02fd0c62a4e8f6fce3a5a5748ef594e10681c41a78" in text and "sha256sum -c" in text
    )
    assert "scripts.build_gazetteer" in text and "COPY --from=gazetteer /opt/geoloc/" in text
    assert "ODbL 1.0" in text and "GEOLOC_BACKUP_GAZETTEER=/opt/geoloc/gazetteer.jsonl" in text
    assert 'CMD ["--input", "/input", "--output", "/output"]' in text  # no --mode: the environment decides


# ---- P8 final review: rename refused (single-file bind mount), lost output must not exit 0 --------------
def test_refused_rename_falls_back_to_an_in_place_copy(tmp_path: Path, monkeypatch, caplog) -> None:
    """EBUSY on os.replace (a single bind-mounted output file) must still leave the full file."""
    import geoloc.io as gio

    def busy(src, dst):
        raise OSError(16, "Device or resource busy")

    monkeypatch.setattr(gio.os, "replace", busy)
    target = tmp_path / "predictions.jsonl"
    target.write_text("", encoding="utf-8")  # the mounted file exists and is empty
    rows = [{"id": "a", "lat": 42.0, "lon": 21.4}, {"id": "b", "lat": 42.1, "lon": 21.5}]
    with caplog.at_level(logging.WARNING, logger="geoloc.io"):
        assert write_jsonl(target, rows) == 2
    assert [json.loads(x) for x in target.read_text(encoding="utf-8").splitlines()] == rows
    assert not (tmp_path / "predictions.jsonl.tmp").exists()
    assert "copying it in place" in caplog.text


@pytest.mark.parametrize("mode", ["baseline", "pure", "hybrid"])
def test_full_run_with_refused_rename_writes_every_row(tmp_path: Path, monkeypatch, mode: str) -> None:
    import geoloc.io as gio

    monkeypatch.setattr(gio.os, "replace", lambda s, d: (_ for _ in ()).throw(OSError(16, "busy")))
    inp, out = _input(tmp_path), tmp_path / "out"
    assert predict.main(["--input", str(inp), "--output", str(out), "--mode", mode]) == 0
    assert [r["id"] for r in _rows(out)] == [q for q, _ in QUERIES]
    assert not (out / "predictions.jsonl.tmp").exists()


def test_no_writable_output_exits_non_zero_and_says_so(tmp_path: Path, monkeypatch, caplog) -> None:
    """A run that cannot write any predictions file must not report success."""

    def refuse(*a, **k):
        raise PermissionError(13, "Read-only file system")

    monkeypatch.setattr(predict, "write_jsonl", refuse)
    inp, out = _input(tmp_path), tmp_path / "out"
    with caplog.at_level(logging.INFO, logger="geoloc.predict"):
        assert predict.main(["--input", str(inp), "--output", str(out), "--mode", "pure"]) == 1
    assert "NO complete predictions file exists" in caplog.text
    assert "the provisional file stays" not in caplog.text
    assert "OUTPUT FILE MISSING OR INCOMPLETE" in caplog.text


def test_final_write_failure_with_provisional_file_still_exits_zero(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """The provisional file (one row per id) is a complete answer: the run succeeds, and the log says why."""
    real = predict.write_jsonl
    calls = {"n": 0}

    def fail_last(path, rows, **k):
        calls["n"] += 1
        rows = list(rows)
        if calls["n"] >= 3:  # 1 = centre rows, 2 = pure answer (hybrid), 3 = final
            raise OSError(28, "No space left on device")
        return real(path, rows, **k)

    monkeypatch.setattr(predict, "write_jsonl", fail_last)
    inp, out = _input(tmp_path), tmp_path / "out"
    with caplog.at_level(logging.INFO, logger="geoloc.predict"):
        assert predict.main(["--input", str(inp), "--output", str(out), "--mode", "hybrid"]) == 0
    assert "the provisional file stays" in caplog.text
    assert [r["id"] for r in _rows(out)] == [q for q, _ in QUERIES]


def test_small_gazetteer_without_backup_is_used_with_a_warning(tmp_path: Path, caplog) -> None:
    inp = _input(tmp_path)
    with caplog.at_level(logging.WARNING, logger="geoloc.predict"):
        recs = predict.load_gazetteer_with_backup(inp)
    assert len(recs) == len(synthetic_gazetteer())
    assert "no larger backup is available" in caplog.text
