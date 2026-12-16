"""scripts.make_stress and scripts.bootstrap_compare."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from scripts import bootstrap_compare as bc
from scripts import make_stress as ms


def test_stress_has_no_dependency_on_the_generator() -> None:
    src = Path(ms.__file__).read_text(encoding="utf-8")
    imports = [ln for ln in src.splitlines() if ln.startswith(("import ", "from "))]
    assert imports and not any("geoloc" in ln for ln in imports)


@pytest.mark.parametrize(
    ("op", "text", "expected"),
    [
        ("glue_ul", "ул. Скопска 5", "ул.Скопска 5"),
        ("caps", "ул. Скопска 5", "УЛ. СКОПСКА 5"),
        ("prefix", "ул. Скопска 5", None),
        ("drop_city", "ул. Скопска 5, Скопје", "ул. Скопска 5"),
        ("reorder", "ул. Скопска 5, Скопје", "Скопје, ул. Скопска 5"),
        ("reorder", "Скопска 5 Скопје", "Скопје Скопска 5"),
        ("drop_muni", "ул. Скопска 5, Општина Бутел", "ул. Скопска 5"),
    ],
)
def test_perturbations(op: str, text: str, expected: str | None) -> None:
    fn = dict(ms.OPS)[op]
    out = fn(text, 7, {"municipality": "Карпош"})
    if expected is None:
        assert out is not None and out.endswith(text) and out.split(":")[0] in {"Адреса", "Седиште"}
    else:
        assert out == expected


def test_quotes_abbr_and_wrong_municipality() -> None:
    q = ms.quotes("ул. Скопска 5, Скопје", 0, {})
    assert q in {
        "„ул. Скопска 5“, Скопје",
        "«ул. Скопска 5», Скопје",
        "'ул. Скопска 5', Скопје",
        '"ул. Скопска 5", Скопје',
    }
    assert ms.abbr("Скопска 5", 3, {}) is None  # nothing to abbreviate
    out = ms.wrong_muni("ул. Скопска 5", 11, {"municipality": "Бутел"})
    assert out.startswith("ул. Скопска 5, Општина ") and "Бутел" not in out


def test_perturb_is_deterministic_and_changes_the_text() -> None:
    a = ms.perturb("ул. Скопска 5, Скопје", "dv1", {"municipality": "Карпош"})
    b = ms.perturb("ул. Скопска 5, Скопје", "dv1", {"municipality": "Карпош"})
    assert a == b and a[0] != "ул. Скопска 5, Скопје" and 1 <= len(a[1]) <= 2
    outs = {ms.perturb("ул. Скопска 5, Скопје", f"dv{i}", {})[0] for i in range(40)}
    assert len(outs) > 5


def test_main_writes_query_and_key_files(tmp_path: Path) -> None:
    q = tmp_path / "q.jsonl"
    k = tmp_path / "k.jsonl"
    q.write_text(
        '{"id": "dv1", "text": "ул. Скопска 5, Скопје"}\n{"id": "dv2", "text": "Рамстор"}\n', encoding="utf-8"
    )
    k.write_text(
        '{"id": "dv1", "lat": 1.0, "lon": 2.0, "ktype": "K1", "municipality": "Карпош"}\n'
        '{"id": "dv2", "lat": 3.0, "lon": 4.0, "ktype": "K6", "municipality": "Центар"}\n',
        encoding="utf-8",
    )
    assert ms.main(["--queries", str(q), "--key", str(k), "--out-dir", str(tmp_path / "o")]) == 0
    qs = [json.loads(x) for x in (tmp_path / "o" / "stress.jsonl").read_text(encoding="utf-8").splitlines()]
    ks = [
        json.loads(x) for x in (tmp_path / "o" / "stress_key.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [x["id"] for x in qs] == [x["id"] for x in ks] == ["st_dv1", "st_dv2"]
    assert ks[0]["ktype"] == "K1" and ks[0]["lat"] == 1.0 and ks[0]["orig_id"] == "dv1" and ks[0]["perturb"]


def _dump(scores: list[float], ktypes: list[str]) -> dict:
    return {str(i): (s, k, "seen") for i, (s, k) in enumerate(zip(scores, ktypes, strict=True))}


def test_bootstrap_is_deterministic_and_detects_a_shift() -> None:
    rng = np.random.RandomState(0)
    base = rng.choice([0.0, 0.5, 1.0], size=400, p=[0.2, 0.2, 0.6])
    better = np.minimum(1.0, base + (rng.rand(400) < 0.3) * 0.4)
    a, b = _dump(list(base), ["K1"] * 200 + ["K2"] * 200), _dump(list(better), ["K1"] * 200 + ["K2"] * 200)
    r1, r2 = bc.compare(a, b, 300, seed=5), bc.compare(a, b, 300, seed=5)
    assert r1 == r2
    overall = dict((row[0], row) for row in r1)["overall"]
    assert overall[4] == pytest.approx(np.mean(better) - np.mean(base)) and overall[5] > 0
    same = bc.compare(a, a, 100)
    assert all(row[4] == 0 and row[5] == 0 == row[6] for row in same)
    assert {row[0] for row in r1} == {"overall", "K1", "K2", "slice=seen"}
    assert "yes" in bc.format_table(r1, "base", "new")


def test_bootstrap_rejects_mismatched_ids() -> None:
    with pytest.raises(ValueError, match="same ids"):
        bc.compare({"1": (1.0, "K1", None)}, {"2": (1.0, "K1", None)})
