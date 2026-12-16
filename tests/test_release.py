"""scripts.make_release: whitelist, leak guard, deterministic package, metadata facts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace
from rdflib.namespace import XSD

from scripts import make_release as mr

REPO = Path(__file__).resolve().parents[1]
SPDX = Namespace("http://spdx.org/rdf/terms#")
DCAT = Namespace("http://www.w3.org/ns/dcat#")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n"
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A tiny repository: gazetteer, ttl, train/dev with keys, the real metadata template."""
    gaz = [{"osm_id": f"node/{i}", "kind": "poi", "lat": 42.0, "lon": 21.4} for i in range(1, 7)]
    _write_jsonl(tmp_path / "data/processed/gazetteer.jsonl", gaz)
    (tmp_path / "data/processed/gazetteer.ttl").write_text("# ttl\n", encoding="utf-8")
    for name, ids in (("train", (1, 2)), ("dev", (3, 4))):
        pre = name[:2]
        _write_jsonl(
            tmp_path / f"data/queries/{name}.jsonl",
            [{"id": f"{pre}{i}", "text": f"Улица {i}, Скопје"} for i in ids],
        )
        _write_jsonl(
            tmp_path / f"data/queries/{name}_key.jsonl",
            [
                {"id": f"{pre}{i}", "lat": 42.0, "lon": 21.4, "osm_id": f"node/{i}", "ktype": "K1"}
                for i in ids
            ],
        )
    (tmp_path / "data/metadata.ttl").write_text(
        (REPO / "data/metadata.ttl").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    return tmp_path


EXPECTED = {dst for _, dst in mr.PUBLIC_FILES} | set(mr.GENERATED_FILES)


def test_package_has_exactly_the_whitelisted_files(root: Path) -> None:
    res = mr.build_release(root, Path("release/public"))
    found = {p.relative_to(res.out).as_posix() for p in res.out.rglob("*") if p.is_file()}
    assert found == EXPECTED
    sums = (res.out / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert len(sums) == len(EXPECTED) - 1  # every file but SHA256SUMS itself
    for line in sums:
        digest, name = line.split("  ")
        assert mr.sha256_file(res.out / name) == digest


def test_sources_outside_the_whitelist_or_in_forbidden_places_are_refused(root: Path) -> None:
    for rel in (
        "secret/test/key.jsonl",
        "data/real/real_key.jsonl",
        "data/queries/stress.jsonl",
        "data/handmade/handmade.jsonl",
    ):
        with pytest.raises(mr.ReleaseError, match="whitelist"):
            mr.check_source(root, root / rel)


def test_a_whitelist_entry_under_a_forbidden_directory_is_refused(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = (*mr.PUBLIC_FILES[:-1], ("data/real/real_key.jsonl", "dev_key.jsonl"))
    monkeypatch.setattr(mr, "PUBLIC_FILES", bad)
    _write_jsonl(root / "data/real/real_key.jsonl", [{"id": "x"}])
    with pytest.raises(mr.ReleaseError, match="forbidden"):
        mr.build_release(root, Path("release/public"))
    assert not (root / "release/public").exists()


def test_an_unexpected_file_in_the_package_is_detected(root: Path) -> None:
    res = mr.build_release(root, Path("release/public"))
    (res.out / "extra.txt").write_text("x", encoding="utf-8")
    with pytest.raises(mr.ReleaseError, match="extra"):
        mr.check_expected_content(res.out, EXPECTED)


def test_existing_output_needs_force(root: Path) -> None:
    mr.build_release(root, Path("release/public"))
    with pytest.raises(mr.ReleaseError, match="--force"):
        mr.build_release(root, Path("release/public"))
    mr.build_release(root, Path("release/public"), force=True)
    with pytest.raises(mr.ReleaseError, match="only replaces"):
        mr.build_release(root, Path("data/queries"), force=True)


def test_rebuild_is_byte_identical(root: Path) -> None:
    a = mr.build_release(root, Path("release/public"))
    first = (a.out / "SHA256SUMS").read_bytes()
    b = mr.build_release(root, Path("release/public"), force=True)
    assert (b.out / "SHA256SUMS").read_bytes() == first


# ---- leak guard -------------------------------------------------------------------------------------
def test_no_secret_key_means_nothing_to_compare(root: Path) -> None:
    assert mr.leak_guard(root, {}) == []
    assert mr.build_release(root, Path("release/public")).leak_checked is False


def test_disjoint_test_key_passes(root: Path) -> None:
    _write_jsonl(root / "secret/test/key.jsonl", [{"id": "q1", "osm_id": "node/6", "lat": 42.0, "lon": 21.4}])
    _write_jsonl(root / "secret/test/input/queries.jsonl", [{"id": "q1", "text": "Нешто друго 99"}])
    assert mr.build_release(root, Path("release/public")).leak_checked is True


def test_shared_target_blocks_the_release_without_printing_test_content(root: Path) -> None:
    _write_jsonl(
        root / "secret/test/key.jsonl", [{"id": "SECRET-ID", "osm_id": "node/3", "lat": 1.0, "lon": 2.0}]
    )
    with pytest.raises(mr.ReleaseError) as exc:
        mr.build_release(root, Path("release/public"))
    msg = str(exc.value)
    assert "dev_key.jsonl" in msg and "dev1" not in msg and "'de3'" in msg  # public id only
    assert "node/3" not in msg and "SECRET-ID" not in msg
    assert not (root / "release").exists()


def test_shared_text_blocks_the_release(root: Path) -> None:
    _write_jsonl(root / "secret/test/key.jsonl", [{"id": "q1", "osm_id": "node/6"}])
    _write_jsonl(root / "secret/test/input/queries.jsonl", [{"id": "q1", "text": "  улица 1,   СКОПЈЕ "}])
    with pytest.raises(mr.ReleaseError, match=r"train\.jsonl: 1 public text"):
        mr.build_release(root, Path("release/public"))


# ---- ttl for the test input -------------------------------------------------------------------------
def test_ttl_is_copied_to_the_test_input_when_that_exists(root: Path) -> None:
    res = mr.build_release(root, Path("release/public"))
    assert res.ttl_copied_to is None  # no secret/ directory
    gaz = root / "secret/test/input/gazetteer"
    gaz.mkdir(parents=True)
    (gaz / "gazetteer.jsonl").write_bytes((root / "data/processed/gazetteer.jsonl").read_bytes())
    res = mr.build_release(root, Path("release/public"), force=True)
    assert res.ttl_copied_to == gaz / "gazetteer.ttl"
    assert (gaz / "gazetteer.ttl").read_bytes() == (root / "data/processed/gazetteer.ttl").read_bytes()


def test_ttl_is_not_copied_next_to_a_different_jsonl(root: Path) -> None:
    gaz = root / "secret/test/input/gazetteer"
    gaz.mkdir(parents=True)
    (gaz / "gazetteer.jsonl").write_text('{"other": 1}\n', encoding="utf-8")
    assert mr.build_release(root, Path("release/public")).ttl_copied_to is None
    assert not (gaz / "gazetteer.ttl").exists()


# ---- metadata ---------------------------------------------------------------------------------------
def test_metadata_facts_are_filled_in_and_parse(root: Path) -> None:
    res = mr.build_release(root, Path("release/public"))
    g = Graph().parse(res.out / "metadata.ttl", format="turtle")
    sizes = list(g.triples((None, DCAT.byteSize, None)))
    sums = list(g.triples((None, SPDX.checksumValue, None)))
    assert len(sizes) == len(sums) == len(mr.DISTRIBUTIONS)
    meta = Namespace("https://r1.example.org/metadata/")
    size, digest = res.files["gazetteer/gazetteer.ttl"]
    assert (meta["gazetteer-ttl"], DCAT.byteSize, Literal(str(size), datatype=XSD.decimal)) in g
    cs = next(g.objects(meta["gazetteer-ttl"], SPDX.checksum))
    assert str(next(g.objects(cs, SPDX.checksumValue))) == digest
    assert "@@FACTS" not in (res.out / "metadata.ttl").read_text(encoding="utf-8")


def test_inject_facts_rejects_unknown_and_missing_markers() -> None:
    with pytest.raises(mr.ReleaseError, match="unknown file"):
        mr.inject_facts("    # @@FACTS:nope.jsonl@@\n", {"nope.jsonl": (1, "ab")})
    with pytest.raises(mr.ReleaseError, match="no marker"):
        mr.inject_facts("a b\n", {"train.jsonl": (1, "ab")})


def test_readme_has_both_languages_and_the_run_command(root: Path) -> None:
    text = (mr.build_release(root, Path("release/public")).out / "README.md").read_text(encoding="utf-8")
    assert "## Македонски" in text and "## English" in text
    assert "docker run --rm --network none --cpus 4 --memory 16g" in text
    assert "0,968" in text and "0.968" in text
    assert "OpenStreetMap contributors" in text
